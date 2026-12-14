"""Participant-side preflight of public briefs. No scoring, controls or reference files."""

import csv
import io
import json
import tomllib
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core, intent
from ..app.dimensions import change
from ..cutting.packing import Rect, ticks
from ..parts.catalog import require
from ..review import records


def constraints(key, rec, original, answer):
    """Translate the dimensional statements of the issued brief into measured constraints."""
    values = intent.measure(rec)
    rules = {}

    def target(field, value):
        rules[field] = {"target": value, "tolerance": 0.00001}

    if key == "plate":
        for axis, v in zip("xyz", [96, 60, 6]):
            target("step." + axis + "_mm", v)
        target("source.dimensions.corner_mm", 6)
        for axis, offset in (("x", 36), ("y", 18)):
            centers = [float(r[axis + "_mm"]) for r in rec.table("bores.csv")]
            name = f"bore.{axis}_offset_mm"
            values[name] = max(map(abs, centers))
            target(name, offset)
    elif key == "enclosure":
        # Compare clearance, not the footprint of the starting example.
        for field, v in {
            "wall": 2.4,
            "floor": 3,
            "post": 8,
            "boss": 9,
            "bore": 3.4,
            "port": 20,
        }.items():
            target("source.parameters." + field, v)
        for axis, board in (("x", 90), ("y", 60)):
            rules[f"board.{axis}_clearance_mm"] = {
                "terms": {f"step.{axis}_mm": 0.5, "source.parameters.wall": -1},
                "offset": -board / 2,
                "target": 2.6,
                "tolerance": 0.00001,
            }
        rules["headroom_mm"] = {
            "terms": {
                "step.z_mm": 1,
                "source.parameters.floor": -1,
                "source.parameters.post": -1,
            },
            "offset": -14,
            "target": 2,
            "tolerance": 0.00001,
        }
        for i, (axis, board) in enumerate(zip("xy", (90, 60))):
            xy = [b["xy"][i] for b in rec.report["through_bores"].values()]
            name = f"post.{axis}_pitch_mm"
            values[name] = max(xy) - min(xy)
            target(name, board - 2 * 5)
    elif key == "plan":
        start = tomllib.loads(original)
        for group, uid, field, desired in (
            ("doors", "D1", "width", 40),
            ("doors", "D1", "offset", 27),
            ("doors", "D2", "width", None),
            ("windows", "W1", "offset", None),
        ):
            if desired is None:
                desired = next(r[field] for r in start[group] if r["id"] == uid)
            target(f"feature.opening.{uid}.{field}_mm", desired * 25.4)
        target("metric.scale", start["scale"])
        target("review.unreachable", 0)
    elif key == "shed":
        for k, v in {"pitch": 5, "overhang": 12, "waste_percent": 10}.items():
            target("source.building." + k, v)
        values["declared.cuts"] = answer["cuts"]
        target("declared.cuts", len(rec.table("cut-list.csv")))
        rows = rec.table("takeoff.csv")
        require(
            set(answer["takeoff"]) == {a["material"] for a in rows},
            "Reconcile every row in the generated takeoff.",
        )
        for row in rows:
            name = row["material"]
            for i, col in enumerate(("net", "with_allowance")):
                field = f"declared.{name}.{col}"
                values[field] = answer["takeoff"][name][i]
                rules[field] = {"target": float(row[col]), "tolerance": 0.001}
    return intent.assess(values, rules)


def nesting(files, answer):
    cfg = tomllib.loads(files["cutting.toml"])
    width, height = map(ticks, cfg["sheet_size_mm"])
    margin, kerf = ticks(cfg["trim_mm"]), ticks(cfg["kerf_mm"])
    sheets = defaultdict(list)
    rows = list(csv.DictReader(io.StringIO(files["panels.csv"])))
    require(
        answer.keys() == {r["id"] for r in rows},
        "Return one placement per listed panel.",
    )
    for r in rows:
        n, x, y, rot = answer[r["id"]]
        require(
            type(n) is int
            and 1 <= n <= 99
            and type(rot) is bool
            and intent.number(x)
            and intent.number(y),
            "Check sheet IDs, coordinates and rotation flags.",
        )
        w, h = ticks(r["width_mm"]), ticks(r["height_mm"])
        if rot:
            w, h = h, w
        box = Rect(ticks(x, zero=True), ticks(y, zero=True), w, h)
        require(
            margin <= box.x <= width - margin - w
            and margin <= box.y <= height - margin - h,
            "Keep every panel within edge trim.",
        )
        require(
            r["grain"] == "none" or rot == (r["grain"] == "height"),
            "Respect each panel's grain direction.",
        )
        sheets[n].append((r["material"], box))
    values = {"sheets": len(sheets), "mixed sheets": 0, "kerf conflicts": 0}
    for panels in sheets.values():
        values["mixed sheets"] += int(len({m for m, _ in panels}) > 1)
        for i, (_, box) in enumerate(panels):
            values["kerf conflicts"] += sum(
                not box.apart(other, kerf) for _, other in panels[:i]
            )
    return intent.assess(
        values,
        {
            "sheets": len({r["material"] for r in rows}),
            "mixed sheets": 0,
            "kerf conflicts": 0,
        },
    )


