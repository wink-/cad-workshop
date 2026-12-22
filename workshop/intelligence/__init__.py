"""Independent observations, confirmed model requests and local preferences."""

import json
import sqlite3
from pathlib import Path

from . import projects, routing


def dashboard(project, *, demo=False):
    if demo:
        return {"providers": [], "review": projects.empty()}
    data = projects.inspect(project)
    return {
        "providers": routing.providers(),
        "review": {
            "state": data["state"],
            "attempts": data["attempts"],
            "targets": data.get("targets", {}),
            "single_build": data.get("single_build", False),
            "disagreements": data["disagreements"],
            "reports": [
                {"provider": r["provider"], "observations": r["observations"]}
                for r in data["reports"]
            ],
        },
    }


def summary(project):
    review = projects.inspect(project)
    findings = [row["finding"] for r in review["reports"] for row in r["observations"]]
    return {
        "state": review["state"],
        "attempts": review["attempts"],
        "disagreements": len(review["disagreements"]),
        "conflicts": findings.count("conflict"),
        "unknowns": findings.count("unknown"),
    }


def register(sub):
    from ..benchmark import drawings, qualification
    from . import ai_settings, board, keys

    group = sub.add_parser(
        "ai", help="inspect independent review evidence and run opt-in trials"
    )
    actions = group.add_subparsers(dest="action", required=True)
    drawings.register(actions)
    qualification.register(actions)
    keys.register(actions)
    ai_settings.register(actions)
    board.register(actions)
    for name, help_text in (
        ("providers", "inspect installed review tools offline"),
        ("plan", "preview routing for one revision or the public drawing"),
        ("prepare", "write a private offline revision review packet"),
        ("import", "validate and record an offline review"),
        (
            "review",
            "compare a project locally with measurements or confirmed local Ollama",
        ),
        ("show", "compare current reports and inspect disagreements"),
        ("usage", "show private attempt and spending totals"),
        ("budget", "set an absolute checkout lifetime ceiling in micro USD"),
        (
            "dry-run",
            "preview the fixed synthetic request using the pinned Gemini CLI offline",
        ),
        (
            "trial",
            "run one synthetic drawing trial with explicit provider authorization",
        ),
    ):
        p = actions.add_parser(name, help=help_text, allow_abbrev=False)
        p.add_argument("--json", action="store_true", help="print JSON (default)")
        if name == "dry-run":
            p.add_argument("--variant", choices=drawings.VARIANTS, default="plate-a")
        if name == "plan":
            source = p.add_mutually_exclusive_group(required=True)
            source.add_argument("--drawing", action="store_true")
            source.add_argument("--project")
            p.add_argument("--provider", choices=("measurements", "ollama", "gemini"))
        elif name in ("prepare", "import", "review", "show"):
            p.add_argument("--project", required=True)
        if name in ("prepare", "trial"):
            p.add_argument(
                "--output", type=Path, required=True, metavar="NEW_DIRECTORY"
            )
        if name == "import":
            p.add_argument("file", type=Path)
        if name == "budget":
            p.add_argument("provider", choices=("gemini",))
            p.add_argument("--limit-micro-usd", type=int, required=True)
        if name == "trial":
            p.add_argument("--provider", choices=("gemini", "ollama"), required=True)
            p.add_argument(
                "--send-synthetic",
                metavar="CASE_SHA256",
                help="authorize this exact drawing for one Gemini request",
            )
        if name == "review":
            p.add_argument(
                "--provider", choices=("measurements", "ollama"), default="measurements"
            )
        if name in ("plan", "trial", "review"):
            p.add_argument("--model", help="installed local Ollama name:tag")
            p.add_argument("--ram-mib", type=int)
            p.add_argument("--vram-mib", type=int)
        if name in ("trial", "review"):
            p.add_argument(
                "--confirm-local",
                action="store_true",
                help="confirm a trusted local-only Ollama server and authorize this request",
            )


def run(args):
    if args.action == "drawings":
        from ..benchmark import drawings

        return drawings.run(args)
    from . import workflow

    try:
        if args.action == "qualify":
            from ..benchmark import qualification

            return qualification.run(args)
        if args.action == "settings":
            from . import ai_settings

            data = ai_settings.run(args)
        elif args.action == "board":
            from . import board

            data = board.run(args)
        else:
            data = workflow.run(args)
    except sqlite3.Error as exc:
        raise ValueError(
            "Review store unavailable. Preserve the database and inspect locally."
        ) from exc
    print(json.dumps(data, indent=2, allow_nan=False))
    return int(
        data.get("blocked", False)
        or data.get("passed") is False
        or data.get("state") == "unavailable"
    )
