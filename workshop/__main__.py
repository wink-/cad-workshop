"""Run from a checkout via ./cad or cad.cmd."""

import argparse
import difflib
import importlib
import json
import subprocess
import sys
from pathlib import Path

ROOT_EPILOG = """Quick start:
  ./cad start                      Open the Web Studio and built-in AI assistant
  ./cad start --demo               Try disposable sample projects in the browser
  ./cad stop                       Stop the running local Web Studio server
  ./cad restart [--background]     Restart the local Web Studio cleanly
  ./cad status [--json]            Inspect workspace, skills, and station capabilities
  ./cad new <kind> <name>          Create a local design (part, custom, cabinet, wood, plan, building, architecture, profile)
  ./cad mcp --studio --config      Print read-only MCP config for external AI agents (add --allow-settings for writes)
  ./cad settings list [--json]     Inspect or change personal workspace preferences

Common workflows:
  ./cad wood preview NAME --json   Verify proposed JSON from stdin against this project
  ./cad build <name> --json        Build exports and checks for a local project
  ./cad assembly <name>            Inspect a native SolidCraft assembly or component layout
  ./cad validate <name> --json     Validate geometry, drawings, and intent targets
  ./cad view <name>                Serve a unified HTML build packet in the browser
  ./cad doctor                     Verify the runtime and CAD reference round trip
  ./cad ai keys list               Check configured provider API keys (personal session)"""

# Lazy module map for PEP 562 __getattr__ and single-command subparser registration.
_LAZY_MODULES = {
    "app": "workshop.app",
    "apps": "workshop.apps",
    "architectural_exchange": "workshop.architecture.exchange",
    "arsenal": "workshop.arsenal",
    "auth": "workshop.app.auth",
    "backup": "workshop.backup",
    "benchmark": "workshop.benchmark",
    "bim": "workshop.bim",
    "capture": "workshop.capture",
    "catalog": "workshop.catalog",
    "cli": "workshop.parts.cli",
    "cloud_sync": "workshop.cloud_sync",
    "core": "workshop.core",
    "custom": "workshop.custom",
    "cutting": "workshop.cutting",
    "desk": "workshop.desk",
    "electronics": "workshop.electronics",
    "fleet": "workshop.fleet",
    "handoff": "workshop.handoff",
    "hardware": "workshop.lab.hardware",
    "intent": "workshop.intent",
    "intelligence": "workshop.intelligence",
    "jobs": "workshop.jobs",
    "lab": "workshop.lab",
    "layout": "workshop.layout",
    "machine": "workshop.machine",
    "manufacturing": "workshop.manufacturing",
    "miniature": "workshop.miniature",
    "native_bim": "workshop.native_bim",
    "onboarding": "workshop.onboarding",
    "packet": "workshop.packet",
    "records": "workshop.review.records",
    "release": "setup.release",
    "review": "workshop.review.cli",
    "server": "workshop.review.server",
    "service": "workshop.service",
    "settings": "workshop.settings",
    "simulation": "workshop.simulation",
    "stack": "workshop.stack",
    "sync": "workshop.sync",
    "templates": "workshop.wood.templates",
    "wood": "workshop.wood.program_cli",
    "variants": "workshop.variants",
    "vet": "workshop.vet",
    "workspace": "workshop.workspace",
}

_ADDON_MODULES = {
    "app": "app",
    "auth": "auth",
    "service": "service",
    "setup": "onboarding",
    "cloud-sync": "cloud_sync",
    "benchmark": "benchmark",
    "stack": "stack",
    "intent": "intent",
    "ai": "intelligence",
    "jobs": "jobs",
    "lab": "lab",
    "hardware-info": "hardware",
    "hardware-probe": "hardware",
    "vet": "vet",
    "arsenal": "arsenal",
    "catalog": "catalog",
    "manufacture": "manufacturing",
    "verify-manufacturing": "manufacturing",
    "print-profiles": "manufacturing",
    "import-ifc": "architectural_exchange",
    "templates": "templates",
    "wood": "wood",
    "capture": "capture",
    "dimensions": "capture",
    "capture-check": "capture",
    "custom": "custom",
    "cut": "cutting",
    "electronics": "electronics",
    "layout": "layout",
    "ifc": "bim",
    "miniature": "miniature",
    "dashboard": "desk",
    "view": "packet",
    "variants": "variants",
    "release": "handoff",
    "verify-release": "handoff",
}

