"""OpenCode ACP (Agent Client Protocol) client over isolated stdio JSON-RPC."""

from __future__ import annotations

import base64
import queue
import threading
import time
from typing import Any, Callable, Sequence

from ..parts.catalog import require
from .engines import (
    MAX_RESPONSE_TEXT_BYTES,
    CancelledError,
    JsonRpcError,
    JsonRpcStdioClient,
    VisionUnavailable,
    append_bounded_utf8,
    clean_text,
    locate_executable,
    resolve_command,
)

CLIENT_INFO = {"name": "cad-workshop", "version": "0.19.0"}
PROTOCOL_VERSION = 1
CANCEL_GRACE_SECONDS = 1.5


def _acp_reverse_handler(
    _req_id: int | str, method: str, _params: Any
) -> dict[str, Any]:
    """Hard security boundary: refuse every reverse permission, filesystem, or terminal request."""
    if method == "session/request_permission":
        return {"result": {"outcome": {"outcome": "cancelled"}}}
    return {
        "error": {
            "code": -32000,
            "message": "Tool execution disabled in CAD Workshop.",
        }
    }


def _extract_models_and_labels(payload: Any) -> tuple[list[str], str, dict[str, str]]:
    if not isinstance(payload, dict):
        return [], "", {}

    models: list[str] = []
    seen: set[str] = set()
    labels: dict[str, str] = {}
    default_model = ""

    # OpenCode ACP v2+ reports selectable models under configOptions (category/id == "model")
    cfg_options = payload.get("configOptions")
    if isinstance(cfg_options, list):
        for opt in cfg_options:
            if not isinstance(opt, dict):
                continue
            if opt.get("category") == "model" or opt.get("id") == "model":
                cur_val = str(opt.get("currentValue") or "").strip()
                if cur_val:
                    default_model = cur_val
                raw_opts = opt.get("options") or []
                if isinstance(raw_opts, list):
                    for item in raw_opts:
                        if isinstance(item, str):
                            mid = item.strip()
                            lbl = mid
                        elif isinstance(item, dict):
                            mid = str(
                                item.get("value")
                                or item.get("modelId")
                                or item.get("id")
                                or item.get("name")
                                or ""
                            ).strip()
                            lbl = str(item.get("name") or item.get("label") or mid).strip()
                        else:
                            continue
                        if mid and mid not in seen:
                            seen.add(mid)
                            models.append(mid)
                            if lbl:
                                labels[mid] = lbl
                if models:
                    if not default_model:
                        default_model = models[0]
                    return models, default_model, labels

    models_obj = payload.get("models")
    raw_list: list[Any] = []
    if isinstance(models_obj, dict):
        raw_list = list(
            models_obj.get("availableModels") or models_obj.get("models") or []
        )
        default_model = str(
            models_obj.get("currentModelId")
            or models_obj.get("currentModel")
            or models_obj.get("defaultModel")
            or ""
        )
    elif isinstance(models_obj, list):
        raw_list = list(models_obj)
    elif isinstance(payload.get("availableModels"), list):
        raw_list = list(payload["availableModels"])

    for item in raw_list:
        if isinstance(item, str):
            mid = item.strip()
            lbl = mid
        elif isinstance(item, dict):
            mid = str(
                item.get("modelId") or item.get("id") or item.get("name") or ""
            ).strip()
            lbl = str(item.get("name") or item.get("label") or mid).strip()
        else:
            continue
        if mid and mid not in seen:
            seen.add(mid)
            models.append(mid)
            if lbl:
                labels[mid] = lbl

    if not default_model and models:
        default_model = models[0]
    return models, default_model, labels


def _extract_models_from_payload(payload: Any) -> tuple[list[str], str]:
    models, default_model, _ = _extract_models_and_labels(payload)
    return models, default_model


def _model_config_id(sess_res: Any) -> str | None:
    if not isinstance(sess_res, dict):
        return None
    cfg_options = sess_res.get("configOptions")
    if not isinstance(cfg_options, list):
        return None
    for opt in cfg_options:
        if not isinstance(opt, dict):
            continue
        if opt.get("category") == "model" or opt.get("id") == "model":
            cid = str(opt.get("id") or "model").strip()
            return cid or "model"
    return None


def _extract_update_text(params: Any) -> str:
    if not isinstance(params, dict):
        return ""
    upd = params.get("update") if isinstance(params.get("update"), dict) else params
    kind = str(upd.get("sessionUpdate") or upd.get("type") or "")
    if kind and kind not in ("agent_message_chunk", "agent_message"):
        return ""

    content = upd.get("content")
    if isinstance(content, dict):
        ctype = content.get("type")
        if ctype in (None, "text") and isinstance(content.get("text"), str):
            return content["text"]
        return ""
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if (
                isinstance(item, dict)
                and item.get("type") in (None, "text")
                and isinstance(item.get("text"), str)
            ):
                parts.append(item["text"])
        return "".join(parts)
    if isinstance(upd.get("text"), str):
        return upd["text"]
    return ""


