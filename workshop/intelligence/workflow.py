"""Keep private reviews, offline submissions and one-shot public trials distinct."""

import os
from time import monotonic

from ..benchmark import drawings, write
from ..parts.catalog import require
from . import keys, ledger, ollama, projects, protocol, routing


def _plan(args, drawing):
    return routing.plan(
        drawing=drawing,
        provider=args.provider,
        model=args.model,
        ram_mib=args.ram_mib,
        vram_mib=args.vram_mib,
    )


def _review(args):
    drawing = args.action == "trial"
    if drawing:
        projects.destination(args.output)
        case = drawings.case()
        scope, fingerprint = "drawing", protocol.digest(case)
    else:
        name = args.project
        review = projects.capture(name, check=True)
        scope, fingerprint, case = review.scope, review.fingerprint, review.case

    cost = 0
    if args.action == "import":
        provider = "manual"
        model, response = projects.submission(review, args.file)
    else:
        provider = args.provider
        require(
            (provider == "ollama") == args.confirm_local,
            "Confirm the trusted local-only Ollama service only for an Ollama request.",
        )
        if drawing:
            require(
                (provider == "gemini" and args.send_synthetic == fingerprint)
                or (provider == "ollama" and args.send_synthetic is None),
                "Only Gemini requires --send-synthetic with the current drawing digest.",
            )
        if provider == "measurements":
            require(
                not drawing
                and all(v is None for v in (args.model, args.ram_mib, args.vram_mib)),
                "Model options require Ollama.",
            )
            model, response = "checks-v1", review.comparison()
        else:
            plan = _plan(args, drawing)
            require(not plan["blocked"], " ".join(plan["reasons"][provider]))
            if provider == "gemini":
                require(drawing, "Gemini requires an authorized synthetic trial.")
                api_key = keys.gemini_key(os.environ)
                model, cost = plan["gemini_model"], plan["reserve_micro_usd"]
            else:
                model = args.model

    attempt = ledger.reserve(provider, model, scope, fingerprint, cost)
    start = monotonic()
    try:
        estimate = None
        if provider == "gemini":
            from . import gemini

            result = gemini.invoke(case, dry_run=False, api_key=api_key)
            estimate = gemini.expected_cost_micro_usd(
                result["input_tokens"], result["output_tokens"]
            )
        elif provider == "ollama":
            result = ollama.invoke(case, model, plan["model_sha256"])
        else:
            result = {"response": response}
        elapsed = round(monotonic() - start, 6)
        result["response"] = protocol.validate(case, result["response"])
        if not drawing:
            require(
                projects.capture(name).fingerprint == fingerprint,
                "Revision changed during review. Inspect a new packet.",
            )
        ledger.finish(attempt, elapsed, result, estimate)
    except Exception:
        ledger.finish(attempt, round(monotonic() - start, 6))
        raise

    if not drawing:
        return {"attempt": attempt, **projects.inspect(name)}
    # Reserve estimates are never presented as measured billing.
    entry = drawings.template() | {
        "trial": attempt,
        "models": [model],
        "track": "gemini" if provider == "gemini" else "local",
        "seconds": elapsed or None,
        "response": result["response"],
    }
    report = drawings.evaluate(entry)
    receipt = {
        "attempt": attempt,
        "case_sha256": fingerprint,
        "provider": provider,
        "reserved_micro_usd": cost,
        "estimated_micro_usd": estimate,
        "model": model,
        "input_tokens": result.get("input_tokens"),
        "output_tokens": result.get("output_tokens"),
        "passed": report["final"]["passed"],
    }
    projects.destination(args.output)
    write(
        {"submission.json": entry, "result.json": report, "receipt.json": receipt},
        "trial",
        args.output,
    )
    return receipt


def run(args):
    action = args.action
    if action == "keys":
        return keys.run(args)
    if action == "providers":
        return {
            "providers": routing.providers(),
            "credentials_checked": False,
            "submitted": False,
        }
    if action == "show":
        return projects.inspect(args.project)
    if action == "prepare":
        return projects.prepare(args.project, args.output)
    if action == "usage":
        return ledger.usage()
    if action == "budget":
        return ledger.budget(args.provider, args.limit_micro_usd)
    if action == "plan":
        if args.drawing:
            fingerprint = protocol.digest(drawings.case())
        else:
            fingerprint = projects.capture(args.project).fingerprint
        return {"case_sha256": fingerprint, **_plan(args, args.drawing)}
    if action == "dry-run":
        from . import gemini

        return gemini.invoke(
            drawings.case(args.variant), dry_run=True, variant=args.variant
        )
    return _review(args)
