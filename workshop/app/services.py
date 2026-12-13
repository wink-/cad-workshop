"""Adapters for existing checked workflows. No user-controlled command lines."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import catalog, cutting, fleet, manufacturing, simulation
from ..catalog import ledger, planner, project, report
from ..parts.catalog import require
from ..review import records


def independent_review(project, *, demo):
    """Project only the local display fields. Stale observations stay out of the UI."""
    from .. import intelligence

    try:
        data = intelligence.dashboard(project, demo=demo)
        review = data["review"]
        state = review["state"]
        if state not in ("missing", "stale", "current", "unavailable"):
            raise ValueError("Unknown review state.")
        result = {
            "providers": [
                {"id": p["id"], "mode": p["mode"], "detected": p["detected"] is True}
                for p in data["providers"]
            ],
            "review": {
                "state": state,
                "attempts": review["attempts"],
                "disagreements": [],
                "reports": [],
            },
        }
        if state == "current":
            result["review"]["disagreements"] = review["disagreements"]
            result["review"]["single_build"] = review.get("single_build") is True
            result["review"]["targets"] = review.get("targets", {})
            fields = ("field", "observed_mm", "finding", "evidence")
            for report in review["reports"]:
                result["review"]["reports"].append(
                    {
                        "provider": report["provider"],
                        "observations": [
                            {k: row[k] for k in fields}
                            for row in report["observations"]
                        ],
                    }
                )
        return result
    except (OSError, ValueError, TypeError, KeyError):
        raise ValueError(
            "Could not read the local review. Check the project."
        ) from None


def inventory(home, demo):
    refs = catalog.records.builtin()
    if demo:
        return report.example(refs)[0]
    return ledger.load(home / ".cad/catalog.sqlite3", refs)


def materials(state):
    return {
        "summary": catalog.summary(state),
        "items": list(state.items.values()),
        "lots": state.in_stock(),
        "prices": state.prices,
    }


def estimate(folder, state, currency):
    request = project.demand_for(folder, state.items)
    result = planner.plan(
        state.items,
        request.pop("lines"),
        state.in_stock(),
        state.prices,
        currency=currency,
    )
    result["warnings"] = request.pop("warnings") + result["warnings"]
    return {**request, **result}


def cut(folder):
    src = folder / "src"
    for path in (src, src / "cutting.toml"):
        if path.exists() or path.is_symlink() or path.is_junction():
            records.regular(path, path == src)
    cutting.build(folder)
    path, result = cutting.validate(folder)
    return dict(
        revision=path.name,
        **{
            k: v
            for k, v in result.items()
            if k
            in (
                "estimated_cost",
                "currency",
                "stock_count",
                "utilization_percent",
                "costs",
            )
        },
    )


def workflow(area):
    require(area in ("simulation", "manufacturing"), "Unknown workflow.")
    return simulation if area == "simulation" else manufacturing


def compatible(folder, area):
    engine = workflow(area)
    keys = simulation.STUDIES if engine is simulation else manufacturing.PROCESSES
    result = []
    for key in keys:
        try:
            engine.compatible(folder, key)
            result.append(key)
        except ValueError:
            pass
    return result


def settings(folder, area, key):
    engine = workflow(area)
    engine.compatible(folder, key)
    root = folder / "src"
    for directory in [root] if area == "simulation" else [root, root / area]:
        if directory.exists() or directory.is_symlink() or directory.is_junction():
            records.regular(directory, True)
    path = directory / (key + ".toml")
    if not path.exists() and not path.is_symlink():
        return {"ready": False, "text": engine.template(key).read_text(encoding="utf8")}
    raw = records.regular(path).read_bytes()
    return {"ready": True, "text": raw.decode("utf-8-sig"), "sha": records.sha(raw)}


def process(folder, request):
    area, key, action = request["area"], request["key"], request["action"]
    engine = workflow(area)
    current = settings(folder, area, key)
    if action == "settings":
        return current
    if action == "init":
        engine.project_run(folder, key, init=True)
        return settings(folder, area, key)
    require(
        current["ready"] and current["sha"] == request.get("settings"),
        "Review the current settings before running.",
    )
    require(action in ("run", "check", "package"), "Unknown workflow action.")
    require(
        action != "package" or area == "manufacturing", "Select a manufacturing job."
    )
    opts = {"pack": action != "check"} if engine is manufacturing else {}
    if action == "run":
        engine.project_run(folder, key, **opts)
    result = engine.project_run(folder, key, check=True, **opts)
    path = Path(result.pop("file")).parent
    result.pop("archive", None)
    if action == "package":
        data = records.regular(path / "package.zip").read_bytes()
        require(
            records.sha(data) == result["archive_sha256"] == request.get("archive"),
            "Package changed. Recheck this job.",
        )
        return data
    return {"result": result, "folder": path.name}


def compare_reports(items):
    require(
        isinstance(items, list) and 2 <= len(items) <= 25,
        "Choose 2 to 25 station reports.",
    )
    with TemporaryDirectory() as tmp:
        paths = []
        for i, data in enumerate(items):
            path = Path(tmp) / f"station-{i + 1}.json"
            path.write_text(json.dumps(data, allow_nan=False), encoding="utf8")
            paths.append(path)
        return fleet.compare(paths)
