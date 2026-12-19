"""Run from a checkout via ./cad or cad.cmd."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from setup import release

from . import (
    app,
    apps,
    arsenal,
    backup,
    benchmark,
    bim,
    capture,
    catalog,
    cloud_sync,
    core,
    custom,
    cutting,
    desk,
    electronics,
    fleet,
    handoff,
    intent,
    intelligence,
    jobs,
    lab,
    layout,
    machine,
    manufacturing,
    miniature,
    native_bim,
    packet,
    service,
    settings,
    simulation,
    stack,
    sync,
    variants,
    vet,
    workspace,
)
from .app import auth
from .architecture import exchange as architectural_exchange
from .lab import hardware
from .parts import cli
from .review import cli as review
from .review import records, server
from .wood import FAMILIES, templates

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
  ./cad build <name> --json        Build exports and checks for a local project
  ./cad assembly <name>            Inspect a native SolidCraft assembly or component layout
  ./cad validate <name> --json     Validate geometry, drawings, and intent targets
  ./cad view <name>                Serve a unified HTML build packet in the browser
  ./cad doctor                     Verify the runtime and CAD reference round trip
  ./cad ai keys list               Check configured provider API keys (personal session)"""


def plot_scale(value):
    return int(value.removeprefix("1:"))


def _parse_cli_setting_value(raw: str):
    def _reject_const(token: str):
        raise ValueError(f"Invalid JSON number constant: {token}")

    try:
        return json.loads(raw, parse_constant=_reject_const)
    except json.JSONDecodeError:
        return raw


def _register_settings(sub) -> None:
    sp = sub.add_parser(
        "settings",
        help="inspect, update, or reset personal workspace settings",
    )
    actions = sp.add_subparsers(dest="settings_action", required=True)

    s_list = actions.add_parser("list", help="list workspace settings and schema")
    s_list.add_argument(
        "--category", choices=settings.CATEGORIES, help="filter by settings category"
    )
    s_list.add_argument("--json", action="store_true")

    s_get = actions.add_parser("get", help="read one workspace setting")
    s_get.add_argument("key", help="dotted setting key, e.g. units.display_units")
    s_get.add_argument("--json", action="store_true")

    s_set = actions.add_parser("set", help="update one workspace setting")
    s_set.add_argument("key", help="dotted setting key, e.g. units.display_units")
    s_set.add_argument(
        "value", help="new value (JSON for objects/booleans/numbers, or string)"
    )
    s_set.add_argument("--json", action="store_true")

    s_reset = actions.add_parser("reset", help="reset workspace settings to defaults")
    s_reset.add_argument("keys", nargs="*", help="optional setting keys to reset")
    s_reset.add_argument(
        "--category", choices=settings.CATEGORIES, help="reset all keys in a category"
    )
    s_reset.add_argument("--json", action="store_true")


def _run_settings(args) -> int:
    action = args.settings_action
    if action == "list":
        report = settings.describe(category=args.category)
        if args.json:
            print(json.dumps(report, indent=2, allow_nan=False))
        else:
            for key, val in report["settings"].items():
                formatted = (
                    val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
                )
                print(f"{key} = {formatted}")
        return 0
    if action == "get":
        if args.key not in settings.SETTINGS_SCHEMA:
            raise ValueError(f"Unknown setting key: {args.key}")
        val = settings.load()[args.key]
        if args.json:
            print(json.dumps({"key": args.key, "value": val}, indent=2, allow_nan=False))
        else:
            print(val if isinstance(val, str) else json.dumps(val, ensure_ascii=False))
        return 0
    if action == "set":
        parsed = _parse_cli_setting_value(args.value)
        result = settings.update({args.key: parsed})
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            val = result["settings"][args.key]
            formatted = (
                val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
            )
            print(f"{args.key} = {formatted}")
        return 0
    if action == "reset":
        result = settings.reset(args.keys or None, category=args.category)
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            if result["changed"]:
                print(
                    f"Reset {len(result['changed'])} setting(s): {', '.join(result['changed'])}"
                )
            else:
                print("Workspace settings already at defaults.")
        return 0
    raise ValueError(f"Unknown settings action: {action}")


