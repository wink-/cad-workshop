"""Offline, replayable comparison of fixed visual tasks. No provider or project access."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..intelligence import projects, protocol
from ..parts.catalog import require
from ..review.records import regular, sha
from . import drawings, read, results, suite, write

VERSION = "vision-comparison-1"
PROVIDERS = ("codex", "gemini", "local")
TRANSPORTS = {
    "codex": ("codex-cli", "codex-agent"),
    "gemini": ("gemini-api", "gemini-web"),
    "local": ("ollama", "llama.cpp"),
}


def manifest():
    cases = {}
    for key in drawings.VARIANTS:
        item = drawings.case(key)
        cases[key] = {
            "case_sha256": protocol.digest(item),
            "prompt_sha256": sha(protocol.request(item).encode()),
            "png_sha256": sha(item["image_png"]),
        }
    return {
        "suite": VERSION,
        "cases": cases,
        "timeout_seconds": 300,
        "tolerance_mm": float(protocol.TOLERANCE),
        "attempts_per_case": 1,
    }


def pack(output):
    projects.destination(output)
    output.parent.mkdir(exist_ok=True, parents=True)
    data = manifest()
    with TemporaryDirectory(dir=output.parent) as tmp:
        ready = Path(tmp) / "ready"
        for key in drawings.VARIANTS:
            case = drawings.case(key)
            write(
                {
                    "prompt.txt": protocol.request(case),
                    "drawing.png": case["image_png"],
                },
                "participant",
                ready / key,
            )
        (ready / "manifest.json").write_text(
            json.dumps(data, indent=2) + "\n", encoding="utf8"
        )
        projects.destination(output)
        ready.rename(output)
    return data


def _validate(attempt):
    from ..intent import number

    require(
        isinstance(attempt, dict)
        and attempt.keys()
        == {
            "provider",
            "transport",
            "model",
            "variant",
            "case_sha256",
            "raw",
            "status",
            "seconds",
            "input_tokens",
            "output_tokens",
            "cost_usd",
            "peak_rss_mib",
        },
        "Unexpected trial fields.",
    )
    provider, variant = attempt["provider"], attempt["variant"]
    require(
        provider in PROVIDERS
        and variant in drawings.VARIANTS
        and attempt["transport"] in TRANSPORTS[provider],
        "Choose a supported provider, transport and sheet.",
    )
    model = attempt["model"]
    require(
        isinstance(model, str)
        and model.strip()
        and len(model) <= 120
        and model.isprintable(),
        "Supply a short printable participant model identifier.",
    )
    require(
        attempt["case_sha256"] == protocol.digest(drawings.case(variant)),
        "Drawing or prompt changed. Use the supplied case digest.",
    )
    raw, status = attempt["raw"], attempt["status"]
    require(
        isinstance(raw, str)
        and len(raw.encode()) <= 16384
        and status in ("returned", "failed", "timeout")
        and (status == "returned" or not raw),
        "Supply the original bounded answer or a failed attempt without diagnostics.",
    )
    for key in ("input_tokens", "output_tokens"):
        n = attempt[key]
        require(n is None or type(n) is int and 0 <= n <= 10**9, "Invalid token count.")
    for key in ("seconds", "cost_usd", "peak_rss_mib"):
        n = attempt[key]
        require(
            n is None or number(n) and (n >= 0 if key == "cost_usd" else n > 0),
            "Use positive measurements, nonnegative cost or null.",
        )


def _score(attempt):
    import re

    if attempt["status"] != "returned":
        return {"state": attempt["status"]}
    if (attempt["seconds"] or 0) > 300:
        return {"state": "timeout"}
    raw = attempt["raw"].strip()
    fence = re.fullmatch(
        r"\x60{3}(?:json)?\s*\n(.+?)\n\x60{3}", raw, re.DOTALL | re.IGNORECASE
    )
    try:
        response = results.decode((fence[1] if fence else raw).encode())
        score = drawings.score(response, attempt["variant"])
    except (ValueError, RecursionError):
        return {"state": "invalid"}
    return {"state": "scored", **score}


def _provider(provider, rows):
    from statistics import median

    attempts = [r["attempt"] for r in rows]
    identities = {(a["model"], a["transport"]) for a in attempts}
    require(
        len(identities) <= 1,
        "Use a single model and transport per provider per campaign.",
    )
    scored = [r["score"] for r in rows if r["score"]["state"] == "scored"]
    seconds = [
        a["seconds"]
        for a in attempts
        if a["status"] == "returned" and (a["seconds"] or 0) <= 300
    ]
    costs = [a["cost_usd"] for a in attempts]
    rss = [a["peak_rss_mib"] for a in attempts if a["peak_rss_mib"] is not None]
    n = len(drawings.VARIANTS)
    model, transport = next(iter(identities), ("Unreported", None))
    return {
        "provider": provider,
        "model": model,
        "transport": transport,
        "completed": len(scored),
        "total": n,
        "correct": sum(s["correct"] for s in scored),
        "fields": sum(len(drawings.case(v)["targets"]) for v in drawings.VARIANTS),
        "missed": sum(len(s["missed_defects"]) for s in scored),
        "false_positives": sum(len(s["false_positives"]) for s in scored),
        "unknown": sum(len(s["unknown"]) for s in scored),
        "invalid": sum(r["score"]["state"] == "invalid" for r in rows),
        "failed": sum(r["score"]["state"] in ("timeout", "failed") for r in rows),
        "missing": n - len(rows),
        "median_seconds": median(seconds)
        if len(seconds) == n and None not in seconds
        else None,
        "peak_rss_mib": max(rss, default=None),
        "rss_samples": len(rss),
        "cost_usd": sum(costs) if len(costs) == n and None not in costs else None,
        "passed": len(scored) == n and all(s["passed"] for s in scored),
    }


def _review_flags(slots, flags):
    require(
        isinstance(flags, list) and len(flags) <= 63,
        "Expected bounded citation review flags.",
    )
    seen = set()
    for flag in flags:
        require(
            isinstance(flag, dict)
            and flag.keys() == {"provider", "variant", "field", "sha256", "reason"}
            and all(
                isinstance(s, str) and s.isprintable() and s.strip() and len(s) <= 300
                for s in flag.values()
            ),
            "Invalid review flag.",
        )
        key = flag["provider"], flag["variant"]
        identity = (*key, flag["field"])
        require(
            identity not in seen
            and key in slots
            and slots[key]["sha256"] == flag["sha256"]
            and flag["field"] in slots[key]["score"].get("fields", {}),
            "Stale, duplicate or unverifiable citation review.",
        )
        seen.add(identity)
    return flags


def evaluate(entries, flags=None):
    require(
        isinstance(entries, list)
        and 1 <= len(entries) <= len(PROVIDERS) * len(drawings.VARIANTS),
        "Provide one campaign with at most one attempt per provider and drawing.",
    )
    slots = {}
    for attempt in entries:
        _validate(attempt)
        key = attempt["provider"], attempt["variant"]
        require(
            key not in slots,
            "Duplicate provider and drawing. Retain repeats in separate campaigns.",
        )
        slots[key] = {
            "attempt": attempt,
            "score": _score(attempt),
            "sha256": suite.digest(attempt),
        }
    rows = [
        slots[p, v] for p in PROVIDERS for v in drawings.VARIANTS if (p, v) in slots
    ]
    providers = [
        _provider(p, [r for r in rows if r["attempt"]["provider"] == p])
        for p in PROVIDERS
    ]
    flags = _review_flags(slots, [] if flags is None else flags)
    baseline = providers[0]
    for candidate in providers:
        provider = candidate["provider"]
        candidate["citation_flags"] = [
            f["variant"] + "/" + f["field"] for f in flags if f["provider"] == provider
        ]
        candidate["regressions"] = []
        candidate["gains"] = []
        candidate["paired_fields"] = 0
        for variant in drawings.VARIANTS:

            def fields(p):
                return slots.get((p, variant), {}).get("score", {}).get("fields", {})

            left, right = fields("codex"), fields(provider)
            for key in sorted(left.keys() & right.keys()):
                candidate["paired_fields"] += 1
                if left[key]["passed"] != right[key]["passed"]:
                    field = f"{variant}/{key}"
                    candidate[
                        "gains" if right[key]["passed"] else "regressions"
                    ].append(field)
        candidate["comparable"] = (
            baseline["completed"] == candidate["completed"] == len(drawings.VARIANTS)
        )
    status = "needs_review"
    if any(p["missing"] for p in providers):
        status = "incomplete"
    elif flags or not all(p["passed"] for p in providers):
        status = "blocked"
    notes = [
        "Synthetic readings only. No model is approved or selected by this result.",
        "Unscored sheets receive no field credit. Misses and false positives count only scored sheets.",
        "Timing includes different client overheads. Memory covers measured processes only. Unknown costs stay unset.",
        "Model identities and usage are operator records. Replay checks answers and scores, not provider authenticity.",
    ]
    for p in providers:
        if p["citation_flags"]:
            notes.append(
                p["provider"]
                + " has disputed evidence for "
                + ", ".join(p["citation_flags"])
                + ". Review citations separately from numeric scores."
            )
    data = {
        "manifest": manifest(),
        "trials": rows,
        "flags": flags,
        "summary": {"status": status, "providers": providers, "notes": notes},
    }
    report = {**data, "sha256": suite.digest(data)}
    require(
        len(suite.canonical(report)) <= results.REPORT_LIMIT - 16384,
        "Report exceeds the replay limit. Retain raw evidence outside Git.",
    )
    return report


def replay(report):
    require(
        isinstance(report, dict)
        and isinstance(report.get("trials"), list)
        and all(isinstance(row, dict) for row in report["trials"]),
        "Expected a qualification report.",
    )
    fresh = evaluate([r.get("attempt") for r in report["trials"]], report.get("flags"))
    require(
        suite.canonical(fresh) == suite.canonical(report),
        "Qualification report changed. Recheck the original evidence.",
    )
    return fresh


def attempt(
    variant,
    transport,
    model,
    case_sha256,
    *,
    raw="",
    status="returned",
    seconds=None,
    peak_rss_mib=None,
    input_tokens=None,
    output_tokens=None,
    cost_usd=None,
):
    provider = next((p for p in PROVIDERS if transport in TRANSPORTS[p]), None)
    row = dict(
        provider=provider,
        transport=transport,
        model=model,
        variant=variant,
        case_sha256=case_sha256,
        raw=raw,
        status=status,
        seconds=seconds,
        peak_rss_mib=peak_rss_mib,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
    )
    _validate(row)
    return row


def _folder(path):
    from .. import core

    require(
        not path.drive.startswith("\\\\")
        and not any(
            part.is_symlink() or part.is_junction() for part in (path, *path.parents)
        )
        and not path.resolve().is_relative_to(core.ROOT.resolve()),
        "Keep this campaign in an unlinked directory outside the checkout.",
    )
    return path


def load(folder, flags=None):
    rows = []
    root = regular(_folder(folder), True)
    slots = {f"{p}-{k}.json": (p, k) for p in PROVIDERS for k in drawings.VARIANTS}
    for path in sorted(root.iterdir()):
        require(
            path.name in slots,
            "Use a dedicated campaign directory containing only trial records.",
        )
        row = read(path, results.REPORT_LIMIT)
        _validate(row)
        require(
            slots[path.name] == (row["provider"], row["variant"]),
            "Trial does not belong to this slot.",
        )
        rows.append(row)
    return evaluate(rows, flags)


def record(folder, entry):
    """Exclusive, append-only slot. A crash must never silently enable a retry."""
    _validate(entry)
    root = _folder(folder)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    slot = regular(root, True) / f"{entry['provider']}-{entry['variant']}.json"
    with slot.open("xb") as stream:
        stream.write(suite.canonical(entry) + b"\n")
    return slot


def register(actions):
    cli = actions.add_parser(
        "qualify", help="compare live vision readings on three public drawings"
    )
    sub = cli.add_subparsers(dest="qualify_action", required=True)
    for name, description in (
        ("pack", "write three public PNGs, prompts and case digests"),
        ("record", "import a single original answer or record a failed attempt"),
        ("trial", "authorize one synthetic Codex CLI or Gemini API request"),
        ("run", "score the local records and save report.json"),
        ("verify", "replay an existing report without calling a provider"),
    ):
        p = sub.add_parser(name, help=description, allow_abbrev=False)
        p.add_argument("--json", action="store_true", help="print JSON (default)")
        if name in ("pack", "run"):
            p.add_argument(
                "--output", type=Path, required=True, metavar="NEW_DIRECTORY"
            )
        if name == "run":
            p.add_argument(
                "--review",
                type=Path,
                help="optional citation flags bound to the trial hashes",
            )
        if name in ("record", "trial", "run"):
            p.add_argument("folder", type=Path)
        if name in ("record", "trial"):
            p.add_argument("variant", choices=drawings.VARIANTS)
        if name == "record":
            p.add_argument(
                "--transport", required=True, choices=sum(TRANSPORTS.values(), ())
            )
            p.add_argument("--model", required=True)
            p.add_argument("--case-sha256", required=True)
            answer = p.add_mutually_exclusive_group(required=True)
            answer.add_argument("--response", type=Path)
            answer.add_argument("--failure", choices=("timeout", "failed"))
            for metric in (
                "seconds",
                "cost-usd",
                "peak-rss-mib",
                "input-tokens",
                "output-tokens",
            ):
                p.add_argument(
                    "--" + metric, type=int if metric.endswith("tokens") else float
                )
        if name == "trial":
            p.add_argument("--provider", choices=("codex", "gemini"), required=True)
            p.add_argument("--send-synthetic", required=True, metavar="CASE_SHA256")
        if name == "verify":
            p.add_argument("file", type=Path)


def run(args):
    name = args.qualify_action
    code = 0
    if name == "pack":
        data = pack(args.output)
    elif name in ("record", "trial"):
        if name == "record":
            raw = ""
            if args.response:
                with regular(args.response).open("rb") as stream:
                    raw = stream.read(16385).decode("utf-8-sig")
            entry = attempt(
                args.variant,
                args.transport,
                args.model,
                args.case_sha256,
                raw=raw,
                status=args.failure or "returned",
                seconds=args.seconds,
                input_tokens=args.input_tokens,
                output_tokens=args.output_tokens,
                cost_usd=args.cost_usd,
                peak_rss_mib=args.peak_rss_mib,
            )
            record(args.folder, entry)
        else:
            from ..intelligence import live

            entry = live.trial(
                args.folder, args.variant, args.provider, args.send_synthetic
            )
        # No answer key or corrections between independent attempts.
        data = {
            k: entry[k]
            for k in ("provider", "variant", "status", "case_sha256", "seconds")
        }
        code = int(entry["status"] != "returned")
    else:
        if name == "run":
            projects.destination(args.output)
            review = read(args.review, results.LIMIT) if args.review else {"flags": []}
            require(
                review.keys() == {"flags"} and isinstance(review["flags"], list),
                "Supply a review flags array.",
            )
            report = load(args.folder, review["flags"])
            write(
                {"report.json": suite.canonical(report) + b"\n"},
                "qualification",
                args.output,
            )
            code = int(report["summary"]["status"] != "needs_review")
        else:
            report = replay(read(args.file, results.REPORT_LIMIT))
        data = {"sha256": report["sha256"], **report["summary"]}
    print(json.dumps(data, indent=2, allow_nan=False))
    return code