# Lightweight command index used for root --help and fast unknown-command errors.
_COMMAND_HELP = {
    "workspace": "show or configure the active personal workspace",
    "review": "inspect saved revisions and review artifacts",
    "revisions": "list saved revisions for a project",
    "compare": "compare two revisions of a project",
    "assembly": "inspect a native SolidCraft assembly or motion study",
    "inspect": "inspect a saved CAD revision or export .glb",
    "live": "inspect the latest live revision",
    "components": "list components in a saved CAD revision",
    "mcp": "run the CAD Workshop stdio MCP server",
    "update": "update the local CAD Workshop checkout",
    "rollback": "roll back to the previous release checkpoint",
    "recover": "recover an interrupted release update",
    "machine": "manage local station hardware capabilities",
    "freecad": "run optional FreeCAD BIM round trips",
    "bim-check": "verify IFC and BIM checks",
    "simulate": "run engineering simulation studies",
    "backup": "create a local workspace backup archive",
    "restore": "restore a local workspace backup archive",
    "sync": "sync projects with a configured private remote",
    "fleet": "run portable fleet readiness checks",
    "settings": "inspect, update, or reset personal workspace settings",
    "app": "start the local CAD Workshop application",
    "auth": "manage self-hosted authentication credentials",
    "service": "manage self-hosted background service integration",
    "cloud-sync": "manage opt-in cloud workspace sync",
    "benchmark": "prepare and evaluate CAD Workshop benchmarks",
    "stack": "manage software stack inventory and rollout gates",
    "intent": "manage measured requirements and intent checks",
    "ai": "manage AI providers, keys, and review helpers",
    "jobs": "queue, inspect, and run background CAD jobs",
    "lab": "run isolated synthetic renderer and Baku lab trials",
    "hardware-info": "display local hardware and GPU diagnostics",
    "hardware-probe": "probe optional native render devices",
    "vet": "review candidate tools, plugins, and integrations",
    "arsenal": "search and maintain the personal hardware arsenal",
    "catalog": "look up hardware, materials, stock, and estimates",
    "manufacture": "prepare checked manufacturing packages",
    "verify-manufacturing": "verify a manufacturing archive digest",
    "print-profiles": "list available 3D print profiles",
    "import-ifc": "import an IFC building model into a project",
    "templates": "generate full-size 1:1 woodworking templates for a project",
    "wood": "check, compile, preview or save a project from a wood program",
    "capture": "reconstruct geometry from photos, scans, or drawings",
    "dimensions": "extract calibrated dimensions from references",
    "capture-check": "check capture evidence against target geometry",
    "custom": "manage custom declarative solid projects",
    "cut": "generate woodworking and sheet cut plans",
    "electronics": "inspect KiCad PCBs, traces, and enclosures",
    "layout": "check room layouts and clearances",
    "ifc": "export IFC4 BIM files",
    "miniature": "export scaled printable miniatures",
    "dashboard": "build an offline project dashboard",
    "view": "serve or write a unified HTML shop packet",
    "variants": "compare parametric design variants",
    "release": "package a checked design release archive",
    "verify-release": "verify a design release archive",
    "status": "inspect active workspace, projects, skills and station capabilities",
    "setup": "inspect this computer, recommend optional tools, and finish station setup",
    "start": "launch the local CAD Workshop Web Studio",
    "stop": "stop the running local CAD Workshop Web Studio server",
    "restart": "restart the running local CAD Workshop Web Studio server",
    "doctor": "verify the runtime and rebuild a temporary CAD sample",
    "apps": "preview optional native applications and install on request",
    "example": "generate sample designs under out/",
    "build": "build a local design",
    "validate": "validate a local design",
    "new": "start a local project brief and parameter file",
    "print": "prepare print handoff for a part or enclosure",
    "measure": "record physical measurements for a part",
    "calibrate": "update printer calibration from measured coupons",
    "parts": "list available parametric part templates",
    "hardware": "inspect shared hardware definitions",
}


def _load(name: str):
    return importlib.import_module(_LAZY_MODULES[name])


