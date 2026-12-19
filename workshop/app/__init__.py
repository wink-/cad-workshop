"""Local CAD Workshop application. Only trusted static assets are served directly."""

import argparse
import base64
import copy
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import re
import secrets
import signal
import subprocess
import threading
import time
from contextlib import nullcontext
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

import psutil

from .. import core, machine
from ..parts.catalog import require
from . import lifecycle

try:
    from . import auth
except ImportError:  # pragma: no cover - populated when workshop/app/auth.py is integrated
    auth = None

try:
    from ..intelligence import engines as _engines
except ImportError:  # pragma: no cover - populated when engines-core merges
    _engines = None


def _get_engines():
    global _engines
    if _engines is None:
        try:
            from ..intelligence import engines as eng_mod

            _engines = eng_mod
        except ImportError:
            return None
    return _engines


def _get_settings():
    try:
        from .. import settings as settings_mod

        return settings_mod
    except ImportError:
        return None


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

        thread = threading.Thread(target=worker, name=f"cad-turn-{turn_id[:8]}", daemon=True)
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

_HOST_RE = re.compile(r"^(\[[0-9a-f:]+\]|[a-z0-9.-]+)(:\d{1,5})?$")
_CSP_BASE = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
    "script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:; media-src blob:"
)
_CSP_LOGIN = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
    "script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:"
)


def _auth():
    global auth
    if auth is None:
        from . import auth as auth_mod

        auth = auth_mod
    return auth


def _normalize_sse_item(item):
    if isinstance(item, dict):
        event_type = item.get("event") or item.get("type") or "message"
        if "data" in item and isinstance(item["data"], dict):
            data = item["data"]
        elif "payload" in item and isinstance(item["payload"], dict):
            data = item["payload"]
        else:
            data = item
    elif isinstance(item, tuple) and len(item) >= 2:
        event_type, data = item[0], item[1]
    else:
        event_type, data = "message", {"value": item}
    clean_type = re.sub(r"[^A-Za-z0-9_.-]", "_", str(event_type or "message"))
    return clean_type, data


def _login_html(error_message="", *, passphrase_configured=True):
    err_block = (
        f'<p class="loginError" role="alert">{html_escape(error_message)}</p>'
        if error_message
        else ""
    )
    if passphrase_configured:
        form_block = (
            '<form method="post" action="/auth/login" class="loginForm">'
            '<label for="passphrase">Workspace passphrase</label>'
            '<input id="passphrase" name="passphrase" type="password" '
            'autocomplete="current-password" required autofocus />'
            '<button type="submit" class="primary">Sign in</button>'
            "</form>"
        )
    else:
        form_block = (
            '<p class="notice">Passphrase sign-in is not configured. '
            "Access this workspace via your configured trusted proxy or run "
            "<code>cad auth set-passphrase</code>.</p>"
        )
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "  <head>\n"
        '    <meta charset="utf-8" />\n'
        '    <meta name="viewport" content="width=device-width, initial-scale=1" />\n'
        "    <title>Sign in · CAD Workshop</title>\n"
        '    <link rel="stylesheet" href="/style.css" />\n'
        '    <link rel="icon" href="data:," />\n'
        "  </head>\n"
        '  <body class="loginPage">\n'
        '    <main class="loginWrap">\n'
        '      <section class="panel loginCard">\n'
        '        <div class="loginBrand">\n'
        '          <svg width="36" height="36" viewBox="0 0 36 36" fill="none" aria-hidden="true">\n'
        '            <path d="m18 1 15 8.5-15 8.7L3 9.5Z" fill="#88f0d0" />\n'
        '            <path d="M3 12.6 16.5 20v15L3 27Z" fill="#2fc29c" />\n'
        '            <path d="M33 12.6 19.5 20v15L33 27Z" fill="#62dcba" />\n'
        '            <path d="m11 9.5 7-4 7 4-7 4Z" fill="#132d30" />\n'
        "          </svg>\n"
        "          <div><h1>CAD Workshop</h1><p>Self-hosted Studio</p></div>\n"
        "        </div>\n"
        f"        {err_block}\n"
        f"        {form_block}\n"
        "      </section>\n"
        "    </main>\n"
        "  </body>\n"
        "</html>\n"
    ).encode("utf-8")

STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/viewer.js": ("viewer.js", "text/javascript"),
    "/js/agent.js": ("js/agent.js", "text/javascript"),
    "/js/api.js": ("js/api.js", "text/javascript"),
    "/js/cart-motion.js": ("js/cart-motion.js", "text/javascript"),
    "/js/cart-collisions.js": ("js/cart-collisions.js", "text/javascript"),
    "/cart-motion.css": ("cart-motion.css", "text/css"),
    "/js/settings.js": ("js/settings.js", "application/javascript"),
    "/js/shared.js": ("js/shared.js", "text/javascript"),
    "/js/table.js": ("js/table.js", "text/javascript"),
    "/js/ui.js": ("js/ui.js", "text/javascript"),
    "/js/views/design.js": ("js/views/design.js", "text/javascript"),
    "/js/views/engineering.js": ("js/views/engineering.js", "text/javascript"),
    "/js/views/fleet.js": ("js/views/fleet.js", "text/javascript"),
    "/js/views/home.js": ("js/views/home.js", "text/javascript"),
    "/js/views/packet.js": ("js/views/packet.js", "text/javascript"),
    "/motion.css": ("motion.css", "text/css"),
    "/js/views/motion.js": ("js/views/motion.js", "text/javascript"),
    "/js/views/zen.js": ("js/views/zen.js", "text/javascript"),
}
LIMIT = 2_000_000
INTAKE_BODY_LIMIT = 18_000_000
JOB_FIELDS = (
    "id",
    "project",
    "task",
    "status",
    "reason",
    "created",
    "updated",
    "renderer",
    "retry_of",
    "ram_mib",
    "vram_mib",
    "disk_mib",
    "study",
    "native",
    "cpu",
    "elapsed_s",
)
AGENT_IDENTITY = frozenset(
    {"name", "sha", "revision", "digest", "intent_sha", "edit_id"}
)
CLOUD_JOB_ACTIONS = (
    "status",
    "list",
    "usage",
    "preview",
    "propose",
    "approve",
    "reject",
    "run",
    "kill",
    "sweep",
    "alerts",
    "ack-alert",
)
CLOUD_JOB_FIELDS = (
    "id",
    "job_id",
    "project",
    "task",
    "provider",
    "gpu_tier",
    "device",
    "size",
    "samples",
    "assembly",
    "framing",
    "high_mem",
    "spot",
    "auth",
    "compute",
    "study",
    "native",
    "requested_by",
    "status",
    "human_action_required",
    "approved_by",
    "approved_at",
    "rejected_reason",
    "revision",
    "source_sha256",
    "record_sha256",
    "live_sha256",
    "expected_s",
    "notice_s",
    "warn_s",
    "critical_s",
    "hard_timeout_s",
    "heartbeat_timeout_s",
    "session_id",
    "session_active",
    "progress_stage",
    "last_heartbeat",
    "started_at",
    "elapsed_s",
    "overrun_level",
    "error",
    "created",
    "updated",
)
CLOUD_RECEIPT_FIELDS = (
    "execution",
    "provider",
    "gpu_tier",
    "gpu_info",
    "device",
    "size",
    "samples",
    "runtime_stopped",
    "checks",
    "components",
    "session",
    "submitted",
    "study",
    "compute",
    "native",
    "spot",
    "high_mem",
    "solver_compute_class",
    "live_sha256",
    "bundle_sha256",
    "output_name",
    "batch_job_id",
    "gcs_output_uri",
    "watchdog",
)
CLOUD_PROPOSE_KEYS = frozenset(
    {
        "op",
        "action",
        "project",
        "task",
        "provider",
        "gpu_tier",
        "device",
        "size",
        "samples",
        "assembly",
        "framing",
        "high_mem",
        "spot",
        "auth",
        "study",
        "native",
        "compute",
        "expected_minutes",
        "expected_s",
        "hard_timeout_s",
        "heartbeat_timeout_s",
    }
)


def _safe_cloud_job(job, cloud_jobs_mod):
    """Project safe browser fields for a cloud GPU job without host paths."""
    projected = {key: job.get(key) for key in CLOUD_JOB_FIELDS}
    projected["approval_code"] = (
        job.get("approval_code")
        if job.get("status") == "pending_approval"
        else None
    )
    projected["error"] = cloud_jobs_mod._sanitize_text(projected.get("error"))
    projected["rejected_reason"] = cloud_jobs_mod._sanitize_text(
        projected.get("rejected_reason")
    )
    receipt = job.get("receipt")
    projected["receipt"] = (
        {k: receipt[k] for k in CLOUD_RECEIPT_FIELDS if k in receipt}
        if isinstance(receipt, dict)
        else None
    )
    return projected


def _safe_cloud_alert(alert, cloud_jobs_mod):
    """Project safe browser fields for a cloud GPU alert without host paths."""
    return {
        "id": alert.get("id"),
        "job_id": alert.get("job_id"),
        "severity": alert.get("severity"),
        "kind": alert.get("kind"),
        "message": cloud_jobs_mod._sanitize_text(alert.get("message")),
        "created": alert.get("created"),
        "acknowledged": bool(alert.get("acknowledged")),
    }


