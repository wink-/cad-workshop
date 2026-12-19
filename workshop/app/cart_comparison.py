"""Read-only, revision-bound native motion observations for the Studio viewer."""

import json
import math
import re
from pathlib import Path

from ..review import records


_MAX_BYTES = 2_000_000
_MAX_SAMPLES = 50_000
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _runs(data, stations, groups):
    """Accept a bounded set of actual observations. Studio computes agreement itself."""
    runs = data["runs"]
    if not isinstance(runs, list) or not 0 < len(runs) <= 24:
        raise ValueError
    count = 0
    seen = set()
    clean = []
    for run in runs:
        radius, first, rows = run["radius"], run["first"], run["rows"]
        if not _number(radius) or not 0 < radius <= 1000:
            raise ValueError
        if first is not None and first not in groups:
            raise ValueError
        if (radius, first) in seen or not isinstance(rows, list) or not rows:
            raise ValueError
        seen.add((radius, first))
        count += len(rows)
        if count > _MAX_SAMPLES or rows[0][0] != 0 or rows[-1][0] != (360 if first else 180):
            raise ValueError
        previous = -1
        for row in rows:
            if not isinstance(row, list) or len(row) != 3:
                raise ValueError
            angle, gap, pairs = row
            if not _number(angle) or angle <= previous or not _number(gap):
                raise ValueError
            previous = angle
            if not isinstance(pairs, list) or len(set(pairs)) != len(pairs):
                raise ValueError
            for pair in pairs:
                if not isinstance(pair, str):
                    raise ValueError
                left, right = pair.split("|")
                if left not in stations or right not in stations or left >= right:
                    raise ValueError
        clean.append({"first": first, "radius": radius, "rows": rows})
    return clean


def attach(rec, meshes):
    """Attach only after the geometry cache, so later evidence never contaminates a preview."""
    if rec.kind != "wood" or not meshes or not meshes[0].get("cartLayouts"):
        return meshes
    path = rec.folder / "out" / "solidcraft-comparison.json"
    try:
        if not path.exists():
            return meshes
        records.regular(path.parent, True)
        with records.regular(path).open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError
        data = json.loads(raw)
        detector = Path(__file__).with_name("js") / "cart-collisions.js"
        if (
            type(data["schema"]) is not int or data["schema"] != 1
            or data["revision"] != rec.directory.name
            or data["record_sha256"] != rec.digest
            or data["detector_sha256"] != records.sha(detector.read_bytes())
            or data["source_sha256"] != records.sha(rec.files["design.toml"])
            or type(data["unchecked"]) is not int or data["unchecked"] != 0
            or type(data["excluded"]) is not int or data["excluded"] != 0
        ):
            raise ValueError
        for key in ("assembly_sha256", "swivels_sha256", "engine_sha256"):
            if not _DIGEST.fullmatch(data[key]):
                raise ValueError
        stations = set(meshes[0].get("cartStations", []))
        stations.update(m["id"] for m in meshes if m.get("role") != "hardware" and "id" in m)
        groups = {m["swing"]["group"] for m in meshes if m.get("swing")}
        evidence = {"runs": _runs(data, stations, groups)}
        if "engine_version" in data:
            version = data["engine_version"]
            if not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version):
                raise ValueError
            from ..review.native_assembly import source

            if records.sha(source(rec.folder)) != data["assembly_sha256"]:
                raise ValueError
            evidence["engineVersion"] = version
    except (ValueError, TypeError, KeyError, IndexError, OSError, RecursionError, OverflowError):
        evidence = {"invalid": True}
    return [dict(meshes[0], cartComparison=evidence), *meshes[1:]]
