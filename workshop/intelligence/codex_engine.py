"""Native Codex `app-server --listen stdio://` client over isolated stdio JSON-RPC."""

from __future__ import annotations

import base64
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
CANCEL_GRACE_SECONDS = 1.5


def _codex_reverse_handler(
    _req_id: int | str, method: str, _params: Any
) -> dict[str, Any]:
    """Hard security boundary: immediately decline every approval or tool request."""
    low = method.lower()
    if low.endswith("requestapproval") or low.endswith("approval"):
        return {"result": {"decision": "decline"}}
    return {
        "error": {
            "code": -32000,
            "message": "Tool execution disabled in CAD Workshop.",
        }
    }


def _extract_codex_models(payload: Any) -> tuple[list[str], str]:
    if not isinstance(payload, dict):
        return [], ""
    raw_list = payload.get("data")
    if not isinstance(raw_list, list):
        raw_list = payload.get("models")
    if not isinstance(raw_list, list):
        return [], ""

    models: list[str] = []
    seen: set[str] = set()
    default_model = str(payload.get("defaultModel") or "")
    for item in raw_list:
        if isinstance(item, str):
            mid = item.strip()
            is_default = False
        elif isinstance(item, dict):
            mid = str(
                item.get("id") or item.get("model") or item.get("name") or ""
            ).strip()
            is_default = bool(item.get("isDefault") or item.get("default"))
        else:
            continue
        if mid and mid not in seen:
            seen.add(mid)
            models.append(mid)
            if is_default and not default_model:
                default_model = mid

    if not default_model and models:
        default_model = models[0]
    return models, default_model


def _text_only_models(payload: Any) -> set[str]:
    """Only exclude explicit incompatibilities. Older servers omit modalities."""
    if not isinstance(payload, dict):
        return set()
    entries = payload.get("data") or payload.get("models")
    if not isinstance(entries, list):
        return set()
    excluded = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        modalities = item.get("inputModalities")
        if isinstance(modalities, list) and "image" not in modalities:
            for key in ("id", "model", "name"):
                if isinstance(item.get(key), str):
                    excluded.add(item[key])
    return excluded


def _extract_codex_model_labels(payload: Any) -> dict[str, str]:
    if not isinstance(payload, dict):
        return {}
    raw_list = payload.get("data")
    if not isinstance(raw_list, list):
        raw_list = payload.get("models")
    if not isinstance(raw_list, list):
        return {}
    labels: dict[str, str] = {}
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        mid = str(
            item.get("id") or item.get("model") or item.get("name") or ""
        ).strip()
        if mid:
            lbl = str(item.get("displayName") or item.get("name") or mid).strip()
            if lbl:
                labels[mid] = lbl
    return labels


def _extract_delta_text(params: Any) -> str:
    if not isinstance(params, dict):
        return ""
    item_type = str(params.get("itemType") or params.get("type") or "")
    if item_type and item_type not in ("agentMessage", "agent_message", "message"):
        return ""
    delta = params.get("delta")
    if isinstance(delta, str):
        return delta
    if isinstance(delta, dict):
        if isinstance(delta.get("text"), str):
            return delta["text"]
    if isinstance(params.get("text"), str):
        return params["text"]
    return ""


def _extract_completed_text(item: Any) -> str:
    if not isinstance(item, dict):
        return ""
    item_type = str(item.get("type") or "")
    if item_type and item_type not in ("agentMessage", "agent_message", "message"):
        return ""
    if isinstance(item.get("text"), str):
        return item["text"]
    content = item.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if (
                isinstance(block, dict)
                and block.get("type") in (None, "text", "output_text")
                and isinstance(block.get("text"), str)
            ):
                parts.append(block["text"])
        return "".join(parts)
    return ""