def register(sub):
    p = sub.add_parser("app", help="start the local CAD Workshop application")
    p.add_argument(
        "--demo", action="store_true", help="use disposable sample projects and stock"
    )
    p.add_argument(
        "--port", type=int, default=0, help="loopback port, default automatic"
    )
    p.add_argument(
        "--open", action="store_true", help="open the session in your browser"
    )
    p.add_argument("--project", help="start in Design for a local project name")
    p.add_argument(
        "--model", help="use an installed Ollama model on the local computer for chat"
    )
    p.add_argument(
        "--serve",
        action="store_true",
        help="run in self-hosted server mode with passphrase or trusted-proxy auth",
    )
    p.add_argument(
        "--bind",
        default="127.0.0.1",
        help="address to bind in --serve mode (default 127.0.0.1)",
    )
    p.add_argument(
        "--public-origin",
        help="public origin URL (e.g. https://cad.example.com) when behind a reverse proxy",
    )
    p.add_argument(
        "--trusted-proxy",
        action="append",
        default=[],
        help="trusted reverse-proxy IP or CIDR (repeatable)",
    )
    p.add_argument(
        "--auth-header",
        default="Tailscale-User-Login",
        help="trusted-proxy identity header name (default Tailscale-User-Login)",
    )
    p.add_argument(
        "--restart",
        action="store_true",
        help="stop any running server for this workspace before starting",
    )
    p.add_argument(
        "-d",
        "--background",
        action="store_true",
        help="start detached in the background and print the session link",
    )
    p.add_argument("--prefer-port", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--json", action="store_true", help=argparse.SUPPRESS)


class Session:
    def __init__(self, home, config, *, demo=False, model=None, project=None):
        if project is not None:
            core.valid_name(project)
        self.start_project = project
        self.home = home
        self.projects = home / "projects"
        self.config = config
        self.demo = demo
        self.model = model
        self.benchmarks = None
        self.edit_preview = None
        self.edit_consent = None
        self.agent_consents = set()
        self.agent_challenges = {}
        self.concept_images = {}
        self.turns = _make_turn_manager()
        self.cloud_runs = {}
        self.demo_settings = None
        self.demo_settings_version = 1
        self.demo_intake_files = {}
        self.lock = threading.Lock()
        self.secret = secrets.token_urlsafe(32)
        self.serve = False
        self.event_hub = auth.EventHub() if auth is not None else None
        self.project_locks = auth.ProjectLocks() if auth is not None else None

    def _project_lock(self, name):
        if self.project_locks is None or not isinstance(name, str) or not name:
            return nullcontext()
        return self.project_locks.acquire(name)

    def _publish_event(self, event_type, payload):
        if self.event_hub is not None:
            self.event_hub.publish(event_type, payload)

    def csrf_token(self, subject):
        msg = f"csrf:{subject or ''}".encode("utf-8")
        return hmac.new(self.secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()

    def populate(self):
        from .. import variants
        from . import projects

        self.projects.mkdir()
        for kind, name in [
            ("part", "hub-flange"),
            ("custom", "sensor-case"),
            ("plan", "studio-plan"),
            ("building", "garden-shed"),
            ("cabinet", "oak-bookcase"),
            ("part", "mounting-plate"),
        ]:
            folder = core.new_project(
                kind,
                name,
                self.projects,
                part=("plate" if name == "mounting-plate" else "flange")
                if kind == "part"
                else None,
            )
            projects.build(folder, self.config)
            if name == "mounting-plate":
                source = folder / "design.toml"
                source.write_bytes(
                    variants.change(source.read_bytes(), "dimensions.pitch_x_mm", "54")
                )
                projects.build(folder, self.config)

    def guard_workspace(self):
        if not self.demo:
            require(
                core.data_root() == self.home,
                "Workspace changed. Restart the application.",
            )

    def dispatch_station_profile(self, q):
        """Return the uncached station capability profile without holding session.lock."""
        from .. import capabilities

        self.guard_workspace()
        require(q.keys() == {"op"}, "Station profile accepts no options.")
        try:
            return capabilities.adapt.profile(demo=self.demo)
        except Exception:  # noqa: BLE001 - keep local paths out of responses
            raise ValueError(
                "Could not check this computer. Inspect local machine settings."
            ) from None

    def dispatch_turn_control(self, q):
        """Poll active turn events or interrupt a turn without holding session.lock."""
        self.guard_workspace()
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
            return self.turns.poll_events(turn_id, cursor=cursor)
        require(
            q.keys() == {"op", "action", "turn_id"},
            f"Unexpected {op} interrupt options.",
        )
        turn_id = q.get("turn_id")
        require(isinstance(turn_id, str) and bool(turn_id), "Missing turn_id.")
        return self.turns.interrupt_turn(turn_id)

    def dispatch_agent_models(self, q):
        """Probe subscription engine models without holding session.lock."""
        from ..intelligence import agent

        self.guard_workspace()
        require(
            q.keys() == {"op", "action", "provider"},
            "Unexpected agent models options.",
        )
        provider = q.get("provider")
        require(
            isinstance(provider, str)
            and provider in agent.SUBSCRIPTION_PROVIDERS,
            "Choose a subscription engine (opencode or codex).",
        )
        require(
            not self.demo,
            "Subscription engines require a personal session without --demo.",
        )
        eng_mod = _get_engines()
        require(eng_mod is not None, "Subscription engines are unavailable.")
        res = eng_mod.probe_engine_models(provider, demo=self.demo)
        self.guard_workspace()
        return res

    def _start_agent_turn(self, entry, info):
        """Launch an asynchronous background agent turn."""
        from ..intelligence import agent

        scope_key = f"agent:{entry['project_key'] or 'home'}"

        def _run_agent_turn(emit, cancel_event):
            emit(
                {
                    "type": "status",
                    "text": f"Connecting to {entry['provider_name']}…",
                }
            )

            def _on_delta(chunk):
                if isinstance(chunk, str) and chunk:
                    emit({"type": "delta", "text": chunk})

            try:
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
                    emit({"type": "cancelled"})
                    return
                parsed = agent.parse_reply(raw, info)
                emit(
                    {
                        "type": "done",
                        "result": {
                            "provider": entry["provider"],
                            "provider_name": entry["provider_name"],
                            "model": entry["model"],
                            "remote": entry["remote"],
                            **parsed,
                        },
                    }
                )
            except ValueError as exc:
                if cancel_event.is_set():
                    emit({"type": "cancelled"})
                else:
                    emit(
                        {
                            "type": "error",
                            "error": agent._clean_text(str(exc), limit=400)
                            or "Agent request failed.",
                        }
                    )
            except Exception:  # noqa: BLE001
                if cancel_event.is_set():
                    emit({"type": "cancelled"})
                else:
                    emit(
                        {
                            "type": "error",
                            "error": "The selected AI engine failed. Check status and try again.",
                        }
                    )

        turn_id = self.turns.start_turn(scope_key, _run_agent_turn)
        return {
            "turn_id": turn_id,
            "status": "running",
            "provider": entry["provider"],
            "provider_name": entry["provider_name"],
            "model": entry["model"],
            "remote": entry["remote"],
        }

    def _consume_agent_challenge(self, q, projects_mod):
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
        entry = self.agent_challenges.pop(challenge, None)
        require(
            entry is not None,
            "The request confirmation expired. Submit again.",
        )
        self.guard_workspace()
        from ..intelligence import agent

        if self.demo and (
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
            folder = projects_mod.folder_at(self.projects, entry["project_key"])
            rec = records.read(folder)
            require(
                rec.digest == entry["digest"],
                "The project changed before sending. Review again.",
            )
            info = projects_mod.describe(folder)
        else:
            require(
                not (q.keys() & AGENT_IDENTITY),
                "The project changed before sending. Review again.",
            )
            info = None
        if q.get("remember") is True:
            self.agent_consents.add((entry["provider"], entry["project_key"]))
        return entry, info

    def dispatch(self, q):
        from .. import rollout

        # Engine rollouts follow this session's workspace (a throwaway home in --demo).
        with rollout.active_home(self.home):
            return self._dispatch(q)

    def _dispatch(self, q):
        from .. import capabilities, fleet, wood
        from ..parts import catalog, design
        from ..review import records
        from . import assistant, services
        from . import projects as p

        op = q["op"]
        self.guard_workspace()
        if op == "zen-draft":
            from ..zen import service

            args = {k: v for k, v in q.items() if k not in ("op", "action")}
            action = q.get("action")
            try:
                with self._project_lock(args.get("name") if action == "accept" else None):
                    result = service.run(
                        self.home, action, args, config=self.config,
                        browser=True, guard=self.guard_workspace,
                    )
                if action == "accept":
                    self._publish_event("project_updated", {"project": result["saved"], "op": "new"})
                return result
            except (TypeError, KeyError, OSError, OverflowError, RecursionError) as exc:
                raise ValueError("Check the local draft, name and input fields.") from exc
        if op == "assembly-edit":
            from . import assembly_edits

            name = q.get("name")
            safe_name = (
                name
                if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9._-]+", name)
                else None
            )
            with self._project_lock(safe_name):
                result = assembly_edits.handle(self, q)
            if safe_name and q.get("action") in ("approve", "reject", "restore"):
                self._publish_event(
                    "project_updated",
                    {
                        "project": safe_name,
                        "op": "assembly-edit",
                        "action": q.get("action"),
                    },
                )
            return result
        if op in (
            "assembly-build",
            "assembly-validate",
            "assembly-mesh",
            "assembly-file",
        ):
            if op == "assembly-build":
                name = q.get("name")
                safe_name = (
                    name
                    if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9._-]+", name)
                    else None
                )
                with self._project_lock(safe_name):
                    result = p.assembly_action(self.projects, q)
                self._publish_event(
                    "build_finished",
                    {
                        "project": safe_name or name,
                        "op": "assembly-build",
                        "revision": result.get("revision", "")
                        if isinstance(result, dict)
                        else "",
                        "status": result.get("status", "")
                        if isinstance(result, dict)
                        else "",
                    },
                )
                return result
            return p.assembly_action(self.projects, q)
        if op == "api-keys":
            from ..intelligence import keys

            require(not self.demo, "Open a personal session to manage API keys.")
            action = q.get("action")
            require(action in ("list", "set", "test", "remove"), "Choose a key action.")
            fields = {"op", "action"}
            if action != "list":
                fields.add("provider")
            if action == "set":
                fields.add("key")
            require(q.keys() == fields, "Unexpected API key options.")
            return keys.manage(action, provider=q.get("provider"), key=q.get("key"))
        if op == "vision-comparison":
            from ..benchmark import qualification, results

            require(
                q.keys() == {"op", "text"} and isinstance(q["text"], str),
                "Select a vision report JSON file. No other options are accepted.",
            )
            # Keep the original numeric tokens through browser import and let
            # the offline verifier recompute the summary. No session entry.
            try:
                report = results.decode(q["text"].encode(), results.REPORT_LIMIT)
                return qualification.replay(report)["summary"]
            except (ValueError, TypeError, KeyError, RecursionError, OSError):
                raise ValueError(
                    "Vision report could not be verified. Select the original report.json."
                ) from None
        if op == "stack-benchmarks":
            from .. import stack

            return stack.dispatch(self.home, q, demo=self.demo)
        if op == "benchmark":
            from ..benchmark.desk import Desk

            if self.benchmarks is None:
                self.benchmarks = Desk()
            return self.benchmarks.handle(q)
        if op == "dashboard":
            return {
                "projects": (
                    p.projects(self.projects)
                    if (
                        self.projects.exists()
                        or self.projects.is_symlink()
                        or self.projects.is_junction()
                    )
                    else []
                ),
                "start_project": self.start_project,
                "demo": self.demo,
                "model": self.model,
                "kinds": core.TEMPLATES,
                "parts": list(design.PARTS),
                "hardware": list(catalog.hardware()),
                "tasks": capabilities.TASKS,
                "families": wood.FAMILIES,
                "units": self.config["units"],
                "skills": assistant.skills(),
                "version": core.read_toml(core.ROOT / "pyproject.toml")["project"][
                    "version"
                ],
            }
        if op == "station-profile":
            return self.dispatch_station_profile(q)
        if op == "settings":
            return self._handle_settings(q)
        if op == "agent":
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
                return self.dispatch_turn_control(q)
            if action == "options":
                require(q.keys() == {"op", "action"}, "Unexpected agent options.")
                return agent.options(demo=self.demo, default_ollama=self.model) | {
                    "consented_providers": sorted(
                        {prov for prov, _ in self.agent_consents}
                    )
                }
            if action == "models":
                return self.dispatch_agent_models(q)
            if action == "cancel":
                require(
                    q.keys() <= ({"op", "action", "challenge"} | AGENT_IDENTITY),
                    "Unexpected cancel options.",
                )
                challenge = q.get("challenge")
                if isinstance(challenge, str):
                    self.agent_challenges.pop(challenge, None)
                return {"cancelled": True}
            if action == "confirm":
                entry, info = self._consume_agent_challenge(q, p)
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
                entry, info = self._consume_agent_challenge(q, p)
                return self._start_agent_turn(entry, info)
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
                folder = p.folder_at(self.projects, q["name"])
                p.guard(folder, q)
                rec = records.read(folder)
                require(
                    q.get("digest") == rec.digest,
                    "Refresh this project first.",
                )
                info = p.describe(folder)
                project_key = folder.name
                digest = rec.digest
            else:
                require(
                    not (q.keys() & AGENT_IDENTITY),
                    "Unexpected project identity.",
                )
                info = None
                project_key = None
                digest = None
            try:
                cap_profile = capabilities.adapt.profile(demo=self.demo)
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
            if self.demo and (
                provider in agent.CLOUD_PROVIDERS
                or provider in agent.SUBSCRIPTION_PROVIDERS
            ):
                raise ValueError(
                    "API keys and subscription engines require a personal session without --demo."
                )
            model = q.get("model")
            if model is None or model == "":
                opts = agent.options(demo=self.demo, default_ollama=self.model)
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
                            self.model
                            if provider == "ollama" and self.model
                            else agent.CHAT_MODELS[provider][0]
                        )
                    )
            else:
                require(isinstance(model, str), "Choose a valid model ID.")
            prepared = agent.prepare(
                provider,
                model,
                message,
                history=q.get("history"),
                project_info=info,
                active_skills=skills,
                capability_profile=cap_profile,
                demo=self.demo,
            )
            if (provider, project_key) in self.agent_consents and not review:
                if provider in agent.SUBSCRIPTION_PROVIDERS:
                    return self._start_agent_turn(
                        {
                            "provider": provider,
                            "model": prepared["model"],
                            "remote": prepared["remote"],
                            "provider_name": prepared["provider_name"],
                            "payload": prepared["payload"],
                            "project_key": project_key,
                            "digest": digest,
                        },
                        info,
                    )
                if prepared["remote"]:
                    raw = agent.run_remote(
                        provider, prepared["model"], prepared["payload"]
                    )
                else:
                    raw = agent.run_ollama(prepared["model"], prepared["payload"])
                self.guard_workspace()
                parsed = agent.parse_reply(raw, info)
                return {
                    "provider": provider,
                    "provider_name": prepared["provider_name"],
                    "model": prepared["model"],
                    "remote": prepared["remote"],
                    **parsed,
                }
            while len(self.agent_challenges) >= 8:
                self.agent_challenges.pop(next(iter(self.agent_challenges)))
            challenge = secrets.token_urlsafe()
            self.agent_challenges[challenge] = {
                "provider": provider,
                "model": prepared["model"],
                "remote": prepared["remote"],
                "provider_name": prepared["provider_name"],
                "payload": prepared["payload"],
                "project_key": project_key,
                "digest": digest,
            }
            return {
                "challenge": challenge,
                "provider": provider,
                "provider_name": prepared["provider_name"],
                "model": prepared["model"],
                "remote": prepared["remote"],
                "context_summary": prepared["context_summary"],
                "prompt_preview": prepared["prompt_preview"],
            }
        if op == "new":
            if (
                not self.projects.exists()
                and not self.projects.is_symlink()
                and not self.projects.is_junction()
            ):
                self.projects.mkdir(mode=0o700, parents=True)
            records.regular(self.projects, True)
            new_name = q.get("name")
            safe_name = (
                new_name
                if isinstance(new_name, str)
                and re.fullmatch(r"[A-Za-z0-9._-]+", new_name)
                else None
            )
            with self._project_lock(safe_name):
                folder = core.new_project(
                    q["kind"],
                    q["name"],
                    self.projects,
                    **{k: q.get(k) for k in ("part", "fastener", "units", "family")},
                )
                info = p.describe(folder)
            self._publish_event(
                "project_updated",
                {
                    "project": info["name"],
                    "op": "new",
                    "revision": info.get("revision", ""),
                },
            )
            return info
        if op == "materials":
            return services.materials(services.inventory(self.home, self.demo))
        if op == "hardware-info":
            require(len(q) == 1, "Hardware inspection accepts no options.")
            from ..lab import hardware

            return hardware.status()
        if op == "capabilities":
            task = q.get("task", "render")
            require(
                isinstance(task, str) and task in capabilities.TASKS,
                "Select a supported task.",
            )
            estimates = {k: v for k, v in q.items() if k not in ("op", "task")}
            require(
                estimates.keys() <= {"ram_mib", "vram_mib", "disk_mib"}
                and all(
                    type(n) is int and 1 <= n <= 2_147_483_647
                    for n in estimates.values()
                ),
                "Supply only positive whole MiB estimates for RAM, VRAM and disk.",
            )
            try:
                return capabilities.overview(task=task, **estimates)
            except (ValueError, OSError):
                raise ValueError(
                    "Could not check this computer. Inspect local machine settings."
                ) from None
        if op == "jobs":
            require(len(q) == 1, "Queue inspection accepts no options.")
            if self.demo:
                return {"items": [], "counts": {}}
            from .. import jobs

            try:
                queue = jobs.listing()
            except (ValueError, OSError):
                raise ValueError(
                    "Cannot read the local queue. Check cad jobs list."
                ) from None
            self.guard_workspace()
            # Keep receipts and any future worker details out of browser responses.
            return {
                "counts": queue["counts"],
                "items": [
                    {
                        **{key: job.get(key) for key in JOB_FIELDS},
                        "recorded_renderer": (job.get("receipt") or {}).get("renderer"),
                    }
                    for job in queue["items"][:50]
                ],
            }
        if op == "cloud-jobs":
            return self._handle_cloud_jobs(q, p)
        if op == "designer":
            return self._handle_designer(q, p)
        if op == "fleet":
            return fleet.check(machine.load())
        if op == "stations":
            return services.compare_reports(q["reports"])
        folder = p.folder_at(self.projects, q["name"])
        if op == "project":
            return p.describe(folder)
        p.guard(folder, q)
        if op == "build":
            with self._project_lock(folder.name):
                p.build(folder, self.config)
                info = p.describe(folder)
            self._publish_event(
                "build_finished",
                {
                    "project": folder.name,
                    "op": "build",
                    "revision": info.get("revision", ""),
                    "sha": info.get("sha", ""),
                    "status": info.get("status", ""),
                },
            )
            return info
        if op == "preview":
            return p.edit(folder, q, self.config)
        if op in ("save", "restore"):
            with self._project_lock(folder.name):
                info = p.edit(folder, q, self.config)
            self._publish_event(
                "project_updated",
                {
                    "project": folder.name,
                    "op": op,
                    "revision": info.get("revision", ""),
                    "sha": info.get("sha", ""),
                    "status": info.get("status", ""),
                },
            )
            return info
        if op == "compare":
            return p.compare(folder, q)
        if op in ("packet", "packet-html") and not p.history(folder):
            raise ValueError("Build this project first to inspect its shop packet.")
        rec = records.read(folder)
        require(q.get("digest") == rec.digest, "Refresh this project first.")
        if op == "packet":
            from .. import packet

            require(
                q.keys() <= ({"op"} | AGENT_IDENTITY),
                "Unexpected packet options.",
            )
            return packet.packet_payload(folder)
        if op == "packet-html":
            from .. import packet

            require(
                q.keys() <= ({"op", "file"} | AGENT_IDENTITY),
                "Unexpected packet view options.",
            )
            filename = q.get("file")
            require(
                isinstance(filename, str) and bool(filename),
                "Choose a packet view.",
            )
            return {"file": filename, "html": packet.packet_html(folder, filename)}
        if op == "ai-review":
            require(
                q.keys() <= {"op", "name", "revision", "sha", "digest", "intent_sha"},
                "Independent review accepts no provider or execution options.",
            )
            data = services.independent_review(folder.name, demo=self.demo)
            self.guard_workspace()
            p.guard(folder, q)
            return data
        if op in ("intent-list", "intent-create", "intent-propose"):
            from .. import intent

            intent.checked(rec)
            if op == "intent-list":
                return intent.measure(rec)
            if op == "intent-propose":
                variables = q.get("variables")
                require(
                    isinstance(variables, list)
                    and all(isinstance(v, str) for v in variables),
                    "Select the dimensions that may change.",
                )
                spec = intent.current(folder)
                require(spec is not None, "Record requirements first.")
                return intent.propose(folder, rec, spec, variables)
            targets = q.get("targets")
            require(
                isinstance(targets, dict) and 1 <= len(targets) <= 512,
                "Select requirements.",
            )
            with self._project_lock(folder.name):
                p.guard(folder, q)
                intent.create(rec, targets, [])
                info = p.describe(folder)
            self._publish_event(
                "project_updated",
                {
                    "project": folder.name,
                    "op": "intent-create",
                    "revision": info.get("revision", ""),
                    "sha": info.get("sha", ""),
                },
            )
            return info
        if op == "mesh":
            return {"mesh": p.mesh(rec, q.get("framing") is True)}
        if op == "file":
            return p.export(folder, q)
        if op == "sheet":
            import base64

            require(q["file"].endswith(".pdf"), "Choose a PDF sheet.")
            png, count = p.page(p.export(folder, q), q["page"])
            return {"image": base64.b64encode(png).decode("ascii"), "count": count}
        if op == "validate":
            dest, report = core.workflow(rec.kind).validate(folder)[:2]
            require(
                dest == rec.directory and report == rec.report,
                "Build changed during validation.",
            )
            from .. import intent

            intent.enforce(rec, intent.current(folder))
            p.guard(folder, q)
            return {"revision": dest.name, "checks": report.get("checks", {})}
        if op == "cut":
            return services.cut(folder)
        if op == "estimate":
            return services.estimate(
                folder, services.inventory(self.home, self.demo), q["currency"]
            )
        if op == "options":
            options = {"keys": services.compatible(folder, q["area"])}
            if q["area"] == "simulation":
                from ..review import native_assembly

                summary = native_assembly.latest(rec)
                if summary:
                    options["assembly"] = summary
            return options
        if op == "process":
            action = q.get("action")
            if action in ("init", "run"):
                with self._project_lock(folder.name):
                    result = services.process(folder, q)
                self._publish_event(
                    "project_updated",
                    {
                        "project": folder.name,
                        "op": "process",
                        "action": action,
                    },
                )
                return result
            return services.process(folder, q)
        if op == "chat":
            if answer := assistant.machine_plan(q):
                return {"text": answer, "local": True}
            info = p.describe(folder)
            change = assistant.proposal(info, q["message"])
            if change:
                return {
                    "changes": change,
                    "text": "I’ll preview this change. Review the result before saving.",
                }
            return {"text": assistant.chat(info, q, self.model)}
        raise ValueError("Unknown action.")

    def _ensure_demo_settings(self, settings_mod):
        if self.demo_settings is None:
            self.demo_settings = {
                entry["key"]: copy.deepcopy(entry["default"])
                for entry in settings_mod.schema_info()
            }
            self.demo_settings_version = 1
        return self.demo_settings

    def _handle_settings(self, q):
        settings_mod = _get_settings()
        require(settings_mod is not None, "Workspace settings are unavailable.")
        action = q.get("action")
        require(
            isinstance(action, str) and action in ("get", "set", "reset"),
            "Choose a settings action.",
        )
        if action == "get":
            require(
                q.keys() <= {"op", "action", "category"},
                "Unexpected settings options.",
            )
            category = q.get("category")
            if category is not None:
                require(
                    isinstance(category, str) and bool(category.strip()),
                    "Choose a valid settings category.",
                )
            if not self.demo:
                return settings_mod.describe(self.home, category=category)
            schema = settings_mod.schema_info(category=category)
            if category is not None:
                require(bool(schema), f"Unknown settings category: {category}.")
            current = self._ensure_demo_settings(settings_mod)
            allowed_keys = {entry["key"] for entry in schema}
            filtered = {
                k: copy.deepcopy(v)
                for k, v in current.items()
                if k in allowed_keys
            }
            return {
                "settings": filtered,
                "schema": schema,
                "version": self.demo_settings_version,
            }

        if action == "set":
            require(
                q.keys() <= {"op", "action", "patch", "dry_run"},
                "Unexpected settings update options.",
            )
            patch = q.get("patch")
            require(isinstance(patch, dict), "Supply a settings patch object.")
            dry_run = q.get("dry_run", False)
            require(isinstance(dry_run, bool), "dry_run must be a boolean.")
            if not self.demo:
                res = settings_mod.update(patch, root=self.home, dry_run=dry_run)
                if not dry_run and res.get("changed"):
                    self._publish_event(
                        "settings_changed",
                        {"changed": res["changed"], "settings": res["settings"]},
                    )
                return res

            current = self._ensure_demo_settings(settings_mod)
            with TemporaryDirectory() as tmp_dir:
                validated = settings_mod.update(
                    patch, root=Path(tmp_dir), dry_run=True
                )
            validated_settings = validated.get("settings", {})
            next_settings = copy.deepcopy(current)
            changed = {}
            for k in patch:
                if k in validated_settings:
                    before = copy.deepcopy(current.get(k))
                    after = copy.deepcopy(validated_settings[k])
                    if before != after:
                        changed[k] = {"before": before, "after": after}
                    next_settings[k] = after
            if not dry_run:
                self.demo_settings = next_settings
                if changed:
                    self.demo_settings_version += 1
                    self._publish_event(
                        "settings_changed",
                        {
                            "changed": changed,
                            "settings": copy.deepcopy(self.demo_settings),
                        },
                    )
            return {
                "changed": changed,
                "settings": copy.deepcopy(next_settings),
                "dry_run": dry_run,
            }

        require(
            q.keys() <= {"op", "action", "keys", "category"},
            "Unexpected settings reset options.",
        )
        keys = q.get("keys")
        category = q.get("category")
        if keys is not None:
            require(
                isinstance(keys, list) and all(isinstance(k, str) for k in keys),
                "keys must be a list of setting names.",
            )
        if category is not None:
            require(
                isinstance(category, str) and bool(category.strip()),
                "Choose a valid settings category.",
            )
        if not self.demo:
            res = settings_mod.reset(keys=keys, category=category, root=self.home)
            if res.get("changed"):
                self._publish_event(
                    "settings_changed",
                    {"changed": res["changed"], "settings": res["settings"]},
                )
            return res

        current = self._ensure_demo_settings(settings_mod)
        all_schema = settings_mod.schema_info()
        by_key = {entry["key"]: entry for entry in all_schema}
        if category is not None:
            cat_keys = {
                entry["key"] for entry in all_schema if entry["category"] == category
            }
            require(bool(cat_keys), f"Unknown settings category: {category}.")
        else:
            cat_keys = set(by_key.keys())
        if keys is not None:
            for k in keys:
                require(k in by_key, f"Unknown setting key: {k}.")
            target_keys = set(keys) & cat_keys if category is not None else set(keys)
        else:
            target_keys = cat_keys
        changed = {}
        for k in target_keys:
            before = copy.deepcopy(current.get(k))
            after = copy.deepcopy(by_key[k]["default"])
            if before != after:
                changed[k] = {"before": before, "after": after}
            current[k] = after
        if changed:
            self.demo_settings_version += 1
            self._publish_event(
                "settings_changed",
                {"changed": changed, "settings": copy.deepcopy(current)},
            )
        return {"changed": changed, "settings": copy.deepcopy(current)}

    def _handle_cloud_jobs(self, q, projects_mod):
        """Dispatch approval-gated cloud GPU operations for the local Studio UI."""
        action = q.get("action")
        require(
            isinstance(action, str) and action in CLOUD_JOB_ACTIONS,
            "Choose a cloud GPU job action.",
        )
        if action == "status":
            require(
                q.keys() == {"op", "action"},
                "Cloud GPU status accepts no extra options.",
            )
        elif action == "list":
            require(
                q.keys() <= {"op", "action", "project"},
                "Unexpected cloud job list options.",
            )
        elif action == "usage":
            require(
                q.keys() <= {"op", "action", "auth"},
                "Unexpected cloud usage options.",
            )
        elif action == "preview":
            require(
                q.keys() == {"op", "action", "job_id"},
                "Unexpected cloud preview options.",
            )
        elif action == "propose":
            require(
                q.keys() <= CLOUD_PROPOSE_KEYS,
                "Unexpected cloud job proposal options.",
            )
        elif action == "approve":
            require(
                q.keys() == {"op", "action", "job_id", "approval_code"},
                "Unexpected cloud job approval options.",
            )
        elif action in ("reject", "kill"):
            require(
                q.keys() <= {"op", "action", "job_id", "reason"} and "job_id" in q,
                f"Unexpected cloud job {action} options.",
            )
        elif action == "run":
            require(
                q.keys() <= {"op", "action", "job_id", "force_stage_only"}
                and "job_id" in q,
                "Unexpected cloud job run options.",
            )
        elif action == "sweep":
            require(
                q.keys() == {"op", "action"},
                "Cloud job sweep accepts no extra options.",
            )
        elif action == "alerts":
            require(
                q.keys() <= {"op", "action", "unacknowledged_only", "job_id"},
                "Unexpected cloud alert options.",
            )
        elif action == "ack-alert":
            require(
                q.keys() <= {"op", "action", "alert_id", "ack_all"},
                "Unexpected cloud alert acknowledgement options.",
            )

        if self.demo:
            if action in ("status", "list", "alerts"):
                return {
                    "demo": True,
                    "items": [],
                    "counts": {},
                    "alerts": [],
                    "unacknowledged_alerts": 0,
                }
            if action == "usage":
                return {"demo": True, "available": False}
            raise ValueError("Open a personal session to manage cloud GPU jobs.")

        from .. import cloud_gpu, cloud_jobs, simulation
        from ..review import records

        try:
            if action == "status":
                data = cloud_gpu.status()
                self.guard_workspace()
                return {
                    "demo": False,
                    "studies": list(simulation.STUDIES),
                    **data,
                }

            if action == "list":
                project = q.get("project")
                if project is not None:
                    require(isinstance(project, str), "Select a project.")
                    core.valid_name(project)
                data = cloud_jobs.listing(
                    project=project,
                    include_alerts=True,
                    include_approval_code=True,
                )
                self.guard_workspace()
                return {
                    "demo": False,
                    "counts": data.get("counts", {}),
                    "items": [
                        _safe_cloud_job(item, cloud_jobs)
                        for item in data.get("items", [])[:50]
                    ],
                    "alerts": [
                        _safe_cloud_alert(alert, cloud_jobs)
                        for alert in data.get("alerts", [])[:100]
                    ],
                    "unacknowledged_alerts": int(
                        data.get("unacknowledged_alerts", 0)
                    ),
                }

            if action == "usage":
                auth = q.get("auth", "oauth2")
                require(
                    isinstance(auth, str) and auth in cloud_gpu.AUTH_MODES,
                    "Choose auth mode oauth2 or adc.",
                )
                self.guard_workspace()
                try:
                    data = cloud_gpu.colab_usage(auth=auth)
                except (ValueError, OSError, subprocess.SubprocessError) as exc:
                    return {
                        "available": False,
                        "balance_cu": None,
                        "usage_rate_per_hr": None,
                        "active_assignments": None,
                        "error": cloud_jobs._sanitize_text(str(exc))
                        or "Unable to check Colab CU balance.",
                    }
                self.guard_workspace()
                return {
                    "available": bool(data.get("available", True)),
                    "balance_cu": data.get("balance_cu"),
                    "usage_rate_per_hr": data.get("usage_rate_per_hr"),
                    "active_assignments": data.get("active_assignments"),
                }

            if action == "preview":
                job_id = q.get("job_id")
                require(isinstance(job_id, str), "Invalid cloud job ID.")
                self.guard_workspace()
                job = cloud_jobs.show(job_id)
                require(
                    job.get("status") == "succeeded"
                    and job.get("task") == "studio_render",
                    "Preview is only available for succeeded studio render jobs.",
                )
                receipt = job.get("receipt") or {}
                output_name = (
                    receipt.get("output_name") if isinstance(receipt, dict) else None
                )
                require(
                    isinstance(output_name, str)
                    and bool(
                        re.fullmatch(r"studio-cloud-\d{8}-\d{6}-\d{6}Z", output_name)
                    ),
                    "Cloud render output directory is not available.",
                )
                project_name = job.get("project")
                require(isinstance(project_name, str), "Invalid project name.")
                core.valid_name(project_name)
                projects_root = records.regular(self.projects, True)
                project_dir = records.regular(projects_root / project_name, True)
                out_root = records.regular(project_dir / "out", True)
                out_dir = records.regular(out_root / output_name, True)

                max_png_bytes = 8 * 1024 * 1024

                def _png_data_url(filename):
                    file_path = records.regular(out_dir / filename)
                    require(
                        file_path.stat().st_size <= max_png_bytes,
                        f"{filename} exceeds 8 MiB preview limit.",
                    )
                    raw = file_path.read_bytes()
                    require(
                        len(raw) <= max_png_bytes,
                        f"{filename} exceeds 8 MiB preview limit.",
                    )
                    return "data:image/png;base64," + base64.b64encode(raw).decode(
                        "ascii"
                    )

                hero_data_url = _png_data_url("hero.png")
                detail_data_url = _png_data_url("detail.png")
                checks_path = records.regular(out_dir / "checks.json")
                require(
                    checks_path.stat().st_size <= 2_000_000,
                    "checks.json exceeds preview limit.",
                )
                checks_doc = json.loads(checks_path.read_bytes())
                require(isinstance(checks_doc, dict), "Invalid checks.json format.")
                cloud_meta = (
                    checks_doc.get("cloud")
                    if isinstance(checks_doc.get("cloud"), dict)
                    else {}
                )
                self.guard_workspace()
                return {
                    "job_id": job.get("job_id"),
                    "project": project_name,
                    "output_name": output_name,
                    "hero_data_url": hero_data_url,
                    "detail_data_url": detail_data_url,
                    "gpu_info": (
                        cloud_meta.get("gpu_info")
                        if cloud_meta.get("gpu_info") is not None
                        else receipt.get("gpu_info")
                    ),
                    "device": (
                        checks_doc.get("device")
                        or cloud_meta.get("device")
                        or receipt.get("device")
                        or job.get("device")
                    ),
                    "size": (
                        cloud_meta.get("size")
                        or receipt.get("size")
                        or job.get("size")
                    ),
                    "samples": (
                        cloud_meta.get("samples")
                        if cloud_meta.get("samples") is not None
                        else (
                            receipt.get("samples")
                            if receipt.get("samples") is not None
                            else job.get("samples")
                        )
                    ),
                    "checks": (
                        checks_doc.get("checks")
                        if isinstance(checks_doc.get("checks"), dict)
                        else (
                            receipt.get("checks")
                            if isinstance(receipt.get("checks"), dict)
                            else {}
                        )
                    ),
                    "metrics": (
                        checks_doc.get("metrics")
                        if isinstance(checks_doc.get("metrics"), dict)
                        else {}
                    ),
                }

            if action == "propose":
                project = q.get("project")
                require(isinstance(project, str), "Select a project.")
                projects_mod.folder_at(self.projects, project)
                kwargs = {}
                for key in (
                    "task",
                    "provider",
                    "gpu_tier",
                    "device",
                    "auth",
                    "study",
                    "compute",
                ):
                    if key in q and q[key] is not None:
                        require(
                            isinstance(q[key], str),
                            f"Invalid {key.replace('_', ' ')} option.",
                        )
                        kwargs[key] = q[key]
                for key in ("assembly", "framing", "high_mem", "spot", "native"):
                    if key in q:
                        require(
                            type(q[key]) is bool,
                            f"{key.replace('_', ' ')} must be a boolean.",
                        )
                        kwargs[key] = q[key]
                if "size" in q and q["size"] is not None:
                    require(
                        isinstance(q["size"], (str, list)),
                        "Size must be formatted as WxH, e.g. 1280x800.",
                    )
                    kwargs["size"] = q["size"]
                for key in ("samples", "expected_s", "hard_timeout_s", "heartbeat_timeout_s"):
                    if key in q and q[key] is not None:
                        require(
                            type(q[key]) is int,
                            f"{key.replace('_', ' ')} must be a whole number.",
                        )
                        kwargs[key] = q[key]
                if "expected_minutes" in q and q["expected_minutes"] is not None:
                    require(
                        isinstance(q["expected_minutes"], (int, float))
                        and type(q["expected_minutes"]) is not bool,
                        "Expected minutes must be a number.",
                    )
                    kwargs["expected_minutes"] = q["expected_minutes"]
                job = cloud_jobs.propose(
                    project,
                    **kwargs,
                    requested_by="human",
                )
                self.guard_workspace()
                return {"job": _safe_cloud_job(job, cloud_jobs)}

            if action == "approve":
                job_id = q.get("job_id")
                approval_code = q.get("approval_code")
                require(isinstance(job_id, str), "Invalid cloud job ID.")
                require(isinstance(approval_code, str), "Approval code is required.")
                job = cloud_jobs.approve(
                    job_id,
                    approval_code=approval_code,
                    approved_by="human-studio",
                )
                self.guard_workspace()
                return {"job": _safe_cloud_job(job, cloud_jobs)}

            if action == "reject":
                job_id = q.get("job_id")
                require(isinstance(job_id, str), "Invalid cloud job ID.")
                reason = q.get("reason")
                if reason is not None:
                    require(
                        isinstance(reason, str) and len(reason) <= 300,
                        "Enter a rejection reason up to 300 characters.",
                    )
                job = cloud_jobs.reject(job_id, reason=reason or "")
                self.guard_workspace()
                return {"job": _safe_cloud_job(job, cloud_jobs)}

            if action == "run":
                job_id = q.get("job_id")
                require(isinstance(job_id, str), "Invalid cloud job ID.")
                if "force_stage_only" in q:
                    require(
                        type(q["force_stage_only"]) is bool,
                        "force_stage_only must be a boolean.",
                    )
                force_stage_only = bool(q.get("force_stage_only", False))
                job = cloud_jobs.show(job_id)
                require(
                    job.get("status") == "approved",
                    f"Cloud job {job_id} has status '{job.get('status')}'; only approved jobs may run.",
                )
                for active_id in [
                    k for k, thread in self.cloud_runs.items() if not thread.is_alive()
                ]:
                    self.cloud_runs.pop(active_id, None)
                require(
                    job_id not in self.cloud_runs,
                    f"Cloud job {job_id} is already running.",
                )
                self.guard_workspace()

                def _runner():
                    try:
                        cloud_jobs.run_approved(
                            job_id,
                            force_stage_only=force_stage_only,
                        )
                    except Exception:  # noqa: BLE001 - cloud_jobs records sanitized failure state in SQLite
                        pass

                thread = threading.Thread(
                    target=_runner,
                    name=f"cad-cloud-{job_id}",
                    daemon=True,
                )
                self.cloud_runs[job_id] = thread
                thread.start()
                return {"started": True, "job": _safe_cloud_job(job, cloud_jobs)}

            if action == "kill":
                job_id = q.get("job_id")
                require(isinstance(job_id, str), "Invalid cloud job ID.")
                reason = q.get("reason")
                if reason is not None:
                    require(
                        isinstance(reason, str) and len(reason) <= 300,
                        "Enter a cancellation reason up to 300 characters.",
                    )
                job = cloud_jobs.kill_job(
                    job_id,
                    reason=reason or "Cancelled by operator",
                )
                self.guard_workspace()
                return {"job": _safe_cloud_job(job, cloud_jobs)}

            if action == "sweep":
                res = cloud_jobs.sweep_lingering()
                self.guard_workspace()
                return {
                    "swept": res.get("swept", []),
                    "stopped_sessions": res.get("stopped_sessions", []),
                    "errors": [
                        {
                            "job_id": err.get("job_id"),
                            "error": cloud_jobs._sanitize_text(err.get("error")),
                        }
                        for err in res.get("errors", [])
                    ],
                }

            if action == "alerts":
                unacked_only = q.get("unacknowledged_only", False)
                require(
                    type(unacked_only) is bool,
                    "unacknowledged_only must be a boolean.",
                )
                job_id = q.get("job_id")
                if job_id is not None:
                    require(isinstance(job_id, str), "Invalid cloud job ID.")
                res = cloud_jobs.alerts(
                    unacknowledged_only=unacked_only,
                    job_id=job_id,
                )
                self.guard_workspace()
                return {
                    "demo": False,
                    "items": [
                        _safe_cloud_alert(alert, cloud_jobs)
                        for alert in res.get("items", [])[:100]
                    ],
                    "unacknowledged": int(res.get("unacknowledged", 0)),
                    "count": int(res.get("count", 0)),
                }

            # action == "ack-alert"
            ack_all = q.get("ack_all", False)
            require(type(ack_all) is bool, "ack_all must be a boolean.")
            alert_id = q.get("alert_id")
            if alert_id is not None:
                require(
                    type(alert_id) is int and alert_id > 0,
                    "Invalid alert ID.",
                )
            res = cloud_jobs.ack_alert(alert_id=alert_id, ack_all=ack_all)
            self.guard_workspace()
            return {
                "acknowledged": int(res.get("acknowledged", 0)),
                "unacknowledged": int(res.get("unacknowledged", 0)),
            }
        except ValueError as exc:
            raise ValueError(
                cloud_jobs._sanitize_text(str(exc)) or "Cloud GPU request failed."
            ) from None
        except OSError:
            raise ValueError(
                "Cannot access cloud GPU jobs. Check cad jobs cloud-gpu list."
            ) from None

    def _prepare_designer_prompt(self, q, projects_mod):
        from ..intelligence import agent, designer

        require(
            q.keys()
            <= (
                {
                    "op",
                    "action",
                    "message",
                    "name",
                    "spec",
                    "mode",
                    "provider",
                    "model",
                    "engine",
                    "engine_model",
                    "previous_concept_id",
                    "previous_image_data_url",
                    "reference_png",
                }
                | AGENT_IDENTITY
            ),
            "Unexpected designer prompt options.",
        )
        message = q.get("message")
        require(
            isinstance(message, str) and 1 <= len(message.strip()) <= 2000,
            "Enter a prompt of 1 to 2,000 characters.",
        )
        raw_mode = q.get("mode")
        mode = "grounded3d" if raw_mode == "3d" else (raw_mode or "auto")
        require(
            isinstance(mode, str) and mode in ("auto", "grounded3d", "photoreal"),
            "Choose mode auto, grounded3d, or photoreal.",
        )
        req_provider = q.get("provider")
        if req_provider is not None:
            require(
                isinstance(req_provider, str)
                and req_provider in ("grounded3d", "gemini", "openai"),
                "Choose provider grounded3d, gemini, or openai.",
            )
        raw_req_model = q.get("model")
        if raw_req_model is not None:
            require(isinstance(raw_req_model, str), "Model must be a string.")
        req_model = (
            raw_req_model.strip()
            if isinstance(raw_req_model, str) and raw_req_model.strip()
            else None
        )
        req_engine = q.get("engine")
        if req_engine is not None:
            require(
                isinstance(req_engine, str) and bool(req_engine.strip()),
                "Choose a valid designer engine.",
            )
        engine_id = req_engine.strip().lower() if req_engine else "offline"
        require(
            engine_id == "offline"
            or engine_id == "ollama"
            or engine_id in agent.SUBSCRIPTION_PROVIDERS
            or engine_id in agent.CLOUD_PROVIDERS,
            "Choose a supported AI engine.",
        )
        req_engine_model = q.get("engine_model")
        if req_engine_model is not None:
            require(isinstance(req_engine_model, str), "Engine model must be a string.")
        engine_model = (
            req_engine_model.strip()
            if isinstance(req_engine_model, str) and req_engine_model.strip()
            else None
        )
        if self.demo and (
            engine_id in agent.SUBSCRIPTION_PROVIDERS
            or engine_id in agent.CLOUD_PROVIDERS
        ):
            raise ValueError(
                "Subscription and cloud AI engines require a personal session without --demo."
            )

        prev_cid = q.get("previous_concept_id")
        if prev_cid is not None:
            require(
                isinstance(prev_cid, str) and 1 <= len(prev_cid.strip()) <= 64,
                "Previous concept ID is invalid.",
            )
            prev_cid = prev_cid.strip()
        prev_img = q.get("previous_image_data_url")
        ref_png = q.get("reference_png")
        for img_val in (prev_img, ref_png):
            if img_val is not None:
                require(
                    isinstance(img_val, str) and len(img_val) <= 16_000_000,
                    "Reference image payload is invalid or too large.",
                )

        use_photoreal = mode == "photoreal" or (
            mode == "auto" and req_provider in ("gemini", "openai")
        )
        if use_photoreal:
            require(
                not self.demo,
                "Photoreal AI providers require a personal session without --demo.",
            )

        folder = None
        current_spec = None
        existing_concepts = []
        if q.get("name"):
            folder = projects_mod.folder_at(self.projects, q["name"])
            current_spec = designer.spec_from_project(folder)
            _, existing_concepts = designer.load_concepts(folder)
        if prev_img is None and prev_cid:
            cached = self.concept_images.get(prev_cid)
            if isinstance(cached, str) and cached:
                prev_img = cached
            else:
                for item in reversed(existing_concepts):
                    if (
                        isinstance(item, dict)
                        and item.get("id") == prev_cid
                        and isinstance(item.get("image_data_url"), str)
                        and item["image_data_url"]
                    ):
                        prev_img = item["image_data_url"]
                        break
        if isinstance(q.get("spec"), dict):
            current_spec = designer.normalize_spec(q["spec"])
        elif current_spec is None:
            current_spec = designer.default_spec()

        return {
            "message": message,
            "mode": mode,
            "req_provider": req_provider,
            "req_model": req_model,
            "engine_id": engine_id,
            "engine_model": engine_model,
            "prev_img": prev_img,
            "ref_png": ref_png,
            "use_photoreal": use_photoreal,
            "folder": folder,
            "current_spec": current_spec,
            "existing_concepts": existing_concepts,
        }

    def _execute_designer_prompt(
        self, ctx, projects_mod, *, emit=None, cancel_event=None
    ):
        from datetime import datetime, timezone
        from ..intelligence import designer

        message = ctx["message"]
        engine_id = ctx["engine_id"]
        engine_model = ctx["engine_model"]
        current_spec = ctx["current_spec"]
        folder = ctx["folder"]
        existing_concepts = ctx["existing_concepts"]
        use_photoreal = ctx["use_photoreal"]
        req_provider = ctx["req_provider"]
        req_model = ctx["req_model"]
        prev_img = ctx["prev_img"]
        ref_png = ctx["ref_png"]

        def _on_delta(chunk):
            if emit is not None and isinstance(chunk, str) and chunk:
                emit({"type": "delta", "text": chunk})

        is_photoreal_edit = bool(use_photoreal and prev_img)
        if emit is not None:
            emit(
                {
                    "type": "status",
                    "text": (
                        "Preparing photorealistic edit…"
                        if is_photoreal_edit
                        else "Interpreting design request…"
                    ),
                }
            )

        if is_photoreal_edit:
            interpreted = {
                "spec": copy.deepcopy(current_spec),
                "reply": "",
                "warnings": [],
            }
        elif engine_id == "offline":
            interpreted = designer.interpret_prompt(message, current_spec)
        else:
            interpreted = designer.interpret_with_engine(
                message,
                current_spec,
                engine=engine_id,
                model=engine_model,
                on_delta=_on_delta if emit is not None else None,
                cancel_event=cancel_event,
                demo=self.demo,
            )

        if (cancel_event is not None and cancel_event.is_set()) or interpreted.get(
            "cancelled"
        ):
            return None

        new_spec = interpreted["spec"]
        if use_photoreal and new_spec == current_spec and (
            folder is not None or is_photoreal_edit
        ):
            preview_res = {
                "meshes": [],
                "metrics": None,
                "toml_preview": "",
                "warnings": [],
            }
        else:
            if emit is not None:
                emit({"type": "status", "text": "Building 3D preview…"})
            cache_dir = projects_mod._safe_cache_dir(folder) if folder else None
            preview_res = designer.preview_spec(new_spec, cache_dir=cache_dir)

        concept_mode = "grounded3d"
        concept_provider = "grounded3d"
        image_data_url = ref_png or ""
        reply_text = interpreted["reply"]
        concept_label = new_spec["title"]
        if folder is not None and new_spec == current_spec:
            concept_label = folder.name.replace("-", " ").replace("_", " ").title()

        if use_photoreal:
            require(
                not self.demo,
                "Photoreal AI providers require a personal session without --demo.",
            )
            chosen_provider = req_provider if req_provider in ("gemini", "openai") else None
            if chosen_provider is None:
                providers = designer.provider_status(demo=self.demo)
                chosen_provider = next(
                    (
                        row["id"]
                        for row in providers
                        if row.get("remote") and row.get("ready")
                    ),
                    None,
                )
            require(
                chosen_provider in ("gemini", "openai"),
                "Save a Gemini or OpenAI API key in Settings → API keys first.",
            )
            if emit is not None:
                emit(
                    {
                        "type": "status",
                        "text": (
                            "Editing photorealistic view…"
                            if is_photoreal_edit
                            else "Generating photoreal concept…"
                        ),
                    }
                )
            photo = designer.generate_photoreal(
                chosen_provider,
                message,
                new_spec,
                model=req_model,
                previous_image_data_url=prev_img,
                reference_png=ref_png,
                demo=self.demo,
            )
            self.guard_workspace()
            if cancel_event is not None and cancel_event.is_set():
                return None
            concept_mode = "photoreal"
            concept_provider = photo["provider"]
            image_data_url = photo["image_data_url"]
            caption = (photo.get("caption") or "").strip()
            if caption:
                reply_text = caption
            elif is_photoreal_edit:
                reply_text = f"Updated the photorealistic view: {message.strip()}"
            else:
                reply_text = f"Rendered a photorealistic view of {concept_label}."

        concept_id = secrets.token_hex(6)
        concept = {
            "id": concept_id,
            "label": concept_label,
            "prompt": message.strip()[:500],
            "image_data_url": image_data_url,
            "mode": concept_mode,
            "provider": concept_provider,
            "ts": datetime.now(timezone.utc).isoformat(),
        }
        if concept_mode == "photoreal" and image_data_url:
            while len(self.concept_images) >= 24:
                self.concept_images.pop(next(iter(self.concept_images)))
            self.concept_images[concept_id] = image_data_url
        if folder is not None:
            with self._project_lock(folder.name):
                designer.save_concepts(folder, new_spec, [*existing_concepts, concept])

        warnings = list(
            dict.fromkeys(
                w
                for w in (
                    *(interpreted.get("warnings") or []),
                    *(preview_res.get("warnings") or []),
                )
                if isinstance(w, str) and w
            )
        )
        return {
            "reply": reply_text,
            "spec": new_spec,
            "preview_meshes": preview_res["meshes"],
            "preview_metrics": preview_res["metrics"],
            "concept": concept,
            "toml_preview": preview_res["toml_preview"],
            "warnings": warnings,
            "engine": interpreted.get("engine", engine_id),
            "model": interpreted.get("model", engine_model),
        }

    def _handle_designer(self, q, projects_mod):
        """Dispatch Zen Visual Designer actions for conversational 3D/photoreal CAD concepts and visual intake."""
        from ..intelligence import agent, designer, intake
        from ..review import records

        action = q.get("action")
        require(
            isinstance(action, str)
            and action
            in (
                "status",
                "prompt",
                "start_prompt",
                "events",
                "interrupt",
                "intake",
                "build_from_photoreal",
                "apply_dimensions",
                "promote",
                "fff",
                "instructions",
            ),
            "Choose a designer action.",
        )

        if action in ("events", "interrupt"):
            return self.dispatch_turn_control(q)

        if action == "status":
            require(
                q.keys() <= ({"op", "action", "name"} | AGENT_IDENTITY),
                "Unexpected designer status options.",
            )
            proj_info = None
            spec = designer.default_spec()
            concepts = []
            if q.get("name"):
                folder = projects_mod.folder_at(self.projects, q["name"])
                proj_info = projects_mod.describe(folder)
                spec = designer.spec_from_project(folder)
                _, concepts = designer.load_concepts(folder)
            providers = designer.provider_status(demo=self.demo)
            remote_ready = any(row.get("remote") and row.get("ready") for row in providers)
            engines_list = agent.options(demo=self.demo, default_ollama=self.model).get(
                "engines", []
            )
            return {
                "providers": providers,
                "engines": engines_list,
                "domains": list(designer.SUPPORTED_DOMAINS),
                "default_mode": "auto" if remote_ready else "grounded3d",
                "demo": bool(self.demo),
                "project": proj_info,
                "spec": spec,
                "concepts": concepts,
                "finishes": dict(designer.FINISH_PRESETS),
                "props": dict(designer.PROP_PRESETS),
            }

        if action == "intake":
            require(
                q.keys()
                <= (
                    {
                        "op",
                        "action",
                        "project",
                        "filename",
                        "mime_type",
                        "data_url",
                        "additional_references",
                        "prompt",
                        "start_mode",
                        "domain_override",
                        "calibration",
                        "vision_provider",
                        "vision_model",
                        "image_provider",
                        "image_model",
                        "page",
                    }
                    | AGENT_IDENTITY
                ),
                "Unexpected designer intake options.",
            )
            proj_name = q.get("project") or q.get("name")
            project_folder = None
            cache_dir = None
            if proj_name:
                project_folder = projects_mod.folder_at(self.projects, proj_name)
                cache_dir = projects_mod._safe_cache_dir(project_folder)
            res = intake.process_intake(
                filename=q.get("filename"),
                mime_type=q.get("mime_type"),
                data_url=q.get("data_url"),
                additional_references=q.get("additional_references"),
                prompt=q.get("prompt"),
                start_mode=q.get("start_mode", "3d"),
                domain_override=q.get("domain_override", "auto"),
                calibration=q.get("calibration"),
                vision_provider=q.get("vision_provider"),
                vision_model=q.get("vision_model"),
                image_provider=q.get("image_provider"),
                image_model=q.get("image_model"),
                page=q.get("page", 1),
                project_folder=project_folder,
                home=self.home,
                demo=self.demo,
                demo_store=self.demo_intake_files,
                cache_dir=cache_dir,
            )
            self.guard_workspace()
            return res

        if action == "build_from_photoreal":
            require(
                q.keys()
                <= (
                    {
                        "op",
                        "action",
                        "image_data_url",
                        "spec",
                        "prompt",
                        "domain_override",
                        "vision_provider",
                        "vision_model",
                        "calibration",
                    }
                    | AGENT_IDENTITY
                ),
                "Unexpected designer build_from_photoreal options.",
            )
            cache_dir = None
            if q.get("name"):
                folder = projects_mod.folder_at(self.projects, q["name"])
                cache_dir = projects_mod._safe_cache_dir(folder)
            res = intake.build_from_photoreal(
                image_data_url=q.get("image_data_url"),
                spec=q.get("spec"),
                prompt=q.get("prompt"),
                domain_override=q.get("domain_override", "auto"),
                vision_provider=q.get("vision_provider"),
                vision_model=q.get("vision_model"),
                calibration=q.get("calibration"),
                home=self.home,
                demo=self.demo,
                cache_dir=cache_dir,
            )
            self.guard_workspace()
            return res

        if action == "apply_dimensions":
            require(
                q.keys() <= ({"op", "action", "spec", "overrides", "units"} | AGENT_IDENTITY),
                "Unexpected designer apply_dimensions options.",
            )
            cache_dir = None
            if q.get("name"):
                folder = projects_mod.folder_at(self.projects, q["name"])
                cache_dir = projects_mod._safe_cache_dir(folder)
            return designer.apply_dimension_overrides(
                q.get("spec"),
                q.get("overrides"),
                units=q.get("units"),
                cache_dir=cache_dir,
            )

        if action == "prompt":
            ctx = self._prepare_designer_prompt(q, projects_mod)
            return self._execute_designer_prompt(ctx, projects_mod)

        if action == "start_prompt":
            ctx = self._prepare_designer_prompt(q, projects_mod)
            scope_key = (
                f"designer:{ctx['folder'].name}"
                if ctx["folder"] is not None
                else "designer:concept"
            )

            def _run_designer_turn(emit, cancel_event):
                try:
                    res = self._execute_designer_prompt(
                        ctx, projects_mod, emit=emit, cancel_event=cancel_event
                    )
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
                                or "Designer prompt failed.",
                            }
                        )
                except Exception:  # noqa: BLE001
                    if cancel_event.is_set():
                        emit({"type": "cancelled"})
                    else:
                        emit(
                            {
                                "type": "error",
                                "error": "Designer prompt failed. Check inputs and engine settings.",
                            }
                        )

            turn_id = self.turns.start_turn(scope_key, _run_designer_turn)
            return {
                "turn_id": turn_id,
                "status": "running",
                "engine": ctx["engine_id"],
                "model": ctx["engine_model"],
            }

        if action == "promote":
            require(
                q.keys() <= ({"op", "action", "spec", "name", "concepts", "intake_id", "intake_ids"} | AGENT_IDENTITY),
                "Unexpected designer promote options.",
            )
            require(isinstance(q.get("spec"), dict), "Supply a designer spec to promote.")
            spec = designer.normalize_spec(q["spec"])
            domain = designer.spec_domain(spec)
            intake_id = q.get("intake_id") or spec.get("intake_id")
            intake_ids = q.get("intake_ids", [intake_id] if intake_id else [])
            require(
                isinstance(intake_ids, list) and len(intake_ids) <= intake.MAX_REFERENCES
                and (not intake_id or intake_ids[:1] == [intake_id])
                and all(isinstance(i, str) and re.fullmatch(r"[a-zA-Z0-9_-]{4,64}", i)
                        for i in intake_ids)
                and len(set(intake_ids)) == len(intake_ids),
                "Check the main intake ID and list of reference IDs.",
            )
            concepts = q.get("concepts")
            if concepts is not None:
                require(isinstance(concepts, list), "Concepts must be a list.")

            if (
                not self.projects.exists()
                and not self.projects.is_symlink()
                and not self.projects.is_junction()
            ):
                self.projects.mkdir(mode=0o700, parents=True)
            records.regular(self.projects, True)

            req_name = q.get("name")
            if req_name is not None and req_name != "":
                require(isinstance(req_name, str), "Project name must be a string.")
                core.valid_name(req_name)
                name = req_name
            else:
                name = designer.suggest_project_name(spec, self.projects)

            with self._project_lock(name):
                target = self.projects / name
                if target.exists() or target.is_symlink() or target.is_junction():
                    folder = projects_mod.folder_at(self.projects, name)
                    records.regular(folder / "design.toml")
                    require(
                        records.kind_of(folder) == domain,
                        f"Existing project kind must match {domain}.",
                    )
                    # Concept compilation only knows generated furniture frames.
                    # Never replace the stock, hardware and pivots of a custom build.
                    if domain == "wood":
                        require(
                            core.read_toml(folder / "design.toml").get("frame") != "explicit",
                            "This project has an explicit frame. Save the concept under a "
                            "new project name to preserve its custom stock and hardware.",
                        )
                else:
                    if domain == "wood":
                        folder = core.new_project(
                            "wood", name, self.projects, family=spec["family"]
                        )
                    elif domain == "part":
                        folder = core.new_project(
                            "part",
                            name,
                            self.projects,
                            part=spec["part"],
                            fastener=spec["hardware"],
                        )
                    elif domain == "plan":
                        folder = core.new_project(
                            "plan", name, self.projects, units=spec["units"]
                        )
                    else:
                        folder = core.new_project(domain, name, self.projects)
                toml_text = designer.compile_for_domain(name, spec)
                (folder / "design.toml").write_text(toml_text, encoding="utf-8")
                for reference_id in intake_ids:
                    intake.attach_intake_to_project(
                        reference_id,
                        folder,
                        home=self.home,
                        demo=self.demo,
                        demo_store=self.demo_intake_files,
                    )
                designer.save_concepts(folder, spec, concepts)
                projects_mod.build(folder, self.config)
                info = projects_mod.describe(folder)
                rec = records.read(folder)
                mesh = projects_mod.mesh(rec)
                fff = designer.evaluate_fff(folder, rec, rec.data)

            self._publish_event(
                "project_updated",
                {
                    "project": info["name"],
                    "op": "designer-promote",
                    "revision": info.get("revision", ""),
                    "sha": info.get("sha", ""),
                    "status": info.get("status", ""),
                },
            )
            return {"project": info, "mesh": mesh, "fff": fff}

        # action in ("fff", "instructions")
        require(
            q.keys() <= ({"op", "action", "name"} | AGENT_IDENTITY),
            f"Unexpected designer {action} options.",
        )
        name = q.get("name")
        require(isinstance(name, str) and bool(name), "Select a project.")
        folder = projects_mod.folder_at(self.projects, name)
        rec = records.read(folder)
        if q.get("digest"):
            require(q["digest"] == rec.digest, "Refresh this project first.")
        if action == "fff":
            return designer.evaluate_fff(folder, rec, rec.data)
        return designer.build_guide(folder, rec, rec.data)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Local URLs, project names and session details stay out of logs.

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def send_data(
        self,
        code,
        data,
        mime="application/json",
        extra_headers=(),
        csp=None,
        referrer_policy="no-referrer",
    ):
        if not isinstance(data, bytes):
            data = json.dumps(data, allow_nan=False, ensure_ascii=True).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", referrer_policy)
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", csp or _CSP_BASE)
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def send_redirect(self, code, location, extra_headers=()):
        self.send_response(code)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()

    def _peer_ip(self):
        raw = str(self.client_address[0] if self.client_address else "")
        return raw.split("%", 1)[0]

    def _is_trusted_proxy(self):
        if not self.server.serve or not self.server._trusted_networks:
            return False
        try:
            addr = ipaddress.ip_address(self._peer_ip())
        except ValueError:
            return False
        return any(addr in net for net in self.server._trusted_networks)

    def _valid_host_token(self, value):
        if not isinstance(value, str):
            return None
        candidate = value.strip().lower()
        if not candidate or not candidate.isascii() or not _HOST_RE.fullmatch(candidate):
            return None
        return candidate

    def _local_hosts(self):
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
        bind = self.server.bind.lower()
        if bind not in ("0.0.0.0", "::", "127.0.0.1", "localhost", "::1"):
            host_part = f"[{bind}]" if ":" in bind and not bind.startswith("[") else bind
            hosts.add(f"{host_part}:{port}")
        if port == 80:
            hosts.update({"127.0.0.1", "localhost", "[::1]"})
            if bind not in ("0.0.0.0", "::", "127.0.0.1", "localhost", "::1"):
                hosts.add(bind)
        return hosts

    def _request_context(self):
        if not self.server.serve:
            ok = self.headers.get_all("Host") == [self.server.host]
            return ok, "http", self.server.host

        host_headers = self.headers.get_all("Host")
        if len(host_headers) != 1:
            return False, None, None
        host = self._valid_host_token(host_headers[0])
        if not host:
            return False, None, None

        local_hosts = self._local_hosts()
        if self.server.public_netloc:
            allowed_direct = local_hosts | {self.server.public_netloc}
            if host not in allowed_direct:
                return False, None, None
        elif self.server.bind.lower() not in ("0.0.0.0", "::"):
            if host not in local_hosts:
                return False, None, None

        trusted_proxy = self._is_trusted_proxy()
        effective_host = host
        effective_scheme = (
            self.server.public_scheme
            if (self.server.public_netloc and host == self.server.public_netloc)
            else "http"
        )

        if trusted_proxy:
            xf_hosts = self.headers.get_all("X-Forwarded-Host")
            if xf_hosts:
                if len(xf_hosts) != 1:
                    return False, None, None
                xf_host = self._valid_host_token(xf_hosts[0].split(",", 1)[0])
                if not xf_host:
                    return False, None, None
                if self.server.public_netloc and xf_host != self.server.public_netloc:
                    return False, None, None
                effective_host = xf_host
            xf_protos = self.headers.get_all("X-Forwarded-Proto")
            if xf_protos:
                if len(xf_protos) != 1:
                    return False, None, None
                xf_proto = xf_protos[0].split(",", 1)[0].strip().lower()
                if xf_proto not in ("http", "https"):
                    return False, None, None
                effective_scheme = xf_proto
            elif self.server.public_netloc and effective_host == self.server.public_netloc:
                effective_scheme = self.server.public_scheme

        return True, effective_scheme, effective_host

    def trusted(self):
        return self._request_context()[0]

    def _origin_trusted(self, effective_scheme, effective_host):
        origins = self.headers.get_all("Origin")
        if len(origins) != 1:
            return False
        origin = origins[0].strip().lower()
        expected = {f"{effective_scheme}://{effective_host}"}
        if self.server.public_origin and effective_host == self.server.public_netloc:
            expected.add(self.server.public_origin)
        return origin in expected

    def _authenticate(self):
        if not self.server.serve:
            return None, None
        auth_mod = _auth()
        if self.server.trusted_proxies:
            ident = auth_mod.trusted_identity(
                self.headers,
                self._peer_ip(),
                self.server.trusted_proxies,
                self.server.auth_header,
            )
            if ident:
                return ident, "proxy"
        cookie_header = self.headers.get("Cookie", "")
        if cookie_header:
            subject = self.server.cookie_store.verify(cookie_header)
            if subject:
                return subject, "cookie"
        return None, None

    def _cookie_with_secure(self, set_cookie, effective_scheme):
        if effective_scheme == "https" and "; secure" not in set_cookie.lower():
            return set_cookie + "; Secure"
        return set_cookie

    def _csrf_ok(self, subject):
        token = self.headers.get("X-CAD-Token")
        if token is None:
            return True
        if not token or not token.isascii():
            return False
        expected = self.server.session.csrf_token(subject)
        return secrets.compare_digest(token, expected)

    def _serve_static(self, path):
        if path not in STATIC:
            return self.send_data(404, {})
        name, mime = STATIC[path]
        app_root = Path(__file__).resolve().parent
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts:
            return self.send_data(404, {})
        target = (app_root / rel).resolve()
        if not target.is_relative_to(app_root) or not target.is_file():
            return self.send_data(404, {})
        self.send_data(200, target.read_bytes(), mime + "; charset=utf-8")

    def _handle_events(self):
        session = self.server.session
        hub = session.event_hub
        if hub is None:
            return self.send_data(503, {"error": "Event stream unavailable."})
        try:
            q = hub.subscribe()
        except (ValueError, RuntimeError):
            return self.send_data(503, {"error": "Too many event subscribers."})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        self.close_connection = True
        from ..zen import store as drafts

        last_draft = drafts.stamp(session.home)
        settings_mod = _get_settings()
        last_settings_mtime = None
        if not session.demo and settings_mod is not None:
            try:
                last_settings_mtime = settings_mod.settings_mtime_ns(session.home)
            except (ValueError, OSError):
                last_settings_mtime = None
        try:
            self.wfile.write(b'event: connected\ndata: {"ok": true}\n\n')
            self.wfile.flush()
            heartbeat_s = float(getattr(self.server, "sse_heartbeat_s", 15.0))
            last_beat = time.monotonic()
            while not self.server.stop_event.is_set():
                wait_s = min(0.25, max(0.05, heartbeat_s))
                try:
                    item = q.get(timeout=wait_s)
                    event_type, data = _normalize_sse_item(item)
                    payload = json.dumps(data, allow_nan=False, ensure_ascii=True)
                    frame = f"event: {event_type}\ndata: {payload}\n\n".encode("utf-8")
                    self.wfile.write(frame)
                    self.wfile.flush()
                    last_beat = time.monotonic()
                    if (
                        event_type == "settings_changed"
                        and not session.demo
                        and settings_mod is not None
                    ):
                        try:
                            last_settings_mtime = settings_mod.settings_mtime_ns(
                                session.home
                            )
                        except (ValueError, OSError):
                            pass
                except queue.Empty:
                    current_draft = drafts.stamp(session.home)
                    if current_draft != last_draft:
                        last_draft = current_draft
                        self.wfile.write(b'event: designer_changed\ndata: {}\n\n')
                        self.wfile.flush()
                        last_beat = time.monotonic()
                    if not session.demo and settings_mod is not None:
                        try:
                            cur_mtime = settings_mod.settings_mtime_ns(session.home)
                        except (ValueError, OSError):
                            cur_mtime = last_settings_mtime
                        if cur_mtime != last_settings_mtime:
                            last_settings_mtime = cur_mtime
                            try:
                                loaded = settings_mod.load(session.home)
                            except (ValueError, OSError):
                                loaded = None
                            if loaded is not None:
                                payload = json.dumps(
                                    {
                                        "changed": {},
                                        "settings": loaded,
                                        "source": "external",
                                    },
                                    allow_nan=False,
                                    ensure_ascii=True,
                                )
                                frame = (
                                    f"event: settings_changed\ndata: {payload}\n\n"
                                ).encode("utf-8")
                                self.wfile.write(frame)
                                self.wfile.flush()
                                last_beat = time.monotonic()
                                continue
                    now = time.monotonic()
                    if now - last_beat >= heartbeat_s:
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
                        last_beat = now
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            hub.unsubscribe(q)

    def _handle_login(self, effective_scheme):
        session = self.server.session
        auth_mod = _auth()
        ctype = self.headers.get_content_type()
        is_form = ctype == "application/x-www-form-urlencoded"
        is_json = ctype == "application/json"
        size = self.headers.get("Content-Length", "")
        if (
            (not is_form and not is_json)
            or "Transfer-Encoding" in self.headers
            or len(self.headers.get_all("Content-Length", [])) != 1
            or not size.isascii()
            or not size.isdecimal()
            or len(size) > 6
            or not 0 < int(size) <= 4096
        ):
            if is_form:
                return self.send_data(
                    400,
                    _login_html(
                        "Invalid sign-in request.",
                        passphrase_configured=auth_mod.has_passphrase(session.home),
                    ),
                    "text/html; charset=utf-8",
                    csp=_CSP_LOGIN,
                )
            return self.send_data(400, {"error": "Invalid sign-in request."})

        if not auth_mod.has_passphrase(session.home):
            if is_form:
                return self.send_data(
                    403,
                    _login_html(
                        "Passphrase sign-in is not configured.",
                        passphrase_configured=False,
                    ),
                    "text/html; charset=utf-8",
                    csp=_CSP_LOGIN,
                )
            return self.send_data(
                403, {"error": "Passphrase sign-in is not configured."}
            )

        raw = self.rfile.read(int(size))
        passphrase = None
        if is_json:
            try:
                body = json.loads(raw)
                if isinstance(body, dict) and isinstance(body.get("passphrase"), str):
                    passphrase = body["passphrase"]
            except ValueError:
                pass
        else:
            try:
                form = parse_qs(raw.decode("utf-8"), keep_blank_values=True)
                values = form.get("passphrase")
                if values:
                    passphrase = values[0]
            except UnicodeDecodeError:
                pass

        if not passphrase or not auth_mod.verify_passphrase(session.home, passphrase):
            if is_form:
                return self.send_data(
                    401,
                    _login_html(
                        "Invalid passphrase.",
                        passphrase_configured=True,
                    ),
                    "text/html; charset=utf-8",
                    csp=_CSP_LOGIN,
                )
            return self.send_data(401, {"error": "Invalid passphrase."})

        _sid, set_cookie = self.server.cookie_store.issue("owner")
        set_cookie = self._cookie_with_secure(set_cookie, effective_scheme)
        if is_form:
            return self.send_redirect(303, "/", extra_headers=[("Set-Cookie", set_cookie)])
        return self.send_data(
            200,
            {
                "authenticated": True,
                "subject": "owner",
                "auth_method": "cookie",
                "csrf_token": session.csrf_token("owner"),
            },
            extra_headers=[("Set-Cookie", set_cookie)],
        )

    def _handle_logout(self, effective_scheme):
        cookie_header = self.headers.get("Cookie", "")
        if cookie_header:
            self.server.cookie_store.revoke(cookie_header)
        clear_cookie = self._cookie_with_secure(
            self.server.cookie_store.clear_header(), effective_scheme
        )
        return self.send_data(
            200,
            {"authenticated": False},
            extra_headers=[("Set-Cookie", clear_cookie)],
        )

    def do_GET(self):
        if not self.server.serve:
            if not self.trusted():
                return self.send_data(404, {})
            path = urlsplit(self.path).path
            if path == "/auth/status":
                return self.send_data(
                    200,
                    {
                        "serve": False,
                        "authenticated": True,
                        "subject": "local",
                        "auth_method": "token",
                        "demo": self.server.session.demo,
                    },
                )
            if path == "/events":
                auth_header = self.headers.get("Authorization", "")
                origins = self.headers.get_all("Origin")
                if origins and origins != ["http://" + self.server.host]:
                    return self.send_data(403, {"error": "Untrusted Origin header."})
                if not auth_header.isascii() or not secrets.compare_digest(
                    auth_header, "Bearer " + self.server.session.secret
                ):
                    return self.send_data(401, {"error": "Authentication required."})
                return self._handle_events()
            if self.path in ("/?tab=settings", "/?tab=keys"):
                return self._serve_static("/")
            return self._serve_static(self.path)

        ok, _scheme, _host = self._request_context()
        if not ok:
            return self.send_data(403, {"error": "Invalid Host header."})

        parsed = urlsplit(self.path)
        path = parsed.path
        query_params = parse_qs(parsed.query)
        session = self.server.session
        auth_mod = _auth()

        if path == "/auth/status":
            subject, method = self._authenticate()
            payload = {
                "serve": True,
                "authenticated": subject is not None,
                "subject": subject,
                "auth_method": method,
                "passphrase_configured": auth_mod.has_passphrase(session.home),
                "demo": session.demo,
            }
            if subject is not None:
                payload["csrf_token"] = session.csrf_token(subject)
            return self.send_data(200, payload)

        if path == "/style.css":
            return self._serve_static("/style.css")

        if path == "/login":
            subject, _ = self._authenticate()
            if subject is not None:
                return self.send_redirect(303, "/")
            err_msg = "Invalid passphrase." if query_params.get("error") else ""
            return self.send_data(
                200,
                _login_html(
                    err_msg,
                    passphrase_configured=auth_mod.has_passphrase(session.home),
                ),
                "text/html; charset=utf-8",
                csp=_CSP_LOGIN,
                referrer_policy="same-origin",
            )

        subject, _ = self._authenticate()
        if subject is None:
            if path == "/":
                return self.send_redirect(302, "/login")
            if path == "/events" or path == "/api" or path.startswith("/api/") or path in STATIC:
                return self.send_data(401, {"error": "Authentication required."})
            return self.send_data(404, {})

        if path == "/events":
            return self._handle_events()

        return self._serve_static(path)

    def do_POST(self):
        session = self.server.session
        path = urlsplit(self.path).path
        if not self.server.serve:
            auth_header = self.headers.get("Authorization", "")
            if (
                not self.trusted()
                or path not in ("/api", "/api/intake")
                or self.headers.get_all("Origin") != ["http://" + self.server.host]
                or not auth_header.isascii()
                or not secrets.compare_digest(auth_header, "Bearer " + session.secret)
            ):
                return self.send_data(
                    403, {"error": "Open the session link printed by cad app."}
                )
        else:
            ok, effective_scheme, effective_host = self._request_context()
            if not ok:
                return self.send_data(403, {"error": "Invalid Host header."})
            if not self._origin_trusted(effective_scheme, effective_host):
                return self.send_data(403, {"error": "Untrusted Origin header."})
            if path == "/auth/login":
                return self._handle_login(effective_scheme)
            if path == "/auth/logout":
                subject, _ = self._authenticate()
                if subject is not None and not self._csrf_ok(subject):
                    return self.send_data(403, {"error": "Invalid CSRF token."})
                return self._handle_logout(effective_scheme)
            subject, _ = self._authenticate()
            if subject is None:
                return self.send_data(401, {"error": "Authentication required."})
            if path not in ("/api", "/api/intake"):
                return self.send_data(404, {"error": "Unknown endpoint."})
            if not self._csrf_ok(subject):
                return self.send_data(403, {"error": "Invalid CSRF token."})
        max_body = INTAKE_BODY_LIMIT if path == "/api/intake" else LIMIT
        size_label = "18 MB" if path == "/api/intake" else "2 MB"
        size = self.headers.get("Content-Length", "")
        if (
            self.headers.get_content_type() != "application/json"
            or "Transfer-Encoding" in self.headers
            or len(self.headers.get_all("Content-Length", [])) != 1
            or not size.isascii()
            or not size.isdecimal()
            or len(size) > 8
            or not 0 < int(size) <= max_body
        ):
            return self.send_data(400, {"error": f"Expected up to {size_label} of JSON."})
        try:
            query = json.loads(self.rfile.read(int(size)))
            require(isinstance(query, dict), "Expected a request object.")
            op_name = query.get("op")
            action_name = query.get("action")
            draft_upload = op_name == "zen-draft" and action_name == "intake"
            if path == "/api/intake" and not draft_upload and (
                op_name != "designer"
                or action_name not in ("intake", "build_from_photoreal", "prompt", "start_prompt")
            ):
                return self.send_data(
                    400,
                    {"error": "Only designer intake actions are allowed on /api/intake."},
                )
            if op_name == "station-profile":
                result = session.dispatch_station_profile(query)
            elif op_name == "agent" and action_name == "models":
                result = session.dispatch_agent_models(query)
            elif op_name in ("agent", "designer") and action_name in (
                "events",
                "interrupt",
            ):
                result = session.dispatch_turn_control(query)
            else:
                with session.lock:
                    result = session.dispatch(query)
            self.send_data(
                200,
                result,
                "application/octet-stream"
                if isinstance(result, bytes)
                else "application/json",
            )
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (ValueError, FileExistsError) as error:
            self.send_data(
                400,
                {
                    "error": str(error)
                    if not isinstance(error, FileExistsError)
                    else "Already exists. Choose another name or refresh."
                },
            )
        except Exception as error:  # noqa: BLE001 - keep local paths and traces out of HTTP responses
            self.send_data(
                400,
                {
                    "error": f"{type(error).__name__}. Check your inputs and project files."
                },
            )