def main():
    parser = argparse.ArgumentParser(
        prog="cad",
        description="CAD Workshop",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=ROOT_EPILOG,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    workspace.register(sub)
    review.register(sub)
    review.register_models(sub)
    server.register(sub)
    release.register(sub)
    machine.register(sub)
    native_bim.register(sub)
    simulation.register(sub)
    backup.register(sub)
    sync.register(sub)
    fleet.register(sub)
    _register_settings(sub)
    addons = {
        "app": app,
        "auth": auth,
        "service": service,
        "cloud-sync": cloud_sync,
        "benchmark": benchmark,
        "stack": stack,
        "intent": intent,
        "ai": intelligence,
        "jobs": jobs,
        "lab": lab,
        "hardware-info": hardware,
        "hardware-probe": hardware,
        "vet": vet,
        "arsenal": arsenal,
        "catalog": catalog,
        "manufacture": manufacturing,
        "verify-manufacturing": manufacturing,
        "print-profiles": manufacturing,
        "import-ifc": architectural_exchange,
        "templates": templates,
        "capture": capture,
        "dimensions": capture,
        "capture-check": capture,
        "custom": custom,
        "cut": cutting,
        "electronics": electronics,
        "layout": layout,
        "ifc": bim,
        "miniature": miniature,
        "dashboard": desk,
        "view": packet,
        "variants": variants,
        "release": handoff,
        "verify-release": handoff,
    }
    for module in dict.fromkeys(addons.values()):
        module.register(sub)
    status = sub.add_parser(
        "status",
        help="inspect active workspace, projects, skills and station capabilities",
    )
    status.add_argument(
        "--json", action="store_true", help="print a machine-readable report"
    )
    start = sub.add_parser(
        "start", help="launch the local CAD Workshop Web Studio"
    )
    start.add_argument(
        "--demo", action="store_true", help="use disposable sample projects and stock"
    )
    start.add_argument(
        "--project", help="start in Design for a local project name"
    )
    start.add_argument(
        "--port", type=int, default=0, help="loopback port, default automatic"
    )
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
    stop_p = sub.add_parser(
        "stop", help="stop the running local CAD Workshop Web Studio server"
    )
    stop_p.add_argument(
        "--json", action="store_true", help="print a machine-readable report"
    )
    restart_p = sub.add_parser(
        "restart", help="restart the running local CAD Workshop Web Studio server"
    )
    restart_p.add_argument(
        "-d",
        "--background",
        action="store_true",
        help="start detached in the background and print the session link",
    )
    restart_p.add_argument(
        "--port", type=int, default=0, help="override port (defaults to prior port or auto)"
    )
    restart_p.add_argument(
        "--project", help="override Design startup project name"
    )
    restart_p.add_argument(
        "--model", help="override Ollama chat model"
    )
    restart_p.add_argument(
        "--no-open",
        action="store_true",
        help="print the session link without opening a browser",
    )
    restart_p.add_argument(
        "--json", action="store_true", help="print JSON startup metadata (use with --background)"
    )
    doctor = sub.add_parser(
        "doctor", help="verify the runtime and rebuild a temporary CAD sample"
    )
    doctor.add_argument("--profile", action="append", default=[], choices=apps.PROFILES)
    doctor.add_argument(
        "--refresh-machine",
        action="store_true",
        help="also update the private machine capability store",
    )
    doctor.add_argument(
        "--json", action="store_true", help="print a machine-readable report"
    )
    native = sub.add_parser(
        "apps", help="preview optional native applications and install on request"
    )
    native.add_argument("profiles", nargs="+", choices=apps.PROFILES)
    native.add_argument(
        "--install", action="store_true", help="run missing application installs"
    )
    example = sub.add_parser("example", help="generate sample designs under out/")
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
    for action in ("build", "validate"):
        task = sub.add_parser(action, help=f"{action} a local design")
        task.add_argument("name")
        task.add_argument("--json", action="store_true")
        if action == "build":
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
    new = sub.add_parser("new", help="start a local project brief and parameter file")
    new.add_argument("kind", choices=core.TEMPLATES)
    new.add_argument("name")
    new.add_argument("--family", choices=FAMILIES, help="woodworking design family")
    new.add_argument(
        "--units", choices=("in", "mm"), help="plan or building units (default in)"
    )
    new.add_argument(
        "--from-plan", help="copy a local plan into a new building project"
    )
    cli.register(sub, new)
    args = parser.parse_args()
    if args.command in ("assembly", "inspect", "live", "components"):
        return review.models(args)
    if args.command == "mcp":
        return server.run(args)
    if args.command in ("revisions", "review", "compare"):
        return review.run(args)
    if args.command in ("update", "rollback", "recover"):
        return release.run(args)
    if args.command == "workspace":
        return workspace.run(args)
    if args.command == "backup":
        print(backup.backup(core.data_root(), args.name, args.references))
        return 0
    if args.command == "restore":
        print(backup.restore(core.data_root(), args.archive))
        return 0
    if args.command == "sync":
        return sync.run(args)
    if args.command == "machine":
        return machine.run(args)
    if args.command == "settings":
        return _run_settings(args)
    if args.command == "jobs" and args.action == "cloud":
        return jobs.run(args)
    config = machine.load()
    machine.apply(config)
    if args.command == "status":
        from . import capabilities
        from .app import assistant
        from .app import projects as app_projects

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
        return app.run(args)
    if args.command == "stop":
        return app.stop_command(args)
    if args.command == "restart":
        return app.restart_command(args)
    if args.command == "example":
        if args.kind == "manufacturing":
            if args.study or args.native:
                parser.error("--study and --native are only for example simulation")
            return manufacturing.run(args)
        if args.process:
            parser.error("--process is only for example manufacturing")
        if args.kind == "assembly":
            if args.study or args.native:
                parser.error("--study and --native are only for example simulation")
            from .review import native_assembly

            return native_assembly.example(args.json)
        if args.kind == "catalog":
            if args.study or args.native:
                parser.error("--study and --native are only for example simulation")
            return catalog.run(args)
        if args.kind == "electronics":
            if args.study or args.native:
                parser.error("--study and --native are only for example simulation")
            return electronics.run(args)
    if args.command == "simulate" or (
        args.command == "example" and args.kind == "simulation"
    ):
        return simulation.run(args)
    if args.command == "example" and (args.study or args.native or args.json):
        parser.error(
            "--study and --native require example simulation. --json requires example assembly, simulation, manufacturing, catalog or electronics."
        )
    if args.command in ("freecad", "bim-check"):
        return native_bim.run(args)
    if args.command in addons:
        return addons[args.command].run(args)
    if args.command == "fleet":
        return fleet.run(args, config)
    if args.command == "doctor":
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
        apps.provision(args.profiles, args.install)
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
            print(capture.example())
        elif args.kind == "workshop":
            from .desk import showcase

            print(showcase())
        elif args.kind == "shed":
            print(core.example())
        elif args.kind == "building":
            from .buildings.workflow import example

            print(example())
        else:
            from .plans.workflow import example

            print(example())
    elif args.command == "new":
        if (
            args.kind in ("plan", "building")
            and not args.from_plan
            and args.units is None
        ):
            args.units = config["units"]
        print(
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
    elif args.command in ("build", "validate", "print", "measure", "calibrate"):
        folder = core.project(args.name)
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
                print(json.dumps({"directory": str(dest), **report}, indent=2))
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
                print(dest)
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
                        {"directory": str(dest), **report, "access": access}, indent=2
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
                print(dest)
        elif kind in ("custom", "cabinet", "profile", "wood"):
            engine = core.workflow(kind)
            if args.command == "print" and kind in ("custom", "profile"):
                engine.handoff(folder, args.open)
                return 0
            if args.command == "build":
                if any(
                    value is not None
                    for value in (args.profile, args.scale, args.paper)
                ):
                    parser.error(
                        "Set project options in design.toml for this project kind"
                    )
                dest, report = engine.build(folder)
            elif args.command == "validate":
                dest, report = engine.validate(folder)
            else:
                parser.error("This command requires a compatible part project")
            if args.json:
                print(json.dumps({"directory": str(dest), **report}, indent=2))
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
                print(dest)
        elif kind == "part":
            if args.command == "build" and args.profile is None:
                args.profile = config["printer"]
            if args.command == "build" and (
                args.paper is not None or args.scale is not None
            ):
                parser.error("--paper and --scale apply only to plans and buildings")
            return cli.run(args) or 0
        else:
            parser.error("Unsupported project kind")
    else:
        return cli.run(args) or 0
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
