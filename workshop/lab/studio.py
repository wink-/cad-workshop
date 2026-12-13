"""One-way stock Blender handoff. The candidate never sees personal geometry."""

import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import intent
from ..benchmark import write
from ..parts.catalog import require
from ..review import model, records
from . import fixtures, score, station


def render(args):
    folder = records.project(args.name)
    rec = records.read(folder)
    spec = intent.current(folder)
    intent.checked(rec)
    intent.enforce(rec, spec)
    scene = model.live_data(rec, args.assembly, args.framing, brep=False)
    findings = scene.pop("report").get("findings", [])
    require(not findings, "Resolve assembly review findings before rendering.")
    scene["revision"] = {
        "custom": "enclosure",
        "part": "enclosure",
        "building": "shed",
    }.get(rec.kind, rec.kind)
    expected = fixtures.target(scene)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "live.json").write_text(json.dumps(scene))
        station.prepare(root, expected, "CPU", args.blender_dir)
        output = root / "result"
        state = station.trial(root, output, "blender", "CPU", None, args.blender_dir)
        require(state["exit"] == 0, "Stock Blender failed. " + state.get("error", ""))
        receipt = intent.read(output / "receipt.json")
        images = {
            v: score.image((output / (v + ".png")).read_bytes())
            for v in ("first", "warm")
        }
        result = score.evaluate(
            receipt, "blender", "CPU", expected, images, state["wall_s"]
        )
        require(
            result["ok"],
            "The checked scene failed validation. Inspect CAD naming, camera framing and units.",
        )
        result.update(
            source=rec.identity(),
            intent_sha256=intent.digest(spec),
            blend_sha256=state["source_sha256"],
        )
        require(
            records.read(folder).identity() == rec.identity()
            and intent.current(folder) == spec,
            "Design or requirements changed during render.",
        )
        dest = args.output or folder / "out" / datetime.now(UTC).strftime(
            "studio-%Y%m%d-%H%M%S-%fZ"
        )
        write(
            {
                "studio.blend": (root / "source.blend").read_bytes(),
                "hero.png": (output / "first.png").read_bytes(),
                "detail.png": (output / "warm.png").read_bytes(),
                "checks.json": result,
            },
            "studio",
            dest,
        )
    return {
        "directory": str(dest),
        "checks": result["checks"],
        "components": len(expected),
    }