class Server(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(
        self,
        session,
        port=0,
        *,
        serve=False,
        bind="127.0.0.1",
        public_origin=None,
        trusted_proxies=(),
        auth_header="Tailscale-User-Login",
    ):
        self.serve = bool(serve)
        self.bind = (bind or "127.0.0.1").strip()
        self.public_origin = None
        self.public_scheme = None
        self.public_netloc = None
        self.trusted_proxies = tuple(
            str(item).strip()
            for item in (trusted_proxies or ())
            if str(item).strip()
        )
        self._trusted_networks = ()
        self.auth_header = (auth_header or "Tailscale-User-Login").strip()
        self.cookie_store = None
        self.stop_event = threading.Event()
        self.sse_heartbeat_s = 15.0

        if not self.serve:
            require(
                self.bind == "127.0.0.1",
                "Pass --serve to bind beyond loopback 127.0.0.1.",
            )
            auth_mod = _auth()
            if session.event_hub is None:
                session.event_hub = auth_mod.EventHub()
            self.daemon_threads = True
            super().__init__(("127.0.0.1", port), Handler)
            self.session = session
            self.host = f"127.0.0.1:{self.server_port}"
            return

        auth_mod = _auth()
        if session.event_hub is None:
            session.event_hub = auth_mod.EventHub()
        if session.project_locks is None:
            session.project_locks = auth_mod.ProjectLocks()

        require(
            bool(self.bind) and not any(ch.isspace() for ch in self.bind),
            "Choose a valid bind address.",
        )
        require(
            bool(self.auth_header)
            and "\n" not in self.auth_header
            and "\r" not in self.auth_header,
            "Choose a valid trusted-proxy identity header name.",
        )
        nets = []
        for entry in self.trusted_proxies:
            try:
                nets.append(ipaddress.ip_network(entry, strict=False))
            except ValueError as exc:
                raise ValueError(
                    f"Invalid --trusted-proxy network {entry!r}."
                ) from exc
        self._trusted_networks = tuple(nets)

        if public_origin:
            scheme, netloc = auth_mod.parse_public_origin(public_origin)
            self.public_scheme = scheme
            self.public_netloc = netloc
            self.public_origin = f"{scheme}://{netloc}"

        require(
            auth_mod.has_passphrase(session.home) or bool(self.trusted_proxies),
            "Self-host mode (--serve) requires a configured passphrase or --trusted-proxy. Run: cad auth set-passphrase",
        )

        self.daemon_threads = True
        self.cookie_store = auth_mod.SessionCookieStore(
            ttl_seconds=86400,
            secure=(self.public_scheme == "https"),
        )
        super().__init__((self.bind, port), Handler)
        self.session = session
        session.serve = True
        host_part = (
            f"[{self.bind}]"
            if ":" in self.bind and not self.bind.startswith("[")
            else self.bind
        )
        self.host = f"{host_part}:{self.server_port}"

    def shutdown(self):
        self.stop_event.set()
        super().shutdown()

    def server_close(self):
        self.stop_event.set()
        sess = getattr(self, "session", None)
        turns = getattr(sess, "turns", None) if sess is not None else None
        if turns is not None:
            turns.close_all()
        super().server_close()


def _open_server(session, port, *, prefer_port=False, **kwargs):
    if prefer_port and port > 0:
        try:
            return Server(session, port, **kwargs)
        except OSError:
            return Server(session, 0, **kwargs)
    return Server(session, port, **kwargs)


def _write_ready_file(path_str, payload):
    if not path_str:
        return
    target = Path(path_str)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, target)


