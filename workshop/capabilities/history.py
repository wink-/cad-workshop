"""Condense verified stock evidence into path-free measurements, retaining failures."""

import platform
from pathlib import Path

from .. import core, intent
from ..lab import stock
from ..parts.catalog import require
from ..review.records import regular
from . import store

METRICS = (
    "preview_ms",
    "iteration_ms",
    "cpu_iteration_ms",
    "iteration_change_percent",
    "peak_ram_mib",
    "peak_vram_mib",
)


def probes(db, renderer, status):
    if not status["current"] or not status["verified_at"]:
        return
    from ..lab import hardware

    tests = status["tests"]
    for backend in stock.BACKENDS:
        if backend not in tests:
            continue
        row = tests[backend]
        ok = hardware.passed(row) and hardware.passed(tests.get("CPU"))
        stamp = store.timestamp(status["verified_at"])
        store.record(
            db,
            {
                "digest": intent.digest([renderer, stamp, backend, row]),
                "signature": renderer,
                "recorded": stamp,
                "kind": "probe",
                "backend": backend,
                "ok": ok,
                "pairs": 0,
                "requested": 0,
                "preview_ms": row["preview_ms"] if ok else None,
                "iteration_ms": row["iteration_ms"] if ok else None,
                "cpu_iteration_ms": tests["CPU"]["iteration_ms"] if ok else None,
                "iteration_change_percent": None,
                "peak_ram_mib": None,
                "peak_vram_mib": None,
            },
        )


def campaign(root, report=None):
    """Only ingest an in-process replay. Never import a precomputed results.json."""
    root = Path(root).absolute()
    regular(root, True)
    require(
        not root.resolve().is_relative_to(core.ROOT.resolve()),
        "Use stock evidence outside the checkout.",
    )
    try:
        from ..lab import devices, hardware

        if report is None:
            report = devices.assess(root)
        data = intent.read(root / "campaign.json")
        require(
            intent.digest(data) == report["manifest_sha256"],
            "Campaign changed during verification.",
        )
        live = devices.inventory.discover()
        recorded = data["inventory"]
        exe = devices.executable()
        require(
            all(recorded[k] == live[k] for k in ("os", "cpu", "gpus"))
            and recorded["ram"]["total_mib"] == live["ram"]["total_mib"]
            and data.get("os_release", platform.version()) == platform.version()
            and data["blender_sha256"] == devices.binary_digest(exe)
            and data["drivers"] == devices.driver_digests(),
            "Campaign does not match this station, Blender or the workshop drivers.",
        )
        backend = report["device"]
        summary = report["summary"]
        valid = [p[backend]["metrics"] for p in report["pairs"] if p["ok"]]

        def peak(key):
            values = [row[key] for row in valid]
            if values and all(intent.number(n) for n in values):
                return round(max(values), 3)
            return None

        row = {
            "digest": report["manifest_sha256"],
            "signature": intent.digest(
                [hardware.fingerprint(live, exe), data["drivers"]]
            ),
            "recorded": store.timestamp(data["created"]),
            "kind": "campaign",
            "backend": backend,
            "ok": report["status"] == "passed",
            "pairs": report["passed_pairs"],
            "requested": report["requested_pairs"],
            "preview_ms": summary.get("preview", {}).get(backend),
            "iteration_ms": summary.get("iteration", {}).get(backend),
            "cpu_iteration_ms": summary.get("iteration", {}).get("CPU"),
            "iteration_change_percent": summary.get("iteration", {}).get(
                "paired_change_pct"
            ),
            "peak_ram_mib": peak("rss_mib"),
            "peak_vram_mib": peak("used_mib"),
        }
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError) as exc:
        raise ValueError("Malformed stock device evidence.") from exc
    summary = project(row, row["signature"])
    with store.connect(write=True) as db:
        store.record(db, row)
    return summary


def project(row, renderer):
    require(
        row["backend"] in stock.BACKENDS
        and row["kind"] in ("probe", "campaign")
        and type(row["pairs"]) is int
        and type(row["requested"]) is int
        and 0 <= row["pairs"] <= row["requested"] <= 32
        and row["ok"] in (0, 1)
        and (
            row["kind"] != "campaign"
            or not row["ok"]
            or (
                row["pairs"] == row["requested"] > 0
                and intent.number(row["iteration_change_percent"])
            )
        )
        and all(row[k] is None or intent.number(row[k]) for k in METRICS),
        "Invalid performance record.",
    )
    return {
        "current": bool(renderer) and row["signature"] == renderer,
        "recorded_at": store.timestamp(row["recorded"]),
        "ok": row["ok"] == 1,
        **{
            key: row[key] for key in ("kind", "backend", "pairs", "requested", *METRICS)
        },
    }


def recent(db, renderer):
    if db is None:
        return []
    from ..lab import devices

    key = intent.digest([renderer, devices.driver_digests()]) if renderer else None
    return [
        project(row, key if row["kind"] == "campaign" else renderer)
        for row in db.execute(
            "SELECT * FROM trials ORDER BY recorded DESC, rowid DESC LIMIT 32"
        )
    ]
