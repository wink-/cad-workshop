"""Studio agent, subscription engine probe, and async turn control routes."""

import re
import secrets
import sys
import threading
import time

from ..parts.catalog import require

AGENT_IDENTITY = frozenset(
    {"name", "sha", "revision", "digest", "intent_sha", "edit_id"}
)


def _get_engines():
    """Read `workshop.app._engines` dynamically so test patches apply cleanly."""
    app_mod = sys.modules.get(__package__)
    if app_mod is not None:
        eng = getattr(app_mod, "_engines", None)
        if eng is not None:
            return eng
    try:
        from ..intelligence import engines as eng_mod
    except ImportError:
        return None
    if app_mod is not None:
        app_mod._engines = eng_mod
    return eng_mod


class _FallbackTurnManager:
    """In-memory bounded turn manager used if workshop.intelligence.engines is absent."""

    MAX_EVENTS = 512
    MAX_TEXT_BYTES = 256 * 1024
    TURN_TTL_S = 180.0

    def __init__(self):
        self._lock = threading.Lock()
        self._turns = {}

    def _prune_locked(self):
        now = time.monotonic()
        expired = [
            tid
            for tid, entry in self._turns.items()
            if entry["status"] != "running" and now - entry["updated_at"] > self.TURN_TTL_S
        ]
        for tid in expired:
            self._turns.pop(tid, None)

    def start_turn(self, scope_key, fn):
        turn_id = secrets.token_urlsafe(16)
        cancel_event = threading.Event()
        entry = {
            "turn_id": turn_id,
            "scope_key": scope_key,
            "status": "running",
            "events": [],
            "text_bytes": 0,
            "result": None,
            "error": None,
            "cancel_event": cancel_event,
            "updated_at": time.monotonic(),
        }
        with self._lock:
            self._prune_locked()
            self._turns[turn_id] = entry

        def emit(ev):
            if not isinstance(ev, dict):
                return
            ev_type = str(ev.get("type") or "status")
            with self._lock:
                if turn_id not in self._turns:
                    return
                entry["updated_at"] = time.monotonic()
                if ev_type == "delta":
                    chunk = str(ev.get("text") or "")
                    chunk_bytes = len(chunk.encode("utf8"))
                    if entry["text_bytes"] + chunk_bytes > self.MAX_TEXT_BYTES:
                        return
                    entry["text_bytes"] += chunk_bytes
                if len(entry["events"]) < self.MAX_EVENTS:
                    entry["events"].append(dict(ev))
                if ev_type == "done":
                    entry["status"] = "done"
                    entry["result"] = ev.get("result")
                elif ev_type == "error":
                    entry["status"] = "error"
                    entry["error"] = ev.get("error") or "Turn failed."
                elif ev_type == "cancelled":
                    entry["status"] = "cancelled"

        def worker():
            try:
                fn(emit, cancel_event)
                with self._lock:
                    if entry["status"] == "running":
                        entry["status"] = "cancelled" if cancel_event.is_set() else "done"
                        entry["updated_at"] = time.monotonic()
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    if entry["status"] == "running":
                        entry["status"] = "cancelled" if cancel_event.is_set() else "error"
                        entry["error"] = str(exc)[:400] or "Turn failed."
                        entry["updated_at"] = time.monotonic()

        thread = threading.Thread(
            target=worker, name=f"cad-turn-{turn_id[:8]}", daemon=True
        )
        thread.start()
        return turn_id

    def poll_events(self, turn_id, cursor=0):
        with self._lock:
            self._prune_locked()
            entry = self._turns.get(turn_id)
            require(entry is not None, "Unknown or expired turn.")
            events = entry["events"][cursor:]
            next_cursor = cursor + len(events)
            return {
                "turn_id": turn_id,
                "status": entry["status"],
                "events": [dict(e) for e in events],
                "cursor": next_cursor,
                "result": entry["result"],
                "error": entry["error"],
            }

    def interrupt_turn(self, turn_id):
        with self._lock:
            entry = self._turns.get(turn_id)
            require(entry is not None, "Unknown or expired turn.")
            entry["cancel_event"].set()
            entry["updated_at"] = time.monotonic()
            return {
                "turn_id": turn_id,
                "status": entry["status"],
                "interrupted": True,
            }

    def close_all(self):
        with self._lock:
            for entry in self._turns.values():
                entry["cancel_event"].set()


def _make_turn_manager():
    eng_mod = _get_engines()
    if eng_mod is not None and hasattr(eng_mod, "TurnManager"):
        return eng_mod.TurnManager()
    return _FallbackTurnManager()