def run(args):
    require(0 <= args.port <= 65535, "Choose a port between 0 and 65535.")
    serve = bool(getattr(args, "serve", False))
    bind = getattr(args, "bind", "127.0.0.1") or "127.0.0.1"
    public_origin = getattr(args, "public_origin", None)
    trusted_proxies = getattr(args, "trusted_proxy", None) or []
    auth_header = (
        getattr(args, "auth_header", "Tailscale-User-Login") or "Tailscale-User-Login"
    )
    if not serve:
        require(
            bind == "127.0.0.1",
            "Pass --serve to bind beyond loopback 127.0.0.1.",
        )
    should_open = bool(getattr(args, "open", False)) and not bool(
        getattr(args, "no_open", False)
    )
    prefer_port = bool(getattr(args, "prefer_port", False))
    if getattr(args, "restart", False) and not args.demo:
        lifecycle.stop_server(core.data_root())

    if getattr(args, "background", False):
        if serve:
            auth_mod = _auth()
            require(
                auth_mod.has_passphrase(core.data_root()) or bool(trusted_proxies),
                "Self-host mode (--serve) requires a configured passphrase or --trusted-proxy. Run: cad auth set-passphrase",
            )
        home_opt = None if args.demo else core.data_root()
        res = lifecycle.spawn_background(
            {
                "port": int(args.port),
                "prefer_port": prefer_port,
                "demo": bool(args.demo),
                "serve": serve,
                "bind": bind,
                "project": getattr(args, "project", None),
                "model": getattr(args, "model", None),
                "public_origin": public_origin,
                "trusted_proxy": trusted_proxies,
                "auth_header": auth_header,
            },
            home=home_opt,
        )
        if getattr(args, "json", False):
            print(json.dumps(res, indent=2), flush=True)
        else:
            banner = (
                "CAD Workshop · Self-hosted server · Stop with: cad stop"
                if serve
                else "CAD Workshop · Private session link · Stop with: cad stop"
            )
            print(banner, res["url"], f"PID: {res['pid']}", sep="\n", flush=True)
        if should_open:
            import webbrowser

            webbrowser.open(res["url"])
        return 0

    with TemporaryDirectory() if args.demo else nullcontext(core.data_root()) as home:
        home_path = Path(home)
        if serve:
            auth_mod = _auth()
            require(
                auth_mod.has_passphrase(home_path) or bool(trusted_proxies),
                "Self-host mode (--serve) requires a configured passphrase or --trusted-proxy. Run: cad auth set-passphrase",
            )
        session = Session(
            home_path,
            machine.defaults() if args.demo else machine.load(),
            demo=args.demo,
            model=args.model,
            project=args.project,
        )
        if args.demo:
            print("Building temporary examples…", flush=True)
            session.populate()
        with _open_server(
            session,
            args.port,
            prefer_port=prefer_port,
            serve=serve,
            bind=bind,
            public_origin=public_origin,
            trusted_proxies=trusted_proxies,
            auth_header=auth_header,
        ) as server:
            url = (
                server.public_origin or f"http://{server.host}"
                if serve
                else f"http://{server.host}/#{session.secret}"
            )
            my_pid = os.getpid()
            my_birth = psutil.Process(my_pid).create_time()
            if not args.demo:
                lifecycle.write_state(
                    home_path,
                    {
                        "pid": my_pid,
                        "birth": my_birth,
                        "port": server.server_port,
                        "bind": bind,
                        "serve": serve,
                        "project": getattr(args, "project", None),
                        "model": getattr(args, "model", None),
                        "public_origin": public_origin,
                        "trusted_proxy": list(trusted_proxies),
                        "auth_header": auth_header,
                    },
                )
            ready_file = os.environ.pop(lifecycle.READY_ENV, None)
            _write_ready_file(
                ready_file,
                {
                    "url": url,
                    "pid": my_pid,
                    "port": server.server_port,
                    "bind": bind,
                    "serve": serve,
                },
            )

            prev_signals = {}
            if threading.current_thread() is threading.main_thread():
                def _on_term(_signum, _frame):
                    threading.Thread(target=server.shutdown, daemon=True).start()

                for sig_name in ("SIGTERM", "SIGBREAK"):
                    sig = getattr(signal, sig_name, None)
                    if sig is None:
                        continue
                    try:
                        prev_signals[sig] = signal.signal(sig, _on_term)
                    except (ValueError, OSError):
                        pass

            if serve:
                print(
                    "CAD Workshop · Self-hosted server · Ctrl+C to stop",
                    url,
                    sep="\n",
                    flush=True,
                )
            else:
                print(
                    "CAD Workshop · Private session link · Ctrl+C to stop",
                    url,
                    sep="\n",
                    flush=True,
                )
            if should_open:
                import webbrowser

                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                for sig, prev in prev_signals.items():
                    try:
                        signal.signal(sig, prev)
                    except (ValueError, OSError):
                        pass
                if not args.demo:
                    lifecycle.clear_state(home_path, my_pid, my_birth)
    return 0