def __getattr__(name: str):
    if name in _LAZY_MODULES:
        return _load(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def plot_scale(value):
    return int(value.removeprefix("1:"))


_ROOT_HELP_GROUPS = (
    (
        "Start & Studio",
        ("start", "stop", "restart", "status", "setup", "app", "doctor", "settings", "mcp", "ai"),
    ),
    (
        "Create & Build",
        ("new", "build", "validate", "example", "parts", "hardware", "wood", "custom", "capture"),
    ),
    (
        "Review & Shop Packet",
        ("view", "review", "revisions", "compare", "assembly", "inspect", "intent"),
    ),
    (
        "Manufacturing & Simulation",
        ("print", "measure", "calibrate", "manufacture", "cut", "simulate", "electronics"),
    ),
    (
        "Catalog & Arsenal",
        ("catalog", "arsenal"),
    ),
    (
        "Workspace, Sync & Fleet",
        ("workspace", "backup", "restore", "sync", "fleet", "machine", "jobs"),
    ),
)

_ALL_COMMAND_GROUPS = (
    (
        "Start & Studio",
        ("start", "stop", "restart", "status", "setup", "app", "doctor", "apps", "settings", "mcp", "ai"),
    ),
    (
        "Create & Build",
        (
            "new",
            "build",
            "validate",
            "example",
            "parts",
            "hardware",
            "custom",
            "capture",
            "dimensions",
            "capture-check",
            "wood",
            "templates",
            "import-ifc",
        ),
    ),
    (
        "Review & Shop Packet",
        (
            "view",
            "review",
            "revisions",
            "compare",
            "assembly",
            "inspect",
            "live",
            "components",
            "dashboard",
            "intent",
            "layout",
        ),
    ),
    (
        "Manufacturing & Simulation",
        (
            "print",
            "measure",
            "calibrate",
            "manufacture",
            "verify-manufacturing",
            "print-profiles",
            "cut",
            "simulate",
            "electronics",
            "ifc",
            "miniature",
            "freecad",
            "bim-check",
            "variants",
            "release",
            "verify-release",
        ),
    ),
    (
        "Catalog & Arsenal",
        ("catalog", "arsenal"),
    ),
    (
        "Workspace, Sync & Fleet",
        (
            "workspace",
            "backup",
            "restore",
            "sync",
            "cloud-sync",
            "fleet",
            "machine",
            "jobs",
            "auth",
            "service",
            "update",
            "rollback",
            "recover",
            "benchmark",
            "stack",
            "lab",
            "hardware-info",
            "hardware-probe",
            "vet",
        ),
    ),
)


def format_root_help(*, all_commands: bool = False) -> str:
    """Format grouped root CLI help without importing subcommand modules."""
    groups = _ALL_COMMAND_GROUPS if all_commands else _ROOT_HELP_GROUPS
    lines = [
        "usage: cad [-h] [--help-all] <command> [options]",
        "",
        "CAD Workshop",
        "",
    ]
    width = 22
    for title, names in groups:
        lines.append(f"{title}:")
        for name in names:
            desc = _COMMAND_HELP.get(name, "")
            if len(name) >= width - 1:
                lines.append(f"  {name}")
                lines.append(f"  {' ' * width}{desc}")
            else:
                lines.append(f"  {name:<{width}}{desc}")
        lines.append("")
    if not all_commands:
        lines.append(
            f"Showing {sum(len(names) for _, names in groups)} of {len(_COMMAND_HELP)} commands. "
            "Run 'cad --help-all' for the complete list."
        )
        lines.append("")
    lines.append(ROOT_EPILOG)
    return "\n".join(lines)


def _suggest_project_error(core_mod, name: str, exc: ValueError) -> ValueError:
    try:
        projects_dir = core_mod.data_root() / "projects"
        if projects_dir.is_dir():
            candidates = sorted(
                p.name
                for p in projects_dir.iterdir()
                if p.is_dir() and (p / "design.toml").is_file()
            )
            matches = difflib.get_close_matches(name, candidates, n=3, cutoff=0.6)
            if matches:
                return ValueError(f"{exc} Did you mean: {', '.join(matches)}?")
    except (OSError, ValueError):
        pass
    return exc


def _print_next_hint(command: str, name: str) -> None:
    if command == "new":
        print(f"Next: cad build {name}  |  cad start --project {name}")
    elif command == "build":
        print(f"Next: cad view {name}  |  cad validate {name}  |  cad start --project {name}")
    elif command == "validate":
        print(f"Next: cad view {name}  |  cad start --project {name}")


def _first_command(argv: list[str]) -> str | None:
    for token in argv:
        if token in ("-h", "--help", "--help-all"):
            return None
        if token == "--":
            return None
        if not token.startswith("-"):
            return token
    return None


def _register_start(sub) -> None:
    start = sub.add_parser("start", help=_COMMAND_HELP["start"])
    start.add_argument(
        "--demo", action="store_true", help="use disposable sample projects and stock"
    )
    start.add_argument("--project", help="start in Design for a local project name")
    start.add_argument("--port", type=int, default=0, help="loopback port, default automatic")
    start.add_argument(
        "--model", help="use an installed Ollama model on the local computer for chat"
    )
    start.add_argument(
        "--serve",
        action="store_true",
        help="run in self-hosted server mode with passphrase or trusted-proxy auth",
    )
    start.add_argument(
        "--bind",
        default="127.0.0.1",
        help="address to bind in --serve mode (default 127.0.0.1)",
    )
    start.add_argument(
        "--public-origin",
        help="public origin URL (e.g. https://cad.example.com) when behind a reverse proxy",
    )
    start.add_argument(
        "--trusted-proxy",
        action="append",
        default=[],
        help="trusted reverse-proxy IP or CIDR (repeatable)",
    )
    start.add_argument(
        "--auth-header",
        default="Tailscale-User-Login",
        help="trusted-proxy identity header name (default Tailscale-User-Login)",
    )
    start.add_argument(
        "--no-open",
        action="store_true",
        help="print the session link without opening a browser",
    )
    start.add_argument(
        "--restart",
        action="store_true",
        help="stop any running server for this workspace before starting",
    )
    start.add_argument(
        "-d",
        "--background",
        action="store_true",
        help="start detached in the background and print the session link",
    )


def _register_restart(sub) -> None:
    restart_p = sub.add_parser("restart", help=_COMMAND_HELP["restart"])
    restart_p.add_argument(
        "-d",
        "--background",
        action="store_true",
        help="start detached in the background and print the session link",
    )
    restart_p.add_argument(
        "--port", type=int, default=0, help="override port (defaults to prior port or auto)"
    )
    restart_p.add_argument("--project", help="override Design startup project name")
    restart_p.add_argument("--model", help="override Ollama chat model")
    restart_p.add_argument(
        "--no-open",
        action="store_true",
        help="print the session link without opening a browser",
    )
    restart_p.add_argument(
        "--json",
        action="store_true",
        help="print JSON startup metadata (use with --background)",
    )


def _register_command(sub, cmd: str) -> None:
    if cmd == "workspace":
        _load("workspace").register(sub)
    elif cmd in ("review", "revisions", "compare"):
        _load("review").register(sub)
    elif cmd in ("assembly", "inspect", "live", "components"):
        _load("review").register_models(sub)
    elif cmd == "mcp":
        _load("server").register(sub)
    elif cmd in ("update", "rollback", "recover"):
        _load("release").register(sub)
    elif cmd == "machine":
        _load("machine").register(sub)
    elif cmd in ("freecad", "bim-check"):
        _load("native_bim").register(sub)
    elif cmd == "simulate":
        _load("simulation").register(sub)
    elif cmd in ("backup", "restore"):
        _load("backup").register(sub)
    elif cmd == "sync":
        _load("sync").register(sub)
    elif cmd == "fleet":
        _load("fleet").register(sub)
    elif cmd == "settings":
        _load("settings").register(sub)
    elif cmd in _ADDON_MODULES:
        _load(_ADDON_MODULES[cmd]).register(sub)
    elif cmd == "status":
        status = sub.add_parser("status", help=_COMMAND_HELP["status"])
        status.add_argument(
            "--json", action="store_true", help="print a machine-readable report"
        )
    elif cmd == "start":
        _register_start(sub)
    elif cmd == "stop":
        stop_p = sub.add_parser("stop", help=_COMMAND_HELP["stop"])
        stop_p.add_argument(
            "--json", action="store_true", help="print a machine-readable report"
        )
    elif cmd == "restart":
        _register_restart(sub)
    elif cmd == "doctor":
        apps = _load("apps")
        doctor = sub.add_parser("doctor", help=_COMMAND_HELP["doctor"])
        doctor.add_argument("--profile", action="append", default=[], choices=apps.PROFILES)
        doctor.add_argument(
            "--refresh-machine",
            action="store_true",
            help="also update the private machine capability store",
        )
        doctor.add_argument(
            "--json", action="store_true", help="print a machine-readable report"
        )
    elif cmd == "apps":
        apps = _load("apps")
        native = sub.add_parser("apps", help=_COMMAND_HELP["apps"])
        native.add_argument("profiles", nargs="+", choices=apps.PROFILES)
        native.add_argument(
            "--install", action="store_true", help="run missing application installs"
        )
    elif cmd == "example":
        simulation = _load("simulation")
        manufacturing = _load("manufacturing")
        example = sub.add_parser("example", help=_COMMAND_HELP["example"])
        example.add_argument(
            "kind",
            nargs="?",
            default="shed",
            choices=(
                "assembly",
                "shed",
                "building",
                "plan",
                "workshop",
                "capture",
                "wood",
                "architecture",
                "simulation",
                "manufacturing",
                "catalog",
                "electronics",
            ),
        )
        simulation.options(example, example=True)
        example.add_argument(
            "--process",
            choices=[*manufacturing.PROCESSES, "all"],
            help="manufacturing example (default all)",
        )
    elif cmd in ("build", "validate"):
        task = sub.add_parser(cmd, help=_COMMAND_HELP[cmd])
        task.add_argument("name")
        task.add_argument("--json", action="store_true")
        if cmd == "build":
            task.add_argument("--profile", help="part FDM profile name")
            task.add_argument(
                "--paper",
                type=str.lower,
                help="drawing sheet size (letter, tabloid, a4, a3, a2, arch-d)",
            )
            task.add_argument(
                "--scale",
                type=plot_scale,
                help="drawing scale denominator or ratio, e.g. 48 or 1:48",
            )
    elif cmd == "new":
        core = _load("core")
        from .wood import FAMILIES

        new = sub.add_parser("new", help=_COMMAND_HELP["new"])
        new.add_argument("kind", choices=(*core.TEMPLATES, "sheetmetal"))
        new.add_argument("name")
        new.add_argument(
            "--family",
            choices=FAMILIES,
            help="required woodworking family (furniture/cabinetry, or joinery specimens: dado, rabbet, dowel, mortise-tenon)",
        )
        new.add_argument(
            "--units",
            choices=("in", "mm"),
            help="plan, building or wood units (default in)",
        )
        new.add_argument(
            "--from-plan", help="copy a local plan into a new building project"
        )
        _load("cli").register(sub, new)
    elif cmd in ("print", "measure", "calibrate", "parts", "hardware"):
        _load("cli").register(sub)


def main():
    parser = argparse.ArgumentParser(
        prog="cad",
        description="CAD Workshop",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=ROOT_EPILOG,
    )
    parser.add_argument(
        "--help-all",
        action="store_true",
        default=argparse.SUPPRESS,
        help="show all commands grouped by category",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    argv = sys.argv[1:]
    cmd = _first_command(argv)
    if cmd is None:
        if "--help-all" in argv and "--" not in argv:
            print(format_root_help(all_commands=True))
            raise SystemExit(0)
        if ("-h" in argv or "--help" in argv) and "--" not in argv:
            print(format_root_help(all_commands=False))
            raise SystemExit(0)
    if cmd is not None and cmd not in _COMMAND_HELP:
        matches = difflib.get_close_matches(cmd, _COMMAND_HELP.keys(), n=3, cutoff=0.6)
        hint = f" Did you mean: {', '.join(matches)}?" if matches else ""
        print(f"cad: unknown command '{cmd}'.{hint}", file=sys.stderr)
        print(
            "Run 'cad --help' for common commands or 'cad --help-all' for all commands.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    if cmd is not None and cmd in _COMMAND_HELP:
        _register_command(sub, cmd)
    else:
        for name, help_text in _COMMAND_HELP.items():
            sub.add_parser(name, help=help_text)
    args = parser.parse_args(argv)

    if args.command in ("assembly", "inspect", "live", "components"):
        return _load("review").models(args)
    if args.command == "mcp":
        return _load("server").run(args)
    if args.command in ("revisions", "review", "compare"):
        return _load("review").run(args)
    if args.command in ("update", "rollback", "recover"):
        return _load("release").run(args)
    if args.command == "workspace":
        return _load("workspace").run(args)
    if args.command == "backup":
        core = _load("core")
        print(_load("backup").backup(core.data_root(), args.name, args.references))
        return 0
    if args.command == "restore":
        core = _load("core")
        print(_load("backup").restore(core.data_root(), args.archive))
        return 0
    if args.command == "sync":
        return _load("sync").run(args)
    if args.command == "machine":
        return _load("machine").run(args)
    if args.command == "settings":
        return _load("settings").run(args)
    if args.command == "jobs" and args.action == "cloud":
        return _load("jobs").run(args)

    machine = _load("machine")
    config = machine.load()
    machine.apply(config)

    if args.command == "status":
        from . import capabilities
        from .app import assistant
        from .app import projects as app_projects

        core = _load("core")
        workspace = _load("workspace")
        ws_raw = workspace.show(core.ROOT)
        ws_info = {
            "ok": bool(ws_raw.get("ok")),
            "mode": str(ws_raw.get("mode") or "local"),
        }
        projects_dir = Path(ws_raw["projects"])
        if (
            not projects_dir.exists()
            and not projects_dir.is_symlink()
            and not projects_dir.is_junction()
        ):
            project_count = 0
        else:
            try:
                project_count = len(app_projects.projects(projects_dir))
            except PermissionError as exc:
                raise PermissionError(workspace.permission_hint(exc)) from exc
        skill_count = len(assistant.skills())
        profile = capabilities.adapt.profile()
        if args.json:
            print(
                json.dumps(
                    {
                        "workspace": ws_info,
                        "projects_count": project_count,
                        "skills_count": skill_count,
                        "profile": profile,
                    },
                    indent=2,
                    allow_nan=False,
                )
            )
        else:
            print(
                capabilities.adapt.format_status(
                    profile, ws_info, project_count, skill_count
                )
            )
        return 0
    if args.command == "start":
        from . import capabilities

        core = _load("core")
        workspace = _load("workspace")
        try:
            summary = capabilities.adapt.profile(demo=args.demo).get("summary_text")
        except Exception:  # noqa: BLE001 - station summary must not block launch
            summary = None
        if summary:
            mode = "demo"
            if not args.demo:
                try:
                    mode = str(workspace.show(core.ROOT).get("mode") or "local")
                except (OSError, ValueError):
                    mode = "local"
            print(f"CAD Workshop ({mode}) · {summary}", flush=True)
        args.open = not args.no_open
        return _load("app").run(args)
    if args.command == "stop":
        return _load("app").stop_command(args)
    if args.command == "restart":
        return _load("app").restart_command(args)
    if args.command == "example":
        if args.process and args.kind != "manufacturing":
            parser.error("--process is only for example manufacturing")
        if (args.study or args.native) and args.kind != "simulation":
            parser.error("--study and --native are only for example simulation")
        if args.kind == "assembly":
            from .review import native_assembly

            return native_assembly.example(args.json)
        if args.kind in ("manufacturing", "catalog", "electronics"):
            return _load(args.kind).run(args)
    if args.command == "simulate" or (
        args.command == "example" and args.kind == "simulation"
    ):
        return _load("simulation").run(args)
    if args.command == "example" and (args.study or args.native or args.json):
        parser.error(
            "--study and --native require example simulation. --json requires example assembly, simulation, manufacturing, catalog or electronics."
        )
    if args.command in ("freecad", "bim-check"):
        return _load("native_bim").run(args)
    if args.command in _ADDON_MODULES:
        return _load(_ADDON_MODULES[args.command]).run(args)
    if args.command == "fleet":
        return _load("fleet").run(args, config)
    if args.command == "doctor":
        core = _load("core")
        report = core.doctor([*config["required"], *args.profile], config["printer"])
        if args.refresh_machine:
            from . import capabilities

            capabilities.automatic(capabilities.refresh, report)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            for row in report["checks"]:
                print(f"[{row['status']:8}] {row['check']}: {row['detail']}")
            print(
                "Workshop ready."
                if report["ok"]
                else "Required checks failed. See docs/deployment.md."
            )
        return 0 if report["ok"] else 1
    if args.command == "apps":
        _load("apps").provision(args.profiles, args.install)
        if args.install:
            from . import capabilities

            capabilities.automatic(capabilities.refresh)
    elif args.command == "example":
        if args.kind == "architecture":
            from .architecture import showcase

            print(showcase())
        elif args.kind == "wood":
            from .wood.example import showcase

            print(showcase())
        elif args.kind == "capture":
            print(_load("capture").example())
        elif args.kind == "workshop":
            from .desk import showcase

            print(showcase())
        elif args.kind == "shed":
            print(_load("core").example())
        elif args.kind == "building":
            from .buildings.workflow import example

            print(example())
        else:
            from .plans.workflow import example

            print(example())
    elif args.command == "new":
        core = _load("core")
        if (
            args.kind in ("plan", "building", "wood")
            and not args.from_plan
            and args.units is None
        ):
            args.units = config["units"]
        if args.kind == "wood" and not args.family:
            parser.error("Choose a wood family with --family")
        if args.kind == "sheetmetal":
            if args.part not in (None, "plate"):
                raise ValueError("--type applies to part projects; sheetmetal uses plate")
            project_dir = core.new_project(
                "part",
                args.name,
                part="plate",
                fastener=args.hardware or "M5",
                units=args.units,
                from_plan=args.from_plan,
                family=args.family,
            )
            design_path = project_dir / "design.toml"
            header = design_path.read_text(encoding="utf8").split("[dimensions]", 1)[0]
            design_path.write_text(
                header
                + "[dimensions]\n"
                + "width_mm = 110\n"
                + "depth_mm = 65\n"
                + "height_mm = 2.0\n"
                + "pitch_x_mm = 90\n"
                + "pitch_y_mm = 45\n"
                + "corner_mm = 3\n",
                encoding="utf8",
            )
            sm_path = project_dir / "src" / "manufacturing" / "sheetmetal.toml"
            if not sm_path.exists():
                template = core.ROOT / "examples" / "manufacturing" / "sheetmetal.toml"
                if template.is_file():
                    sm_path.parent.mkdir(parents=True, exist_ok=True)
                    sm_path.write_text(template.read_text(encoding="utf8"), encoding="utf8")
            print(core.public_path(project_dir))
            print(
                f"Next: cad build {args.name}  |  cad manufacture {args.name} --process sheetmetal --pack"
            )
        else:
            print(
                core.public_path(
                    core.new_project(
                        args.kind,
                        args.name,
                        part=args.part,
                        fastener=args.hardware,
                        units=args.units,
                        from_plan=args.from_plan,
                        family=args.family,
                    )
                )
            )
            _print_next_hint("new", args.name)
    elif args.command in ("build", "validate", "print", "measure", "calibrate"):
        core = _load("core")
        intent = _load("intent")
        records = _load("records")
        cli = _load("cli")
        try:
            folder = core.project(args.name)
        except ValueError as exc:
            if "not found" in str(exc):
                raise _suggest_project_error(core, args.name, exc) from exc
            raise
        if args.command in ("validate", "print"):
            spec = intent.current(folder)
            if spec is not None:
                intent.enforce(records.read(folder), spec)
        kind = core.read_toml(folder / "design.toml").get("kind")
        if kind == "architecture":
            engine = core.workflow(kind)
            if args.command == "build":
                if args.profile:
                    parser.error("--profile applies only to parts")
                dest, report = engine.build(folder, args.paper, args.scale)
            elif args.command == "validate":
                dest, report = engine.validate(folder)
            else:
                parser.error("Use build or validate for architectural projects")
            if args.json:
                print(
                    json.dumps(
                        core.public_cli({"directory": dest, **report}), indent=2
                    )
                )
            else:
                print(
                    f"{report['storeys']} storeys, {report['net_m2']:.2f} m² net, {report['elements']} verified STEP and IFC elements, {report['checks']['drawing_pages']} sheets."
                )
                print(report["status"])
                print(
                    "IFC contains the complete design.toml, including comments and site coordinates. Review before sharing."
                )
                for warning in report["warnings"]:
                    print("Review", warning)
                print(core.public_path(dest))
                _print_next_hint(args.command, args.name)
        elif kind in ("plan", "building"):
            if kind == "building":
                from .buildings import workflow
            else:
                from .plans import workflow

            if args.command == "build":
                if args.profile:
                    parser.error("--profile applies only to parts")
                dest, report = workflow.build(folder, args.paper, args.scale)
            elif args.command == "validate":
                dest, report = workflow.validate(folder)
            else:
                parser.error("Use build and validate for plans and buildings.")
            from .review.access import from_source, routes

            access = routes(
                from_source(
                    core.read_toml(dest / "design.toml"),
                    report["paper"],
                    report["scale"],
                )
            )
            if args.json:
                print(
                    json.dumps(
                        core.public_cli(
                            {"directory": dest, **report, "access": access}
                        ),
                        indent=2,
                    )
                )
            else:
                print(
                    f"Verified full-size DXF and {report['paper']} PDF at 1:{report['scale']}. "
                    f"{report['rooms']} room{'' if report['rooms'] == 1 else 's'}, {report['net_label']} net."
                )
                if kind == "building":
                    print(
                        f"{report['checks']['sheets']} sheets, {report['checks']['framing_solids']} timber members. Open drawings.pdf and model.html."
                    )
                    print(report["status"])
                if access["unreachable"]:
                    print(
                        "Warning · no confirmed door route from outside to",
                        ", ".join(access["unreachable"]),
                    )
                if access["unresolved_doors"]:
                    print(
                        "Warning · check door boundaries",
                        ", ".join(access["unresolved_doors"]),
                    )
                if report["omitted_opening_chains"]:
                    print(
                        "Tight opening chains omitted. See openings.csv for",
                        *report["omitted_opening_chains"],
                    )
                print(core.public_path(dest))
                _print_next_hint(args.command, args.name)
        elif kind in ("custom", "cabinet", "profile", "wood"):
            engine = core.workflow(kind)
            if args.command == "print" and kind in ("custom", "profile"):
                engine.handoff(folder, args.open, as_json=args.json)
                return 0
            if args.command == "build":
                if any(
                    value is not None
                    for value in (args.profile, args.scale, args.paper)
                ):
                    parser.error(
                        'Set project options (e.g. profile = "...") in design.toml for this project kind'
                    )
                dest, report = engine.build(folder)
            elif args.command == "validate":
                dest, report = engine.validate(folder)
            else:
                parser.error("This command requires a compatible part project")
            if args.json:
                print(
                    json.dumps(
                        core.public_cli({"directory": dest, **report}), indent=2
                    )
                )
            else:
                if kind == "wood":
                    print(
                        f"Verified {report['pieces']} wood parts · {report['operations']} operations · {report['hardware_count']} hardware items. Review assembly.pdf."
                    )
                elif kind in ("custom", "profile"):
                    print(
                        f"Verified STEP, 3MF and STL · {report['envelope_mm']} mm. Review print.md before slicing."
                    )
                else:
                    print(
                        f"Verified {report['panels']} panels · {report['size_mm']} mm. Review panels.csv and drilling.csv."
                    )
                print(core.public_path(dest))
                _print_next_hint(args.command, args.name)
        elif kind == "part":
            if args.command == "build" and args.profile is None:
                args.profile = config["printer"]
            if args.command == "build" and (
                args.paper is not None or args.scale is not None
            ):
                parser.error("--paper and --scale apply only to plans and buildings")
            rc = cli.run(args) or 0
            if rc == 0 and args.command in ("build", "validate") and not args.json:
                _print_next_hint(args.command, args.name)
            return rc
        else:
            parser.error("Unsupported project kind")
    else:
        return _load("cli").run(args) or 0
    return 0


if __name__ == "__main__":
    # Redirected Windows streams inherit a legacy code page. A workspace
    # path must still print after a successful operation (including setup).
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if stream is not None:
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        sys.exit(main())
    except (OSError, ValueError, ImportError, subprocess.CalledProcessError) as exc:
        sys.exit(f"cad: {exc}")
