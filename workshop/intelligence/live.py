"""Explicit foreground participation using only fixed, published synthetic inputs."""

import os
import subprocess
from time import perf_counter

from ..benchmark import drawings, qualification, suite
from ..parts.catalog import require
from . import codex_trial, gemini, keys, ledger, protocol


def trial(folder, variant, provider, confirmation):
    require(provider in ("gemini", "codex"), "Choose a supported live transport.")
    case = drawings.case(variant)
    require(confirmation == protocol.digest(case), "Confirm the exact drawing digest.")
    cloud = provider == "gemini"
    if cloud:
        require(
            gemini.info()["pinned"],
            "Verify the Gemini client first.",
        )
        require(
            ledger.usage()["gemini"]["remaining_micro_usd"]
            >= gemini.MAX_COST_MICRO_USD,
            "Insufficient Gemini allowance.",
        )
        api_key = keys.gemini_key(os.environ)
    model = gemini.MODEL if cloud else codex_trial.MODEL
    entry = qualification.attempt(
        variant,
        "gemini-api" if cloud else "codex-cli",
        model,
        confirmation,
        status="failed",
    )
    # Reserve a unique slot before launch. A crash leaves the failure visible.
    folder = qualification._folder(folder)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    slot = folder / f"{provider}-{variant}.json"
    with slot.open("xb") as receipt:

        def update(row):
            receipt.seek(0)
            receipt.write(suite.canonical(row) + b"\n")
            receipt.truncate()
            receipt.flush()

        update(entry)
        token = None
        if cloud:
            token = ledger.reserve(
                "gemini", model, "drawing", confirmation, gemini.MAX_COST_MICRO_USD
            )
        start = perf_counter()
        try:
            if cloud:
                result = gemini.invoke(
                    case, dry_run=False, variant=variant, api_key=api_key
                )
                seconds = perf_counter() - start
                raw = suite.canonical(result["response"]).decode()
                measurements = {
                    key: result[key] for key in ("input_tokens", "output_tokens")
                }
                estimate = gemini.expected_cost_micro_usd(**measurements)
                ledger.finish(token, seconds, result, estimate)
                token = None
            else:
                result = codex_trial.invoke(variant, confirmation)
                seconds = result["seconds"]
                raw = result["raw"]
                measurements = {
                    key: result[key] for key in ("input_tokens", "output_tokens")
                }
            entry = qualification.attempt(
                variant,
                entry["transport"],
                model,
                confirmation,
                raw=raw,
                seconds=seconds or None,
                **measurements,
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OSError,
            subprocess.SubprocessError,
        ) as error:
            entry["seconds"] = (perf_counter() - start) or None
            if isinstance(error, subprocess.TimeoutExpired):
                entry["status"] = "timeout"
            if token:
                ledger.finish(token, entry["seconds"])
            update(entry)
            raise ValueError(
                "Live reading failed. Preserve the recorded slot and check the client before a new campaign."
            ) from None
        update(entry)
    return entry