def _is_unsupported_rpc_error(exc: JsonRpcError) -> bool:
    msg_low = exc.message.lower()
    return exc.code == -32601 or any(
        tok in msg_low
        for tok in ("not supported", "unsupported", "unknown method", "method not found")
    )


def _accepts_images(init: dict[str, Any]) -> bool:
    caps = init.get("agentCapabilities")
    prompts = caps.get("promptCapabilities") if isinstance(caps, dict) else None
    return isinstance(prompts, dict) and prompts.get("image") is True


class AcpClient:
    """Isolated OpenCode `acp` stdio client."""

    def __init__(
        self,
        binary: str | Sequence[str] | None = None,
        *,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self._binary = binary
        self._extra_env = dict(extra_env or {})
        self._rpc: JsonRpcStdioClient | None = None
        self._init_result: dict[str, Any] | None = None

    def __enter__(self) -> AcpClient:
        self.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def start(self) -> None:
        if self._rpc is not None:
            return
        resolved = (
            self._binary
            if self._binary is not None
            else locate_executable("opencode")
        )
        require(resolved is not None, "OpenCode executable unavailable.")
        cmd = resolve_command(resolved, extra_args=("acp",))
        self._rpc = JsonRpcStdioClient(
            cmd,
            temp_prefix="cad-acp-",
            reverse_handler=_acp_reverse_handler,
            extra_env=self._extra_env,
        )
        self._rpc.start()

    def close(self) -> None:
        if self._rpc is not None:
            self._rpc.close()
            self._rpc = None
        self._init_result = None

    @property
    def malformed_lines(self) -> int:
        return self._rpc.malformed_lines if self._rpc is not None else 0

    @property
    def refused_requests(self) -> list[str]:
        return list(self._rpc.refused_requests) if self._rpc is not None else []

    def initialize(
        self,
        *,
        timeout: float = 15.0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        if self._rpc is None:
            self.start()
        assert self._rpc is not None
        if self._init_result is None:
            res = self._rpc.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientInfo": dict(CLIENT_INFO),
                    "clientCapabilities": {},
                },
                timeout=timeout,
                cancel_event=cancel_event,
            )
            self._init_result = res if isinstance(res, dict) else {}
        return self._init_result

    def _new_session(
        self,
        *,
        timeout: float = 15.0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        assert self._rpc is not None
        res = self._rpc.request(
            "session/new",
            {"cwd": self._rpc.cwd, "mcpServers": []},
            timeout=timeout,
            cancel_event=cancel_event,
        )
        require(isinstance(res, dict), "Invalid ACP session/new response.")
        sid = res.get("sessionId") or res.get("session_id")
        require(isinstance(sid, str) and bool(sid), "ACP session/new omitted sessionId.")
        return res

    def list_models(self, *, timeout: float = 20.0) -> dict[str, Any]:
        """Initialize ACP in an empty temp dir and discover available models."""
        if self._rpc is None:
            self.start()
        init_res = self.initialize(timeout=timeout)
        sess_res = self._new_session(timeout=timeout)
        models, default_model, labels = _extract_models_and_labels(sess_res)
        if not models:
            models, init_default, init_labels = _extract_models_and_labels(init_res)
            if not default_model:
                default_model = init_default
            if init_labels:
                labels = init_labels
        return {
            "ok": True,
            "models": models,
            "vision_models": None if _accepts_images(init_res) else [],
            "model_labels": labels,
            "default_model": default_model,
            "auth_route": "Subscription",
            "detail": (
                f"Connected to OpenCode ACP ({len(models)} model(s) listed)."
                if models
                else "Connected to OpenCode ACP."
            ),
        }

    def run_turn(
        self,
        prompt: str,
        *,
        model: str | None = None,
        image_png: bytes | None = None,
        on_delta: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Execute one isolated ACP prompt turn with hard tool/permission refusal."""
        if cancel_event is not None and cancel_event.is_set():
            return {
                "text": "",
                "model": model,
                "engine": "opencode",
                "cancelled": True,
                "usage": None,
            }
        if self._rpc is None:
            self.start()
        assert self._rpc is not None

        deadline = time.monotonic() + max(1.0, float(timeout))
        try:
            init = self.initialize(
                timeout=min(15.0, max(1.0, deadline - time.monotonic())),
                cancel_event=cancel_event,
            )
            if image_png is not None and not _accepts_images(init):
                raise VisionUnavailable(
                    "This OpenCode connection does not support image input."
                )
            sess_res = self._new_session(
                timeout=min(15.0, max(1.0, deadline - time.monotonic())),
                cancel_event=cancel_event,
            )
        except CancelledError:
            self._rpc.terminate()
            return {
                "text": "",
                "model": model,
                "engine": "opencode",
                "cancelled": True,
                "usage": None,
            }

        session_id = str(sess_res.get("sessionId") or sess_res.get("session_id"))
        _, default_model = _extract_models_from_payload(sess_res)
        effective_model = model or default_model or None

        if model:
            cfg_id = _model_config_id(sess_res)
            attempts: list[tuple[str, dict[str, Any]]] = []
            if cfg_id is not None:
                attempts.append(
                    (
                        "session/set_config_option",
                        {"sessionId": session_id, "configId": cfg_id, "value": model},
                    )
                )
            attempts.append(
                ("session/set_model", {"sessionId": session_id, "modelId": model})
            )
            try:
                for method_name, method_params in attempts:
                    try:
                        self._rpc.request(
                            method_name,
                            method_params,
                            timeout=min(10.0, max(1.0, deadline - time.monotonic())),
                            cancel_event=cancel_event,
                        )
                        break
                    except JsonRpcError as exc:
                        if not _is_unsupported_rpc_error(exc):
                            raise
                else:
                    if image_png is not None and model != default_model:
                        raise VisionUnavailable(
                            "OpenCode could not select the requested vision model."
                        )
            except CancelledError:
                self._rpc.terminate()
                return {
                    "text": "",
                    "model": effective_model,
                    "engine": "opencode",
                    "cancelled": True,
                    "usage": None,
                }

        content = [{"type": "text", "text": prompt}]
        if image_png is not None:
            content.append(
                {
                    "type": "image",
                    "mimeType": "image/png",
                    "data": base64.b64encode(image_png).decode("ascii"),
                }
            )
        _req_id, waiter = self._rpc.send_request(
            "session/prompt",
            {
                "sessionId": session_id,
                "prompt": content,
            },
        )

        chunks: list[str] = []
        total_bytes = 0
        usage: dict[str, Any] | None = None
        cancelled = False
        cancel_sent_at: float | None = None
        eof_seen = False

        def handle_notification(item: tuple[str, str | None, Any]) -> None:
            nonlocal total_bytes, eof_seen
            kind, method, params = item
            if kind == "eof":
                eof_seen = True
                return
            if method == "session/update":
                delta = _extract_update_text(params)
                if delta:
                    kept, total_bytes = append_bounded_utf8(
                        chunks, total_bytes, delta, MAX_RESPONSE_TEXT_BYTES
                    )
                    if kept and on_delta is not None:
                        on_delta(kept)

        def drain_notifications() -> None:
            while True:
                item = self._rpc.poll_notification(timeout=0.0) if self._rpc else None
                if item is None:
                    break
                handle_notification(item)

        while True:
            now = time.monotonic()
            if cancel_event is not None and cancel_event.is_set() and cancel_sent_at is None:
                cancelled = True
                cancel_sent_at = now
                self._rpc.notify("session/cancel", {"sessionId": session_id})

            if cancel_sent_at is not None and (now - cancel_sent_at) >= CANCEL_GRACE_SECONDS:
                self._rpc.terminate()
                drain_notifications()
                break

            if cancel_sent_at is None and now >= deadline:
                self._rpc.notify("session/cancel", {"sessionId": session_id})
                self._rpc.terminate()
                raise TimeoutError("OpenCode ACP turn timed out.")

            try:
                reply = waiter.get_nowait()
            except queue.Empty:
                reply = None

            if reply is not None:
                drain_notifications()
                if reply.get("_eof"):
                    if cancelled:
                        break
                    detail = self._rpc.stderr_summary()
                    raise ValueError(
                        clean_text(
                            f"OpenCode ACP exited before completing the turn. {detail}".strip(),
                            limit=400,
                        )
                    )
                if "error" in reply and reply["error"] is not None:
                    if cancelled:
                        break
                    err = reply["error"]
                    if isinstance(err, dict):
                        raise JsonRpcError(
                            int(err.get("code", -32000)),
                            str(err.get("message", "ACP session/prompt error")),
                            err.get("data"),
                        )
                    raise JsonRpcError(-32000, str(err))
                result = reply.get("result")
                if isinstance(result, dict):
                    if result.get("stopReason") == "cancelled":
                        cancelled = True
                    if isinstance(result.get("usage"), dict):
                        usage = result["usage"]
                    if not chunks and isinstance(result.get("text"), str):
                        kept, total_bytes = append_bounded_utf8(
                            chunks, total_bytes, result["text"], MAX_RESPONSE_TEXT_BYTES
                        )
                        if kept and on_delta is not None:
                            on_delta(kept)
                break

            wait_slice = 0.05
            if cancel_sent_at is not None:
                wait_slice = min(wait_slice, max(0.01, CANCEL_GRACE_SECONDS - (now - cancel_sent_at)))
            item = self._rpc.poll_notification(timeout=wait_slice)
            if item is not None:
                handle_notification(item)
                if eof_seen and cancelled:
                    break

        if cancelled:
            self._rpc.terminate()

        return {
            "text": "".join(chunks),
            "model": effective_model,
            "engine": "opencode",
            "cancelled": cancelled,
            "usage": usage,
        }