def run_async_turn(emit, cancel_event, fn, *, value_error_default, fallback_error):
    """Execute a background turn with shared cancellation and sanitized error handling."""
    from ..intelligence import agent

    try:
        res = fn(emit, cancel_event)
        if res is None or cancel_event.is_set():
            emit({"type": "cancelled"})
        else:
            emit({"type": "done", "result": res})
    except ValueError as exc:
        if cancel_event.is_set():
            emit({"type": "cancelled"})
        else:
            emit(
                {
                    "type": "error",
                    "error": agent._clean_text(str(exc), limit=400)
                    or value_error_default,
                }
            )
    except Exception:  # noqa: BLE001
        if cancel_event.is_set():
            emit({"type": "cancelled"})
        else:
            emit({"type": "error", "error": fallback_error})


def dispatch_turn_control(session, q):
    """Poll active turn events or interrupt a turn without holding session.lock."""
    session.guard_workspace()
    op = q.get("op")
    action = q.get("action")
    require(
        op in ("agent", "designer") and action in ("events", "interrupt"),
        "Unsupported turn control request.",
    )
    if action == "events":
        require(
            q.keys() <= {"op", "action", "turn_id", "cursor"},
            f"Unexpected {op} events options.",
        )
        turn_id = q.get("turn_id")
        require(isinstance(turn_id, str) and bool(turn_id), "Missing turn_id.")
        cursor = q.get("cursor", 0)
        require(type(cursor) is int and cursor >= 0, "Invalid event cursor.")
        return session.turns.poll_events(turn_id, cursor=cursor)
    require(
        q.keys() == {"op", "action", "turn_id"},
        f"Unexpected {op} interrupt options.",
    )
    turn_id = q.get("turn_id")
    require(isinstance(turn_id, str) and bool(turn_id), "Missing turn_id.")
    return session.turns.interrupt_turn(turn_id)


def dispatch_agent_models(session, q):
    """Probe subscription engine models without holding session.lock."""
    from ..intelligence import agent

    session.guard_workspace()
    require(
        q.keys() == {"op", "action", "provider"},
        "Unexpected agent models options.",
    )
    provider = q.get("provider")
    require(
        isinstance(provider, str) and provider in agent.SUBSCRIPTION_PROVIDERS,
        "Choose a subscription engine (opencode or codex).",
    )
    require(
        not session.demo,
        "Subscription engines require a personal session without --demo.",
    )
    eng_mod = _get_engines()
    require(eng_mod is not None, "Subscription engines are unavailable.")
    res = eng_mod.probe_engine_models(provider, demo=session.demo)
    session.guard_workspace()
    return res


def _start_agent_turn(session, entry, info):
    """Launch an asynchronous background agent turn."""
    from ..intelligence import agent

    scope_key = f"agent:{entry['project_key'] or 'home'}"

    def _run_body(emit, cancel_event):
        emit(
            {
                "type": "status",
                "text": f"Connecting to {entry['provider_name']}…",
            }
        )

        def _on_delta(chunk):
            if isinstance(chunk, str) and chunk:
                emit({"type": "delta", "text": chunk})

        if entry["provider"] in agent.SUBSCRIPTION_PROVIDERS:
            raw = agent.run_subscription(
                entry["provider"],
                entry["model"],
                entry["payload"],
                on_delta=_on_delta,
                cancel_event=cancel_event,
            )
        elif entry["remote"]:
            raw = agent.run_remote(
                entry["provider"], entry["model"], entry["payload"]
            )
            if raw:
                _on_delta(raw)
        else:
            raw = agent.run_ollama(entry["model"], entry["payload"])
            if raw:
                _on_delta(raw)
        if cancel_event.is_set():
            return None
        parsed = agent.parse_reply(raw, info)
        return {
            "provider": entry["provider"],
            "provider_name": entry["provider_name"],
            "model": entry["model"],
            "remote": entry["remote"],
            **parsed,
        }

    def _run_agent_turn(emit, cancel_event):
        run_async_turn(
            emit,
            cancel_event,
            _run_body,
            value_error_default="Agent request failed.",
            fallback_error="The selected AI engine failed. Check status and try again.",
        )

    turn_id = session.turns.start_turn(scope_key, _run_agent_turn)
    return {
        "turn_id": turn_id,
        "status": "running",
        "provider": entry["provider"],
        "provider_name": entry["provider_name"],
        "model": entry["model"],
        "remote": entry["remote"],
    }