class CodexAppServerClient:
    """Isolated Codex `app-server --listen stdio://` client."""

    def __init__(
        self,
        binary: str | Sequence[str] | None = None,
        *,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        self._binary = binary
        self._extra_env = dict(extra_env or {})
        self._rpc: JsonRpcStdioClient | None = None
        self._initialized = False

    def __enter__(self) -> CodexAppServerClient:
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
            else locate_executable("codex")
        )
        require(resolved is not None, "Codex executable unavailable.")
        cmd = resolve_command(
            resolved, extra_args=("app-server", "--listen", "stdio://")
        )
        self._rpc = JsonRpcStdioClient(
            cmd,
            temp_prefix="cad-codex-",
            reverse_handler=_codex_reverse_handler,
            extra_env=self._extra_env,
        )
        self._rpc.start()

    def close(self) -> None:
        if self._rpc is not None:
            self._rpc.close()
            self._rpc = None
        self._initialized = False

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
        if not self._initialized:
            res = self._rpc.request(
                "initialize",
                {"clientInfo": dict(CLIENT_INFO), "capabilities": {}},
                timeout=timeout,
                cancel_event=cancel_event,
            )
            self._rpc.notify("initialized", {})
            self._initialized = True
            return res if isinstance(res, dict) else {}
        return {}

    def _probe_auth_route(
        self,
        *,
        timeout: float = 10.0,
        require_subscription: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, str, str]:
        assert self._rpc is not None
        try:
            acct_res = self._rpc.request(
                "account/read",
                {},
                timeout=timeout,
                cancel_event=cancel_event,
            )
        except JsonRpcError as exc:
            if require_subscription:
                return False, "Unknown", "Could not verify ChatGPT sign-in."
            if exc.code == -32601 or "not found" in exc.message.lower():
                return True, "Subscription", ""
            return True, "Unknown", exc.message
        if not isinstance(acct_res, dict):
            if require_subscription:
                return False, "Unknown", "Could not verify ChatGPT sign-in."
            return True, "Subscription", ""
        account = acct_res.get("account")
        requires_auth = bool(acct_res.get("requiresOpenaiAuth"))
        if account is None and requires_auth:
            return False, "Unknown", "Codex CLI is not signed in."
        if isinstance(account, dict):
            acct_type = str(account.get("type") or "").lower()
            if acct_type in ("chatgpt", "subscription"):
                return True, "Subscription", ""
            if acct_type:
                return True, "Unknown", f"Codex account type is {acct_type}."
        if require_subscription:
            return False, "Unknown", "ChatGPT sign-in required."
        return True, "Subscription", ""

    def list_models(self, *, timeout: float = 20.0) -> dict[str, Any]:
        """Initialize Codex app-server in an empty temp dir and list available models."""
        if self._rpc is None:
            self.start()
        assert self._rpc is not None
        self.initialize(timeout=timeout)
        res = self._rpc.request("model/list", {}, timeout=timeout)
        models, default_model = _extract_codex_models(res)
        labels = _extract_codex_model_labels(res)
        auth_ok, auth_route, auth_detail = self._probe_auth_route(timeout=timeout)
        if not auth_ok:
            return {
                "ok": False,
                "models": [],
                "model_labels": {},
                "default_model": "",
                "auth_route": "Unknown",
                "detail": auth_detail,
            }
        detail = (
            auth_detail
            or (
                f"Connected to Codex app-server ({len(models)} model(s) listed)."
                if models
                else "Connected to Codex app-server."
            )
        )
        excluded = _text_only_models(res)
        vision_models = None
        if auth_route != "Subscription":
            vision_models = []
        elif excluded:
            vision_models = [model for model in models if model not in excluded]
        return {
            "ok": True,
            "models": models,
            "vision_models": vision_models,
            "model_labels": labels,
            "default_model": default_model,
            "auth_route": auth_route,
            "detail": detail,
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
        """Execute one isolated Codex app-server turn with read-only sandbox and decline boundary."""
        if cancel_event is not None and cancel_event.is_set():
            return {
                "text": "",
                "model": model,
                "engine": "codex",
                "cancelled": True,
                "usage": None,
            }
        if self._rpc is None:
            self.start()
        assert self._rpc is not None

        deadline = time.monotonic() + max(1.0, float(timeout))
        default_model = ""
        model_res = None
        try:
            self.initialize(
                timeout=min(15.0, max(1.0, deadline - time.monotonic())),
                cancel_event=cancel_event,
            )
            try:
                model_res = self._rpc.request(
                    "model/list",
                    {},
                    timeout=min(15.0, max(1.0, deadline - time.monotonic())),
                    cancel_event=cancel_event,
                )
                _, default_model = _extract_codex_models(model_res)
            except JsonRpcError as exc:
                if exc.code != -32601:
                    raise

            if image_png is not None:
                ok, route, _ = self._probe_auth_route(
                    require_subscription=True,
                    timeout=min(10.0, max(1.0, deadline - time.monotonic())),
                    cancel_event=cancel_event,
                )
                if not ok or route != "Subscription":
                    raise VisionUnavailable(
                        "Sign in to Codex with ChatGPT to read images."
                    )
                if (model or default_model) in _text_only_models(model_res):
                    raise VisionUnavailable("Choose a Codex model with image input.")

            thread_params: dict[str, Any] = {
                "cwd": self._rpc.cwd,
                "approvalPolicy": "never",
                "sandbox": "read-only",
                "ephemeral": True,
            }
            if model:
                thread_params["model"] = model
            thread_res = self._rpc.request(
                "thread/start",
                thread_params,
                timeout=min(15.0, max(1.0, deadline - time.monotonic())),
                cancel_event=cancel_event,
            )
            require(
                isinstance(thread_res, dict), "Invalid Codex thread/start response."
            )
            thread_obj = thread_res.get("thread")
            thread_id = (
                thread_obj.get("id")
                if isinstance(thread_obj, dict)
                else thread_res.get("threadId")
            )
            require(
                isinstance(thread_id, str) and bool(thread_id),
                "Codex thread/start omitted thread id.",
            )

            turn_params: dict[str, Any] = {
                "threadId": thread_id,
                "input": [{"type": "text", "text": prompt}],
            }
            if image_png is not None:
                encoded = base64.b64encode(image_png).decode("ascii")
                turn_params["input"].append(
                    {"type": "image", "url": f"data:image/png;base64,{encoded}"}
                )
            if model:
                turn_params["model"] = model
            turn_res = self._rpc.request(
                "turn/start",
                turn_params,
                timeout=min(15.0, max(1.0, deadline - time.monotonic())),
                cancel_event=cancel_event,
            )
            turn_obj = turn_res.get("turn") if isinstance(turn_res, dict) else None
            turn_id = (
                turn_obj.get("id")
                if isinstance(turn_obj, dict)
                else (turn_res.get("turnId") if isinstance(turn_res, dict) else None)
            )
        except CancelledError:
            self._rpc.terminate()
            return {
                "text": "",
                "model": model or default_model or None,
                "engine": "codex",
                "cancelled": True,
                "usage": None,
            }

        effective_model = model or default_model or None
        chunks: list[str] = []
        total_bytes = 0
        streamed_item_ids: set[str] = set()
        has_any_delta = False
        usage: dict[str, Any] | None = None
        cancelled = False
        cancel_sent_at: float | None = None

        while True:
            now = time.monotonic()
            if cancel_event is not None and cancel_event.is_set() and cancel_sent_at is None:
                cancelled = True
                cancel_sent_at = now
                interrupt_params: dict[str, Any] = {"threadId": thread_id}
                if isinstance(turn_id, str) and turn_id:
                    interrupt_params["turnId"] = turn_id
                self._rpc.send_request("turn/interrupt", interrupt_params)

            if cancel_sent_at is not None and (now - cancel_sent_at) >= CANCEL_GRACE_SECONDS:
                self._rpc.terminate()
                break

            if cancel_sent_at is None and now >= deadline:
                interrupt_params = {"threadId": thread_id}
                if isinstance(turn_id, str) and turn_id:
                    interrupt_params["turnId"] = turn_id
                self._rpc.send_request("turn/interrupt", interrupt_params)
                self._rpc.terminate()
                raise TimeoutError("Codex app-server turn timed out.")

            wait_slice = 0.05
            if cancel_sent_at is not None:
                wait_slice = min(
                    wait_slice, max(0.01, CANCEL_GRACE_SECONDS - (now - cancel_sent_at))
                )
            item = self._rpc.poll_notification(timeout=wait_slice)
            if item is None:
                continue
            kind, method, params = item
            if kind == "eof":
                if cancelled:
                    break
                detail = self._rpc.stderr_summary()
                raise ValueError(
                    clean_text(
                        f"Codex app-server exited before completing the turn. {detail}".strip(),
                        limit=400,
                    )
                )

            if method in ("item/agentMessage/delta", "item/delta"):
                delta = _extract_delta_text(params)
                if delta:
                    item_id = (
                        params.get("itemId") or params.get("item_id")
                        if isinstance(params, dict)
                        else None
                    )
                    if isinstance(item_id, str) and item_id:
                        streamed_item_ids.add(item_id)
                    has_any_delta = True
                    kept, total_bytes = append_bounded_utf8(
                        chunks, total_bytes, delta, MAX_RESPONSE_TEXT_BYTES
                    )
                    if kept and on_delta is not None:
                        on_delta(kept)
            elif method == "item/completed":
                completed_item = (
                    params.get("item")
                    if isinstance(params, dict) and isinstance(params.get("item"), dict)
                    else params
                )
                item_id = (
                    completed_item.get("id")
                    if isinstance(completed_item, dict)
                    else None
                ) or (
                    params.get("itemId") or params.get("item_id")
                    if isinstance(params, dict)
                    else None
                )
                already_streamed = (
                    isinstance(item_id, str) and item_id in streamed_item_ids
                ) or (not item_id and has_any_delta)
                if not already_streamed:
                    text = _extract_completed_text(completed_item)
                    if text:
                        kept, total_bytes = append_bounded_utf8(
                            chunks, total_bytes, text, MAX_RESPONSE_TEXT_BYTES
                        )
                        if kept and on_delta is not None:
                            on_delta(kept)
            elif method == "turn/completed":
                if isinstance(params, dict):
                    turn_info = (
                        params.get("turn")
                        if isinstance(params.get("turn"), dict)
                        else params
                    )
                    status = str(turn_info.get("status") or "").lower()
                    if isinstance(turn_info.get("usage"), dict):
                        usage = turn_info["usage"]
                    elif isinstance(params.get("usage"), dict):
                        usage = params["usage"]
                    if status in ("interrupted", "cancelled"):
                        cancelled = True
                    elif status == "failed" and not cancelled:
                        err = turn_info.get("error") or params.get("error") or "Codex turn failed."
                        msg = err.get("message") if isinstance(err, dict) else str(err)
                        raise ValueError(clean_text(msg, limit=400))
                break
            elif method == "turn/failed":
                if cancelled:
                    break
                err = params.get("error") if isinstance(params, dict) else None
                msg = (
                    err.get("message")
                    if isinstance(err, dict)
                    else (
                        params.get("message")
                        if isinstance(params, dict)
                        else "Codex turn failed."
                    )
                )
                raise ValueError(clean_text(msg or "Codex turn failed.", limit=400))

        if cancelled:
            self._rpc.terminate()

        return {
            "text": "".join(chunks),
            "model": effective_model,
            "engine": "codex",
            "cancelled": cancelled,
            "usage": usage,
        }
