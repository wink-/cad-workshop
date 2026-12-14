"""Local CAD Workshop application. Only trusted static assets are served directly."""

import json
import secrets
import threading
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, machine
from ..parts.catalog import require

STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/viewer.js": ("viewer.js", "text/javascript"),
}
LIMIT = 2_000_000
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
        self.lock = threading.Lock()
        self.secret = secrets.token_urlsafe(32)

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

    def dispatch(self, q):
        from .. import capabilities, fleet, wood
        from ..parts import catalog, design
        from ..review import records
        from . import assistant, services
        from . import projects as p

        op = q["op"]
        self.guard_workspace()
        if op == "assembly-edit":
            from . import assembly_edits

            return assembly_edits.handle(self, q)
        if op in (
            "assembly-build",
            "assembly-validate",
            "assembly-mesh",
            "assembly-file",
        ):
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
        if op == "benchmark":
            from ..benchmark.desk import Desk

            if self.benchmarks is None:
                self.benchmarks = Desk()
            return self.benchmarks.handle(q)
        if op == "dashboard":
            return {
                "projects": p.projects(self.projects),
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
            require(q.keys() == {"op"}, "Station profile accepts no options.")
            try:
                return capabilities.adapt.profile(demo=self.demo)
            except Exception:  # noqa: BLE001 - keep local paths out of responses
                raise ValueError(
                    "Could not check this computer. Inspect local machine settings."
                ) from None
        if op == "agent":
            from ..intelligence import agent

            action = q.get("action")
            require(
                isinstance(action, str)
                and action in ("options", "prepare", "confirm", "cancel"),
                "Choose an agent action.",
            )
            if action == "options":
                require(q.keys() == {"op", "action"}, "Unexpected agent options.")
                return agent.options(demo=self.demo, default_ollama=self.model) | {
                    "consented_providers": sorted(
                        {prov for prov, _ in self.agent_consents}
                    )
                }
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
                require(
                    q.keys()
                    <= ({"op", "action", "challenge", "remember"} | AGENT_IDENTITY),
                    "Unexpected confirmation options.",
                )
                challenge = q.get("challenge")
                require(
                    isinstance(challenge, str) and bool(challenge),
                    "The request confirmation expired. Submit again.",
                )
                if "remember" in q:
                    require(
                        type(q["remember"]) is bool,
                        "Remember flag must be a boolean.",
                    )
                entry = self.agent_challenges.pop(challenge, None)
                require(
                    entry is not None,
                    "The request confirmation expired. Submit again.",
                )
                self.guard_workspace()
                if self.demo and entry["remote"]:
                    raise ValueError(
                        "API keys require a personal session without --demo."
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
                    folder = p.folder_at(self.projects, entry["project_key"])
                    rec = records.read(folder)
                    require(
                        rec.digest == entry["digest"],
                        "The project changed before sending. Review again.",
                    )
                    info = p.describe(folder)
                else:
                    require(
                        not (q.keys() & AGENT_IDENTITY),
                        "The project changed before sending. Review again.",
                    )
                    info = None
                if q.get("remember") is True:
                    self.agent_consents.add((entry["provider"], entry["project_key"]))
                raw = (
                    agent.run_remote(entry["provider"], entry["model"], entry["payload"])
                    if entry["remote"]
                    else agent.run_ollama(entry["model"], entry["payload"])
                )
                parsed = agent.parse_reply(raw, info)
                return {
                    "provider": entry["provider"],
                    "provider_name": entry["provider_name"],
                    "model": entry["model"],
                    "remote": entry["remote"],
                    **parsed,
                }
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
                and (provider == "offline" or provider in agent.SUPPORTED_PROVIDERS),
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
            if self.demo and provider in agent.CLOUD_PROVIDERS:
                raise ValueError(
                    "API keys require a personal session without --demo."
                )
            model = q.get("model")
            if model is None or model == "":
                opts = agent.options(demo=self.demo, default_ollama=self.model)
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
            )
            if (provider, project_key) in self.agent_consents and not review:
                raw = (
                    agent.run_remote(provider, model, prepared["payload"])
                    if prepared["remote"]
                    else agent.run_ollama(model, prepared["payload"])
                )
                self.guard_workspace()
                parsed = agent.parse_reply(raw, info)
                return {
                    "provider": provider,
                    "provider_name": prepared["provider_name"],
                    "model": model,
                    "remote": prepared["remote"],
                    **parsed,
                }
            while len(self.agent_challenges) >= 8:
                self.agent_challenges.pop(next(iter(self.agent_challenges)))
            challenge = secrets.token_urlsafe()
            self.agent_challenges[challenge] = {
                "provider": provider,
                "model": model,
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
                "model": model,
                "remote": prepared["remote"],
                "context_summary": prepared["context_summary"],
                "prompt_preview": prepared["prompt_preview"],
            }
        if op == "new":
            records.regular(self.projects, True)
            folder = core.new_project(
                q["kind"],
                q["name"],
                self.projects,
                **{k: q.get(k) for k in ("part", "fastener", "units", "family")},
            )
            return p.describe(folder)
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
        if op == "fleet":
            return fleet.check(machine.load())
        if op == "stations":
            return services.compare_reports(q["reports"])
        folder = p.folder_at(self.projects, q["name"])
        if op == "project":
            return p.describe(folder)
        p.guard(folder, q)
        if op == "build":
            p.build(folder, self.config)
            return p.describe(folder)
        if op in ("preview", "save", "restore"):
            return p.edit(folder, q, self.config)
        if op == "compare":
            return p.compare(folder, q)
        rec = records.read(folder)
        require(q.get("digest") == rec.digest, "Refresh this project first.")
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
            p.guard(folder, q)
            intent.create(rec, targets, [])
            return p.describe(folder)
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
            return {"keys": services.compatible(folder, q["area"])}
        if op == "process":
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
        self.connection.settimeout(15)

    def send_data(self, code, data, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, allow_nan=False, ensure_ascii=True).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
            "script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob: data:",
        )
        self.end_headers()
        self.wfile.write(data)

    def trusted(self):
        return self.headers.get_all("Host") == [self.server.host]

    def do_GET(self):
        if not self.trusted() or self.path not in STATIC:
            return self.send_data(404, {})
        name, mime = STATIC[self.path]
        self.send_data(
            200, Path(__file__).with_name(name).read_bytes(), mime + "; charset=utf-8"
        )

    def do_POST(self):
        session = self.server.session
        auth = self.headers.get("Authorization", "")
        if (
            not self.trusted()
            or self.path != "/api"
            or self.headers.get_all("Origin") != ["http://" + self.server.host]
            or not auth.isascii()
            or not secrets.compare_digest(auth, "Bearer " + session.secret)
        ):
            return self.send_data(
                403, {"error": "Open the session link printed by cad app."}
            )
        size = self.headers.get("Content-Length", "")
        if (
            self.headers.get_content_type() != "application/json"
            or "Transfer-Encoding" in self.headers
            or len(self.headers.get_all("Content-Length", [])) != 1
            or not size.isascii()
            or not size.isdecimal()
            or len(size) > 8
            or not 0 < int(size) <= LIMIT
        ):
            return self.send_data(400, {"error": "Expected up to 2 MB of JSON."})
        try:
            query = json.loads(self.rfile.read(int(size)))
            require(isinstance(query, dict), "Expected a request object.")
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

    def __init__(self, session, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.session = session
        self.host = f"127.0.0.1:{self.server_port}"


def run(args):
    require(0 <= args.port <= 65535, "Choose a port between 0 and 65535.")
    with TemporaryDirectory() if args.demo else nullcontext(core.data_root()) as home:
        session = Session(
            Path(home),
            machine.defaults() if args.demo else machine.load(),
            demo=args.demo,
            model=args.model,
            project=args.project,
        )
        if args.demo:
            print("Building temporary examples…", flush=True)
            session.populate()
        with Server(session, args.port) as server:
            url = f"http://{server.host}/#{session.secret}"
            print(
                "CAD Workshop · Private session link · Ctrl+C to stop",
                url,
                sep="\n",
                flush=True,
            )
            if args.open:
                import webbrowser

                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    return 0
