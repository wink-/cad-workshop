"""Local CAD Workshop application. Only trusted static assets are served directly."""

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import queue
import re
import secrets
import signal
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
from . import (
    lifecycle,
    routes_agent,
    routes_cloud,
    routes_designer,
    routes_projects,
    routes_settings,
)
from .routes_agent import (
    AGENT_IDENTITY,
    _FallbackTurnManager,
    _get_engines,
    _make_turn_manager,
)
from .routes_cloud import (
    CLOUD_JOB_ACTIONS,
    CLOUD_JOB_FIELDS,
    CLOUD_PROPOSE_KEYS,
    CLOUD_RECEIPT_FIELDS,
    _safe_cloud_alert,
    _safe_cloud_job,
)
from .routes_settings import _get_settings

try:
    from . import auth
except ImportError:  # pragma: no cover - populated when workshop/app/auth.py is integrated
    auth = None

try:
    from ..intelligence import engines as _engines
except ImportError:  # pragma: no cover - populated when engines-core merges
    _engines = None

_HOST_RE = re.compile(r"^(\[[0-9a-f:]+\]|[a-z0-9.-]+)(:\d{1,5})?$")
_LOCK_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")
_CSP_BASE = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
    "script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:; media-src blob:"
)
_CSP_LOGIN = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
    "script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:"
)
_SERVE_AUTH_ERROR = (
    "Self-host mode (--serve) requires a configured passphrase or --trusted-proxy. "
    "Run: cad auth set-passphrase"
)


def _auth():
    global auth
    if auth is None:
        from . import auth as auth_mod

        auth = auth_mod
    return auth