def _consume_agent_challenge(session, q, projects_mod):
    from ..review import records

    require(
        q.keys() <= ({"op", "action", "challenge", "remember"} | AGENT_IDENTITY),
        "Unexpected confirmation options.",
    )
    challenge = q.get("challenge")
    require(
        isinstance(challenge, str) and bool(challenge),
        "The request confirmation expired. Submit again.",
    )
    if "remember" in q:
        require(type(q["remember"]) is bool, "Remember flag must be a boolean.")
    entry = session.agent_challenges.pop(challenge, None)
    require(
        entry is not None,
        "The request confirmation expired. Submit again.",
    )
    session.guard_workspace()
    from ..intelligence import agent

    if session.demo and (
        entry["remote"] or entry["provider"] in agent.SUBSCRIPTION_PROVIDERS
    ):
        raise ValueError(
            "API keys and subscription engines require a personal session without --demo."
        )
    if entry["project_key"] is not None:
        if "name" in q:
            require(
                q["name"] == entry["project_key"],
                "The project changed before sending. Review again.",
            )
        if "digest" in q:
            require(
                q["digest"] == entry["digest"],
                "The project changed before sending. Review again.",
            )
        folder = projects_mod.folder_at(session.projects, entry["project_key"])
        rec = records.read(folder)
        require(
            rec.digest == entry["digest"],
            "The project changed before sending. Review again.",
        )
        info = projects_mod.describe(folder)
        if entry.get("joinery"):
            info["joinery"] = True
        if "selected_piece" in entry:
            from .inspection import selected_context

            info = selected_context(info, rec, entry["selected_piece"])
    else:
        require(
            not (q.keys() & AGENT_IDENTITY),
            "The project changed before sending. Review again.",
        )
        info = None
    if q.get("remember") is True:
        session.agent_consents.add((entry["provider"], entry["project_key"]))
    return entry, info


