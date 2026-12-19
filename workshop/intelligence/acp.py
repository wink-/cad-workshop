"""OpenCode ACP (Agent Client Protocol) client over isolated stdio JSON-RPC."""

from __future__ import annotations

import base64
import queue
import threading
import time
from typing import Any, Callable, Sequence

from ..parts.catalog import require
from .engines import (
    CANCEL_GRACE_SECONDS,
    CLIENT_INFO,
    TOOL_REFUSAL_ERROR,
    CancelledError,
    JsonRpcError,
    VisionUnavailable,
    _BaseStdioEngineClient,
    _is_unsupported_rpc_error,
    _TurnStreamState,
    clean_text,
    locate_executable,
)

PROTOCOL_VERSION = 1


def _acp_reverse_handler(
    _req_id: int | str, method: str, _params: Any
) -> dict[str, Any]:
    """Hard security boundary: refuse every reverse permission, filesystem, or terminal request."""
    if method == "session/request_permission":
        return {"result": {"outcome": {"outcome": "cancelled"}}}
    return TOOL_REFUSAL_ERROR


def _collect_model_items(
    raw_list: list[Any], *, allow_value: bool = False
) -> tuple[list[str], dict[str, str]]:
    models: list[str] = []
    seen: set[str] = set()
    labels: dict[str, str] = {}
    id_keys = ("value", "modelId", "id", "name") if allow_value else ("modelId", "id", "name")
    for item in raw_list:
        if isinstance(item, str):
            mid = item.strip()
            lbl = mid
        elif isinstance(item, dict):
            mid = ""
            for key in id_keys:
                val = item.get(key)
                if val:
                    mid = str(val).strip()
                    break
            lbl = str(item.get("name") or item.get("label") or mid).strip()
        else:
            continue
        if mid and mid not in seen:
            seen.add(mid)
            models.append(mid)
            if lbl:
                labels[mid] = lbl
    return models, labels


def _extract_models_and_labels(payload: Any) -> tuple[list[str], str, dict[str, str]]:
    if not isinstance(payload, dict):
        return [], "", {}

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
                models, labels = (
                    _collect_model_items(raw_opts, allow_value=True)
                    if isinstance(raw_opts, list)
                    else ([], {})
                )
                if models:
                    return models, default_model or models[0], labels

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

    models, labels = _collect_model_items(raw_list, allow_value=False)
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


def _accepts_images(init: dict[str, Any]) -> bool:
    caps = init.get("agentCapabilities")
    prompts = caps.get("promptCapabilities") if isinstance(caps, dict) else None
    return isinstance(prompts, dict) and prompts.get("image") is True


class AcpClient(_BaseStdioEngineClient):
    """Isolated OpenCode `acp` stdio client."""

    _engine_id = "opencode"
    _display_name = "OpenCode"
    _binary_name = "opencode"
    _extra_args = ("acp",)
    _temp_prefix = "cad-acp-"

    def __init__(
        self,
        binary: str | Sequence[str] | None = None,
        *,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        super().__init__(binary, extra_env=extra_env)
        self._init_result: dict[str, Any] | None = None

    def _locate_binary(self) -> str | None:
        return locate_executable(self._binary_name)

    def _reverse_handler(
        self, req_id: int | str, method: str, params: Any
    ) -> dict[str, Any]:
        return _acp_reverse_handler(req_id, method, params)

    def _reset_state(self) -> None:
        self._init_result = None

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
            return self._cancelled_result(model)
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
            return self._cancelled_result(model)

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
                return self._cancelled_result(effective_model)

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
            {"sessionId": session_id, "prompt": content},
        )

        state = _TurnStreamState(on_delta)

        def handle_notification(item: tuple[str, str | None, Any]) -> None:
            kind, method, params = item
            if kind == "eof":
                state.eof_seen = True
                return
            if method == "session/update":
                state.add_text(_extract_update_text(params))

        def drain_notifications() -> None:
            while True:
                item = self._rpc.poll_notification(timeout=0.0) if self._rpc else None
                if item is None:
                    break
                handle_notification(item)

        def send_cancel() -> None:
            if self._rpc is not None:
                self._rpc.notify("session/cancel", {"sessionId": session_id})

        while True:
            if state.check_control(
                self._rpc,
                cancel_event,
                deadline,
                send_cancel,
                "OpenCode ACP turn timed out.",
                on_grace_expire=drain_notifications,
            ):
                break

            try:
                reply = waiter.get_nowait()
            except queue.Empty:
                reply = None

            if reply is not None:
                drain_notifications()
                if reply.get("_eof"):
                    if state.cancelled:
                        break
                    detail = self._rpc.stderr_summary()
                    raise ValueError(
                        clean_text(
                            f"OpenCode ACP exited before completing the turn. {detail}".strip(),
                            limit=400,
                        )
                    )
                if "error" in reply and reply["error"] is not None:
                    if state.cancelled:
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
                        state.cancelled = True
                    if isinstance(result.get("usage"), dict):
                        state.usage = result["usage"]
                    if not state.chunks and isinstance(result.get("text"), str):
                        state.add_text(result["text"])
                break

            item = self._rpc.poll_notification(timeout=state.wait_slice())
            if item is not None:
                handle_notification(item)
                if state.eof_seen and state.cancelled:
                    break

        return state.finish(self._rpc, "opencode", effective_model)