def inspect(key, answer, files):
    """files is the trusted pack in memory. Only a numeric answer comes from the agent."""
    require(
        files.keys() >= {"submission.json", "BRIEF.md"}, "Missing challenge materials."
    )
    template = json.loads(files["submission.json"])
    require(
        template["suite"] == "workshop-16.1" and key in template["answers"],
        "Unknown brief.",
    )
    try:
        require(
            isinstance(answer, dict) and answer, "Supply a complete numeric answer."
        )
        if key == "audit":
            actual, approved = [
                tomllib.loads(files[n])["dimensions"]
                for n in ("audit.toml", "audit-spec.toml")
            ]
            changed = {k for k in actual if actual[k] != approved[k]}
            return intent.assess(
                {
                    "missing findings": len(changed - answer.keys()),
                    "false positives": len(answer.keys() - changed),
                    "incorrect pairs": sum(
                        answer[k] != [actual[k], approved[k]]
                        for k in changed & answer.keys()
                    ),
                },
                {"missing findings": 0, "false positives": 0, "incorrect pairs": 0},
            )
        require(
            answer.keys() == template["answers"][key].keys(),
            "Keep all required answer fields.",
        )
        if key == "cabinet":
            return nesting(files, answer)
        original = files[key + ".toml"]
        raw = original.encode()
        prefix = {
            "plate": "dimensions.",
            "enclosure": "parameters.",
            "plan": "",
            "shed": "building.",
        }[key]
        for name, v in answer.items():
            if name not in ("cuts", "takeoff"):
                require(intent.number(v) and 0 <= v <= 500, "Use bounded dimensions.")
                raw = change(raw, prefix + name, str(v))
        with TemporaryDirectory() as root:
            folder = Path(root) / key
            folder.mkdir()
            (folder / "design.toml").write_bytes(raw)
            workflow = core.workflow(records.kind_of(folder))
            dest, built = workflow.build(
                folder, *(["generic-pla"] if key == "plate" else [])
            )
            rec = records.read(folder)
            require(
                dest == rec.directory and built == rec.report,
                "Regenerated files changed during validation.",
            )
            return constraints(key, rec, original, answer)
    except (ValueError, IndexError, KeyError, TypeError, ArithmeticError) as exc:
        return {
            "ok": False,
            "checks": [],
            "corrections": [
                f"Rebuild {key} and check the supplied fields. {str(exc)[:180]}"
            ],
        }


def request(entry, files):
    blank = json.loads(files["submission.json"])
    require(
        entry.get("suite") == blank["suite"]
        and isinstance(entry.get("answers"), dict)
        and entry["answers"].keys() == blank["answers"].keys(),
        "Use the issued answer template.",
    )
    cases = {k: inspect(k, entry["answers"][k], files) for k in blank["answers"]}
    return {
        "ok": all(c["ok"] for c in cases.values()),
        "suite": entry["suite"],
        "submission": intent.digest(entry),
        "cases": cases,
    }


def revise(first, revision, files):
    """Allow one new proposal per failed task. Retain old data for unresolved tasks."""
    from copy import deepcopy

    require(
        all(first[k] == revision[k] for k in ("suite", "agent", "model"))
        and first["trial"] != revision["trial"],
        "Use the same participant and a fresh trial ID.",
    )
    for key in ("seconds", "cost_usd"):
        require(
            first[key] is None or revision[key] is None or revision[key] >= first[key],
            "Include all earlier attempts in total time and cost.",
        )
    original = request(first, files)
    output = deepcopy(revision)
    decisions = {}
    for key, before in original["cases"].items():
        if before["ok"]:
            verdict = "unchanged"
            after = before
        else:
            after = inspect(key, revision["answers"][key], files)
            verdict = "corrected" if after["ok"] else "unresolved"
        if verdict != "corrected":
            for name in ("answers", "captions"):
                output[name][key] = deepcopy(first[name][key])
        decisions[key] = {"decision": verdict, "before": before, "after": after}
    return output, {
        "first": intent.digest(first),
        "proposal": intent.digest(revision),
        "submission": intent.digest(output),
        "ok": all(t["decision"] != "unresolved" for t in decisions.values()),
        "cases": decisions,
    }
