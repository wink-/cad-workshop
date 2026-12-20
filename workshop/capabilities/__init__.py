"""Read-only agent views and explicit local maintenance of station evidence."""

import sqlite3
import sys

from .. import resources
from ..lab import inventory, stock
from ..parts.catalog import require
from . import advice, history, station, store
from .advice import TASKS as TASKS

ACTIONS = (
    "inventory",
    "capabilities",
    "resources",
    "recommend",
    "benchmarks",
    "limitations",
)


def _summary(db, discovered, *, write=False, doctor=None):
    facts, caps = discovered.facts, discovered.capabilities
    signature, renderer = discovered.signature, discovered.renderer
    saved = store.station(db)
    state = "missing" if not saved else "stale"
    checked = {}
    if saved and saved["signature"] == signature:
        checked = saved["checks"]
        if saved["capabilities"] == caps and saved["inventory"] == facts:
            state = "current"
    if doctor is not None:
        checked = station.doctor_checks(doctor)
    updated = saved["updated"] if saved else None
    if write and (state != "current" or doctor is not None):
        updated = store.save(db, signature, facts, caps, checked)
        history.probes(db, renderer, discovered.status)
        state = "current"

    from .. import simulation

    studies = store.latest(db, signature, "example")
    renders = store.latest(db, renderer, "render")
    tested, failed = [], []
    for study in simulation.STUDIES:
        for method in ("core", "native"):
            key = f"{study}/{method}"
            if key in studies:
                (tested if studies[key][0] else failed).append(key)
    failures = [
        name
        for name in stock.BACKENDS
        if name in renders
        and not renders[name][0]
        and renders[name][1] > (caps["verified_at"] or "")
    ]
    checks = {
        **caps,
        "store": state,
        "updated_at": updated,
        "checked_at": store.timestamp(checked["checked_at"]) if checked else None,
        "runtime": checked.get("runtime") is True
        and all(v.get("matches_pin", True) for v in facts["software"].values()),
        "reference": checked.get("reference") is True,
        "tested_studies": tested,
        "failed_studies": failed,
        "render_failures": failures,
    }
    facts["software"]["freecad"]["version"] = station.version(checked.get("freecad"))
    rows = history.recent(db, renderer)
    return {
        "inventory": facts,
        "capabilities": checks,
        "benchmarks": {"items": rows},
        "limitations": advice.limitations(facts, checks, rows),
    }


def _snapshot(*, write=False, doctor=None):
    discovered = station.discover()
    try:
        with store.connect(write=write) as db:
            return _summary(db, discovered, write=write, doctor=doctor)
    except (
        sqlite3.Error,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        OverflowError,
    ) as exc:
        if write:
            raise ValueError(
                "Cannot update the local capability store. Preserve the file and inspect it locally."
            ) from exc
        data = _summary(None, discovered)
        data["capabilities"]["store"] = "unavailable"
        data["limitations"]["items"].append(
            "Cannot read the local store. Preserve it for inspection."
        )
        return data


def refresh(doctor=None):
    return _snapshot(write=True, doctor=doctor)["capabilities"]


def overview(*, task="render", ram_mib=None, vram_mib=None, disk_mib=None):
    require(
        task in TASKS
        and all(
            n is None or type(n) is int and 1 <= n <= 2_147_483_647
            for n in (ram_mib, vram_mib, disk_mib)
        ),
        "Choose a supported task and positive whole MiB estimates.",
    )
    data = _snapshot()
    live = resources.sample(data["inventory"])
    data["resources"] = live
    data["recommend"] = advice.recommend(
        task,
        data["inventory"],
        data["capabilities"],
        live,
        data["benchmarks"]["items"],
        ram_mib,
        vram_mib,
        disk_mib,
    )
    return data


def read(action, **kwargs):
    """Common app and MCP API. Callers cannot supply a directory or command."""
    require(
        action in ACTIONS and (action == "recommend" or not kwargs),
        "Unexpected machine request.",
    )
    if action == "resources":
        return resources.sample(inventory.discover())
    if action == "recommend":
        return overview(**kwargs)[action]
    return _snapshot()[action]


def portable():
    """Positive allowlist only. Never redact a dump of the private snapshot."""
    data = _snapshot()
    caps = data["capabilities"]
    return {
        "schema": 1,
        "reference_passed": caps["reference"],
        "runtime_checked": caps["runtime"],
        "cycles_verified": caps["verified"],
        "vulkan_preview_verified": caps["vulkan_verified"],
        "tested_studies": caps["tested_studies"],
        "synthetic_only": True,
    }


def remember_studies(studies, native, ok):
    from .. import simulation

    signature = station.discover().signature
    with store.connect(write=True) as db:
        for study in studies:
            require(study in simulation.STUDIES, "Unknown example.")
            store.event(
                db,
                signature,
                "example",
                f"{study}/{'native' if native else 'core'}",
                ok,
            )


def remember_render(renderer, device, ok):
    if renderer:
        require(device in stock.BACKENDS, "Unknown renderer.")
        with store.connect(write=True) as db:
            store.event(db, renderer, "render", device, ok)


def automatic(function, *args):
    """Optional bookkeeping must never break a successful job or hide its failure."""
    try:
        function(*args)
    except (OSError, ValueError, sqlite3.Error, TypeError, KeyError, RuntimeError):
        print(
            "Machine history was not updated. Check cad machine refresh.",
            file=sys.stderr,
        )


from . import adapt as adapt

profile = adapt.profile
