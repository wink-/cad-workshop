"""Advisory routing only. Execution never switches providers on failure."""

from .. import capabilities
from ..capabilities import station
from ..parts.catalog import require
from . import ledger, ollama


def providers():
    from . import gemini

    info = gemini.info()
    return [
        {"id": "measurements", "detected": True, "mode": "Local measurements only"},
        {
            "id": "codex",
            "detected": bool(station.executable("codex")),
            "mode": "Manual file exchange",
        },
        {
            "id": "ollama",
            "detected": bool(station.executable("ollama")),
            "mode": "Confirmed localhost only",
        },
        {
            "id": "gemini-api",
            "detected": info["detected"],
            "mode": "Pinned · experimental drawing only"
            if info["pinned"]
            else "Unavailable · requires pinned CLI",
        },
    ]


def plan(*, drawing, provider=None, model=None, ram_mib=None, vram_mib=None):
    from . import gemini

    require(
        provider in (None, "measurements", "ollama", "gemini"),
        "Unsupported review provider.",
    )
    require(
        provider in (None, "ollama")
        or not any(x is not None for x in (model, ram_mib, vram_mib)),
        "Model and memory options apply only to Ollama.",
    )
    machine = capabilities.overview(
        task="inference", ram_mib=ram_mib, vram_mib=vram_mib
    )
    memory = machine["recommend"]
    inventory = machine["inventory"]
    status = machine["capabilities"]["store"]
    reasons = {"ollama": [], "gemini": [], "measurements": []}
    local = reasons["ollama"]
    if not inventory["software"]["ollama"]["installed"]:
        local.append("Ollama not found.")
    if status != "current":
        local.append("Refresh the machine inventory first.")
    if memory["status"] == "wait" or not memory["max_jobs"]:
        local.append("Wait for free resources.")
    live = machine["resources"]
    if (
        not ram_mib
        or live["ram_available_mib"] is None
        or (vram_mib and live["gpu_free_mib"] is None)
    ):
        local.append("Supply a model RAM estimate and verify available memory.")
    model_sha = None
    try:
        model_sha = ollama.manifest(model)
    except (ValueError, OSError):
        local.append("Choose an installed local library model and tag.")
    if not drawing:
        reasons["gemini"].append("Private measurements cannot use a cloud provider.")
    else:
        reasons["measurements"].append(
            "The drawing requires an independent visual reading."
        )
    info = gemini.info()
    if not info["pinned"]:
        reasons["gemini"].append("The pinned gemini-api binary is unavailable.")
    budget = ledger.usage()["gemini"]
    if budget["remaining_micro_usd"] < gemini.MAX_COST_MICRO_USD:
        reasons["gemini"].append("Insufficient Gemini allowance.")
    # A plan may recommend a cloud trial. Only an explicit command can make one.
    selected = provider or next(
        (p for p in ("ollama", "measurements", "gemini") if not reasons[p]), "manual"
    )
    return {
        "task": "drawing" if drawing else "revision",
        "selected": selected,
        "blocked": bool(reasons.get(selected)),
        "reasons": reasons,
        "store": status,
        "inference": memory,
        "model_sha256": model_sha,
        "gemini_model": info["model"],
        "reserve_micro_usd": gemini.MAX_COST_MICRO_USD if selected == "gemini" else 0,
        "remaining_gemini_micro_usd": budget["remaining_micro_usd"],
        "submitted": False,
        "next_step": {
            "ollama": "Confirm a trusted local-only service before a single review.",
            "manual": "Use cad ai drawings pack for a separate participant.",
            "gemini": "Inspect the offline request and authorize only the synthetic drawing.",
            "measurements": "Compare current measurements locally or prepare a private review.",
        }[selected],
    }