def _handle_agent(session, q, projects_mod, assistant, capabilities, records):
    from ..intelligence import agent

    action = q.get("action")
    require(
        isinstance(action, str)
        and action
        in (
            "options",
            "models",
            "prepare",
            "confirm",
            "start",
            "events",
            "interrupt",
            "cancel",
        ),
        "Choose an agent action.",
    )
    if action in ("events", "interrupt"):
        return dispatch_turn_control(session, q)
    if action == "options":
        require(q.keys() == {"op", "action"}, "Unexpected agent options.")
        return agent.options(demo=session.demo, default_ollama=session.model) | {
            "consented_providers": sorted(
                {prov for prov, _ in session.agent_consents}
            )
        }
    if action == "models":
        return dispatch_agent_models(session, q)
    if action == "cancel":
        require(
            q.keys() <= ({"op", "action", "challenge"} | AGENT_IDENTITY),
            "Unexpected cancel options.",
        )
        challenge = q.get("challenge")
        if isinstance(challenge, str):
            session.agent_challenges.pop(challenge, None)
        return {"cancelled": True}
    if action == "confirm":
        entry, info = _consume_agent_challenge(session, q, projects_mod)
        if entry["provider"] in agent.SUBSCRIPTION_PROVIDERS:
            raw = agent.run_subscription(
                entry["provider"], entry["model"], entry["payload"]
            )
        elif entry["remote"]:
            raw = agent.run_remote(
                entry["provider"], entry["model"], entry["payload"]
            )
        else:
            raw = agent.run_ollama(entry["model"], entry["payload"])
        parsed = agent.parse_reply(raw, info)
        return {
            "provider": entry["provider"],
            "provider_name": entry["provider_name"],
            "model": entry["model"],
            "remote": entry["remote"],
            **parsed,
        }
    if action == "start":
        entry, info = _consume_agent_challenge(session, q, projects_mod)
        return _start_agent_turn(session, entry, info)

    # action == "prepare"
    require(
        q.keys()
        <= (
            {
                "op",
                "action",
                "provider",
                "model",
                "message",
                "selected_piece",
                "allow_joinery",
                "history",
                "skills",
                "review",
            }
            | AGENT_IDENTITY
        ),
        "Unexpected agent options.",
    )
    provider = q.get("provider")
    require(
        isinstance(provider, str)
        and (
            provider == "offline"
            or provider in agent.SUPPORTED_PROVIDERS
            or provider in agent.SUBSCRIPTION_PROVIDERS
        ),
        "Choose a supported AI provider.",
    )
    message = q.get("message")
    require(
        isinstance(message, str)
        and 1 <= len(message.strip()) <= 2000
        and len(message) <= 2000,
        "Enter a message of 1 to 2,000 characters.",
    )
    if "review" in q:
        require(type(q["review"]) is bool, "Review flag must be a boolean.")
    review = bool(q.get("review", False))
    skills = q.get("skills")
    if skills is not None:
        installed = assistant.skills()
        require(
            isinstance(skills, (list, tuple))
            and all(isinstance(k, str) and k in installed for k in skills),
            "Choose installed skills.",
        )
    if "name" in q:
        require(isinstance(q["name"], str), "Select a project.")
        folder = projects_mod.folder_at(session.projects, q["name"])
        projects_mod.guard(folder, q)
        rec = records.read(folder)
        require(
            q.get("digest") == rec.digest,
            "Refresh this project first.",
        )
        info = projects_mod.describe(folder)
        if "selected_piece" in q:
            from .inspection import selected_context

            info = selected_context(info, rec, q["selected_piece"])
        project_key = folder.name
        digest = rec.digest
    else:
        require(
            not (q.keys() & AGENT_IDENTITY) and "selected_piece" not in q,
            "Unexpected project identity.",
        )
        info = None
        project_key = None
        digest = None
    try:
        cap_profile = capabilities.adapt.profile(demo=session.demo)
    except Exception:  # noqa: BLE001 - station profile is advisory
        cap_profile = None
    if provider == "offline":
        require(
            q.get("model") in (None, ""),
            "Offline commands do not use a model.",
        )
        result = agent.offline_reply(
            message,
            project_info=info,
            active_skills=skills,
            capability_profile=cap_profile,
        )
        return {
            "provider": "offline",
            "provider_name": "Offline commands",
            "model": None,
            "remote": False,
            "local": result.get("local", False),
            **result,
        }
    if session.demo and (
        provider in agent.CLOUD_PROVIDERS
        or provider in agent.SUBSCRIPTION_PROVIDERS
    ):
        raise ValueError(
            "API keys and subscription engines require a personal session without --demo."
        )
    model = q.get("model")
    if model is None or model == "":
        opts = agent.options(demo=session.demo, default_ollama=session.model)
        if provider in agent.SUBSCRIPTION_PROVIDERS:
            eng_opts = next(
                (
                    item
                    for item in opts.get("engines", [])
                    if item["id"] == provider
                ),
                None,
            )
            model = (
                eng_opts["default_model"]
                if eng_opts and eng_opts.get("default_model")
                else None
            )
        else:
            prov_opts = next(
                (item for item in opts["providers"] if item["id"] == provider),
                None,
            )
            model = (
                prov_opts["default_model"]
                if prov_opts and prov_opts.get("default_model")
                else (
                    session.model
                    if provider == "ollama" and session.model
                    else agent.CHAT_MODELS[provider][0]
                )
            )
    else:
        require(isinstance(model, str), "Choose a valid model ID.")
    if (q.get("allow_joinery") is True and info and info.get("kind") == "wood" and "selected_piece" not in q
            and rec.data.get("frame") == "explicit"
            and re.search(r"\b(?:joinery|joints?|screws?|pockets?|fasten(?:ers?|ing)?|"
                          r"counterbores?|recess(?:es)?|pulls?|handles?|slides?)\b", message, re.I)):
        from .joinery import context
        info["joinery"] = context(rec)
    prepared = agent.prepare(
        provider,
        model,
        message,
        history=q.get("history"),
        project_info=info,
        active_skills=skills,
        capability_profile=cap_profile,
        demo=session.demo,
    )
    entry = {
        "provider": provider,
        "model": prepared["model"],
        "remote": prepared["remote"],
        "provider_name": prepared["provider_name"],
        "payload": prepared["payload"],
        "project_key": project_key,
        "joinery": bool(info and info.get("joinery")),
        "digest": digest,
    }
    if "selected_piece" in q:
        entry["selected_piece"] = q["selected_piece"]
    if (provider, project_key) in session.agent_consents and not review:
        if provider in agent.SUBSCRIPTION_PROVIDERS:
            return _start_agent_turn(session, entry, info)
        if prepared["remote"]:
            raw = agent.run_remote(
                provider, prepared["model"], prepared["payload"]
            )
        else:
            raw = agent.run_ollama(prepared["model"], prepared["payload"])
        session.guard_workspace()
        parsed = agent.parse_reply(raw, info)
        return {
            "provider": provider,
            "provider_name": prepared["provider_name"],
            "model": prepared["model"],
            "remote": prepared["remote"],
            **parsed,
        }
    while len(session.agent_challenges) >= 8:
        session.agent_challenges.pop(next(iter(session.agent_challenges)))
    challenge = secrets.token_urlsafe()
    session.agent_challenges[challenge] = entry
    return {
        "challenge": challenge,
        "provider": provider,
        "provider_name": prepared["provider_name"],
        "model": prepared["model"],
        "remote": prepared["remote"],
        "context_summary": prepared["context_summary"],
        "prompt_preview": prepared["prompt_preview"],
    }