def _require_serve_auth(home, trusted_proxies):
    auth_mod = _auth()
    require(
        auth_mod.has_passphrase(home) or bool(trusted_proxies),
        _SERVE_AUTH_ERROR,
    )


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
    "/zen.css": ("zen.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/viewer.js": ("viewer.js", "text/javascript"),
    "/js/agent.js": ("js/agent.js", "text/javascript"),
    "/js/api.js": ("js/api.js", "text/javascript"),
    "/js/cart-motion.js": ("js/cart-motion.js", "text/javascript"),
    "/js/cart-collisions.js": ("js/cart-collisions.js", "text/javascript"),
    "/cart-motion.css": ("cart-motion.css", "text/css"),
    "/js/engines.js": ("js/engines.js", "text/javascript"),
    "/js/settings.js": ("js/settings.js", "text/javascript"),
    "/js/shared.js": ("js/shared.js", "text/javascript"),
    "/js/table.js": ("js/table.js", "text/javascript"),
    "/js/turns.js": ("js/turns.js", "text/javascript"),
    "/js/ui.js": ("js/ui.js", "text/javascript"),
    "/js/views/benchmarks.js": ("js/views/benchmarks.js", "text/javascript"),
    "/js/views/cloud-gpu.js": ("js/views/cloud-gpu.js", "text/javascript"),
    "/js/views/design.js": ("js/views/design.js", "text/javascript"),
    "/js/views/engineering.js": ("js/views/engineering.js", "text/javascript"),
    "/js/views/fleet.js": ("js/views/fleet.js", "text/javascript"),
    "/js/views/home.js": ("js/views/home.js", "text/javascript"),
    "/js/views/packet.js": ("js/views/packet.js", "text/javascript"),
    "/js/build-along.js": ("js/build-along.js", "text/javascript"),
    "/js/shop-motion.js": ("js/shop-motion.js", "text/javascript"),
    "/js/shop-world.js": ("js/shop-world.js", "text/javascript"),
    "/js/inspection.js": ("js/inspection.js", "text/javascript"),
    "/inspection.css": ("inspection.css", "text/css"),
    "/build-along.css": ("build-along.css", "text/css"),
    "/js/views/settings-view.js": ("js/views/settings-view.js", "text/javascript"),
    "/motion.css": ("motion.css", "text/css"),
    "/js/views/motion.js": ("js/views/motion.js", "text/javascript"),
    "/js/views/zen.js": ("js/views/zen.js", "text/javascript"),
    "/js/views/zen-calibration.js": ("js/views/zen-calibration.js", "text/javascript"),
    "/js/views/zen-design.js": ("js/views/zen-design.js", "text/javascript"),
    "/js/views/zen-engine-dialog.js": ("js/views/zen-engine-dialog.js", "text/javascript"),
    "/js/views/zen-fff.js": ("js/views/zen-fff.js", "text/javascript"),
    "/js/views/zen-instructions.js": ("js/views/zen-instructions.js", "text/javascript"),
    "/js/views/zen-intake.js": ("js/views/zen-intake.js", "text/javascript"),
    "/js/views/zen-parts.js": ("js/views/zen-parts.js", "text/javascript"),
    "/js/views/zen-state.js": ("js/views/zen-state.js", "text/javascript"),
    "/js/studio-materials.js": ("js/studio-materials.js", "text/javascript"),
    "/js/studio-render.js": ("js/studio-render.js", "text/javascript"),
    "/vendor/three.core.min.js": ("vendor/three.core.min.js", "text/javascript"),
    "/vendor/three.module.min.js": ("vendor/three.module.min.js", "text/javascript"),
    "/vendor/OrbitControls.js": ("vendor/OrbitControls.js", "text/javascript"),
    "/vendor/RoomEnvironment.js": ("vendor/RoomEnvironment.js", "text/javascript"),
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

    @staticmethod
    def _safe_lock_name(q, key="name"):
        name = q.get(key)
        return (
            name
            if isinstance(name, str) and _LOCK_NAME_RE.fullmatch(name)
            else None
        )

    def _ensure_projects_dir(self):
        from ..review import records

        if (
            not self.projects.exists()
            and not self.projects.is_symlink()
            and not self.projects.is_junction()
        ):
            self.projects.mkdir(mode=0o700, parents=True)
        records.regular(self.projects, True)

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
        return routes_agent.dispatch_turn_control(self, q)

    def dispatch_agent_models(self, q):
        return routes_agent.dispatch_agent_models(self, q)

    def _handle_designer(self, q, projects_mod):
        return routes_designer._handle_designer(self, q, projects_mod)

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
            return routes_designer._handle_zen_draft(self, q)
        if op == "assembly-edit":
            from . import assembly_edits

            safe_name = self._safe_lock_name(q)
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
                safe_name = self._safe_lock_name(q)
                with self._project_lock(safe_name):
                    result = p.assembly_action(self.projects, q)
                self._publish_event(
                    "build_finished",
                    {
                        "project": safe_name or q.get("name"),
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
            return routes_settings._handle_settings(self, q)
        if op == "agent":
            return routes_agent._handle_agent(
                self, q, p, assistant, capabilities, records
            )
        if op == "new":
            self._ensure_projects_dir()
            with self._project_lock(self._safe_lock_name(q)):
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
                items = jobs.listing()
            except (ValueError, OSError):
                raise ValueError(
                    "Cannot read the local queue. Check cad jobs list."
                ) from None
            self.guard_workspace()
            # Keep receipts and any future worker details out of browser responses.
            return {
                "counts": items["counts"],
                "items": [
                    {
                        **{key: job.get(key) for key in JOB_FIELDS},
                        "recorded_renderer": (job.get("receipt") or {}).get("renderer"),
                    }
                    for job in items["items"][:50]
                ],
            }
        if op == "cloud-jobs":
            return routes_cloud._handle_cloud_jobs(self, q, p)
        if op == "project-manage":
            return routes_projects._handle_project_manage(self, q)
        if op == "project-source":
            return routes_projects._handle_project_source(self, q)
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
            result = {"mesh": p.mesh(rec, q.get("framing") is True)}
            if q.get("inspect") is True and rec.kind == "wood":
                from . import inspection

                result["inspection"] = inspection.describe(rec, result["mesh"])
            return result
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
            elif q["area"] == "manufacturing":
                options["jobs"] = services.recent_manufacturing(folder)
            return options
        if op == "mfg-artifact":
            require(
                q.keys() <= ({"op", "folder", "file"} | AGENT_IDENTITY),
                "Unexpected manufacturing artifact options.",
            )
            return services.manufacturing_artifact(folder, q.get("folder"), q.get("file"))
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

    def _read_bounded_body(self, max_bytes, allowed_ctypes, *, max_len_digits=8):
        ctype = self.headers.get_content_type()
        size = self.headers.get("Content-Length", "")
        if (
            ctype not in allowed_ctypes
            or "Transfer-Encoding" in self.headers
            or len(self.headers.get_all("Content-Length", [])) != 1
            or not size.isascii()
            or not size.isdecimal()
            or len(size) > max_len_digits
            or not 0 < int(size) <= max_bytes
        ):
            return ctype, None
        return ctype, self.rfile.read(int(size))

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

        def _send_event(event_type, data):
            payload = json.dumps(data, allow_nan=False, ensure_ascii=True)
            self.wfile.write(f"event: {event_type}\ndata: {payload}\n\n".encode("utf-8"))
            self.wfile.flush()
            return time.monotonic()

        last_draft = drafts.stamp(session.home)
        settings_mod = _get_settings()
        last_settings_mtime = None
        if not session.demo and settings_mod is not None:
            try:
                last_settings_mtime = settings_mod.settings_mtime_ns(session.home)
            except (ValueError, OSError):
                last_settings_mtime = None
        try:
            last_beat = _send_event("connected", {"ok": True})
            heartbeat_s = float(getattr(self.server, "sse_heartbeat_s", 15.0))
            while not self.server.stop_event.is_set():
                wait_s = min(0.25, max(0.05, heartbeat_s))
                try:
                    item = q.get(timeout=wait_s)
                    event_type, data = _normalize_sse_item(item)
                    last_beat = _send_event(event_type, data)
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
                        last_beat = _send_event("designer_changed", {})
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
                                last_beat = _send_event(
                                    "settings_changed",
                                    {
                                        "changed": {},
                                        "settings": loaded,
                                        "source": "external",
                                    },
                                )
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
        ctype, raw = self._read_bounded_body(
            4096,
            ("application/x-www-form-urlencoded", "application/json"),
            max_len_digits=6,
        )
        is_form = ctype == "application/x-www-form-urlencoded"
        is_json = ctype == "application/json"
        if raw is None:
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
            # History navigation writes these routes. Only serve the static shell.
            if re.fullmatch(
                r"/\?tab=[a-z-]{1,32}(?:&project=[a-zA-Z0-9][a-zA-Z0-9_-]{0,62})?(?:&stage=[a-z-]{1,32})?",
                self.path,
            ):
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
        _, raw = self._read_bounded_body(max_body, ("application/json",))
        if raw is None:
            return self.send_data(400, {"error": f"Expected up to {size_label} of JSON."})
        try:
            query = json.loads(raw)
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
            # Chrome opens parallel module connections while the previous tab's
            # event stream closes. The five-slot Windows backlog can reject a
            # whole import burst and strand the static "Opening workshop" shell.
            self.request_queue_size = max(self.request_queue_size, 64)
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

        _require_serve_auth(session.home, self.trusted_proxies)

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
            _require_serve_auth(core.data_root(), trusted_proxies)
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
            _require_serve_auth(home_path, trusted_proxies)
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

            banner = (
                "CAD Workshop · Self-hosted server · Ctrl+C to stop"
                if serve
                else "CAD Workshop · Private session link · Ctrl+C to stop"
            )
            print(banner, url, sep="\n", flush=True)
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
