"""Compare portable acceptance measurements without copying private doctor details."""

import hashlib
import json
import platform
import re
from datetime import datetime, timezone
from pathlib import Path

from . import apps, core, freecad

IDENTITY = ("release", "engine_sha256", "lock_sha256", "python", "measurements")


def fingerprint():
    # Include actual source bytes for both Git and ZIP deployments. Normalize EOLs.
    paths = {
        apps.ROOT / f
        for f in (".python-version", "pyproject.toml", "cad", "cad.cmd", "AGENTS.md")
    }
    for directory in (
        "workshop",
        ".agents/skills",
        "integrations",
        "setup",
        "examples",
        "templates",
        "library",
        "profiles/print",
    ):
        paths.update(
            p
            for p in (apps.ROOT / directory).rglob("*")
            if p.is_file()
            and p.suffix.lower()
            in {".py", ".toml", ".json", ".csv", ".html", ".css", ".js", ".sh", ".ps1", ".md"}
        )
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.as_posix()):
        digest.update(path.relative_to(apps.ROOT).as_posix().encode() + b"\0")
        digest.update(
            hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest()
        )
    return digest.hexdigest()


def check(config):
    local = core.doctor(config["required"], config["printer"])
    # Allowlist just the status and check name. Details contain local paths and device names.
    checks = {row["check"]: row["status"] for row in local["checks"]}
    missing = {
        k: [tool for tool in tools if checks[tool] != "ok"]
        for k, tools in apps.PROFILES.items()
    }
    return dict(
        schema=1,
        checked_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        system=platform.system() + "-" + platform.machine(),
        python=platform.python_version(),
        release=core.read_toml(apps.ROOT / "pyproject.toml")["project"]["version"],
        engine_sha256=fingerprint(),
        lock_sha256=hashlib.sha256(
            (apps.ROOT / "uv.lock").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest(),
        required=config["required"],
        freecad=local.get("freecad"),
        missing_tools=missing,
        checks=checks,
        ok=local["ok"],
        measurements=local["measurements"],
    )


def read(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if (
        not isinstance(data, dict)
        or data.get("schema") != 1
        or type(data.get("ok")) is not bool
        or not all(data.get(k) for k in (*IDENTITY[:-1], "system", "checks"))
        or not isinstance(data.get("measurements"), dict)
        or not isinstance(data["checks"], dict)
        or not all(
            re.fullmatch("[0-9a-f]{64}", str(data[k]))
            for k in ("engine_sha256", "lock_sha256")
        )
    ):
        raise ValueError(f"Invalid fleet report in {path.name}")
    return data


def compare(paths):
    if len(paths) < 2:
        raise ValueError("Supply at least two fleet reports")
    reports = list(map(read, paths))
    differences = [
        k for k in IDENTITY if any(row[k] != reports[0][k] for row in reports[1:])
    ]
    failed = [
        i
        for i, r in enumerate(reports, 1)
        if not r["ok"]
        or "fail" in r["checks"].values()
        or (
            set(r.get("required", [])) & {"bim", "workstation"}
            and (
                r["checks"].get("freecad") != "ok"
                or not freecad.accepts(r.get("freecad"))
            )
        )
        or not r["measurements"]
        or any(
            r["checks"].get(k) != "ok"
            for k in (
                "CAD round trip",
                "dependency lock",
                "environment",
                "system",
                "python",
                "printer profile",
            )
        )
    ]
    return dict(
        ok=not differences and not failed,
        systems=[r["system"] for r in reports],
        differences=differences,
        failed_reports=failed,
    )


def register(sub):
    parser = sub.add_parser(
        "fleet", help="qualify a computer or compare private, portable reports"
    )
    tasks = parser.add_subparsers(dest="action", required=True)
    inspect = tasks.add_parser(
        "check", help="rebuild the reference jobs and check this machine"
    )
    inspect.add_argument(
        "--save", metavar="NAME", help="write a new .cad/reports/NAME.json"
    )
    match = tasks.add_parser("compare", help="compare two or more fleet reports")
    match.add_argument("reports", type=Path, nargs="+")
    for p in (inspect, match):
        p.add_argument("--json", action="store_true")


def run(args, config):
    if args.action == "compare":
        report = compare(args.reports)
        if not args.json:
            print("Systems:", ", ".join(report["systems"]))
            print("Differences:", ", ".join(report["differences"]) or "none")
            if report["failed_reports"]:
                print("Failed reports (in argument order):", *report["failed_reports"])
    else:
        if args.save:
            core.valid_name(args.save)
        report = check(config)
        if args.save:
            folder = apps.ROOT / ".cad/reports"
            folder.mkdir(exist_ok=True)
            path = folder / (args.save + ".json")
            with path.open("x", encoding="utf8") as f:
                json.dump(report, f, indent=2)
                f.write("\n")
            if not args.json:
                print("Saved", path.relative_to(apps.ROOT))
        if not args.json:
            print(
                f"CAD Workshop {report['release']}  |  {report['system']}  |  Python {report['python']}"
            )
            for profile, missing in report["missing_tools"].items():
                label = "required" if profile in config["required"] else "optional"
                print(
                    f"{profile} ({label}):",
                    "missing " + ", ".join(missing) if missing else "ready",
                )
            for key, status in report["checks"].items():
                if status == "fail":
                    print("Failed:", key)
            for key, value in report["measurements"].items():
                print(f"  {key}: {value}")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            "PASS"
            if report["ok"]
            else "FAIL. Check cad doctor on the affected machine."
        )
    return 0 if report["ok"] else 1