def stop_command(args):
    """Stop the running CAD Workshop Web Studio server for this workspace."""
    res = lifecycle.stop_server(core.data_root())
    out = {k: v for k, v in res.items() if k != "previous"}
    if getattr(args, "json", False):
        print(json.dumps(out, indent=2), flush=True)
    elif res.get("stopped"):
        print(
            f"Stopped CAD Workshop server (PID {res['pid']}, port {res.get('port')}).",
            flush=True,
        )
    else:
        print("No running CAD Workshop server found for this workspace.", flush=True)
    return 0


def restart_command(args):
    """Stop any running personal server for this workspace and start a fresh one."""
    res = lifecycle.stop_server(core.data_root())
    prev = res.get("previous") if isinstance(res, dict) else None
    prev = prev if isinstance(prev, dict) else {}

    explicit_port = int(getattr(args, "port", 0) or 0)
    if explicit_port > 0:
        args.port = explicit_port
        args.prefer_port = False
    elif prev.get("port"):
        args.port = int(prev["port"])
        args.prefer_port = True
    else:
        args.port = 0
        args.prefer_port = False

    if not getattr(args, "serve", False) and prev.get("serve"):
        args.serve = True
    if not getattr(args, "bind", None):
        args.bind = prev.get("bind") or "127.0.0.1"
    if getattr(args, "project", None) is None:
        args.project = prev.get("project")
    if getattr(args, "model", None) is None:
        args.model = prev.get("model")
    if getattr(args, "public_origin", None) is None:
        args.public_origin = prev.get("public_origin")
    if not getattr(args, "trusted_proxy", None):
        args.trusted_proxy = list(prev.get("trusted_proxy") or ())
    if not getattr(args, "auth_header", None):
        args.auth_header = prev.get("auth_header") or "Tailscale-User-Login"

    args.demo = False
    args.restart = False
    args.open = not bool(getattr(args, "no_open", False))
    return run(args)
