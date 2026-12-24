"""Generate an interactive model and optional offline handoff from the selected revision."""

import json
from datetime import UTC, datetime
from io import BytesIO
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory

from ..buildings import viewer
from ..parts.catalog import require
from . import assembly, records
from .delta import step_solid, step_solids


def bodies(rec, assembled=False, framing=False):
    if assembled:
        require(not framing, "Choose one representation")
        return assembly.check(rec)
    if rec.kind == "architecture":
        from ..architecture import parse, solids

        require(not framing, "No separate framing model for architecture")
        model = parse(rec.data)
        return [
            assembly.Item(p.id, solids.solid(p), p.role) for p in model.elements
        ], rec.identity()
    if rec.kind == "wood":
        from ..wood import parse, solids
        from ..wood.appearance import resolve_piece_finish

        require(not framing, "Framing requires a building project")
        # Match verified geometry by placement, independent of STEP entity order.
        job = parse(rec.data)
        op_groups = solids.features(job)
        step_list = step_solids(rec.files["model.step"])
        boxes = [s.bounding_box() for s in step_list]
        items = []
        for piece in job.pieces:
            exp_origin, exp_size = solids.expected_bounds(piece, op_groups[piece.id])
            hits = [
                i
                for i, box in enumerate(boxes)
                if dist(box.min, exp_origin) < 0.001
                and dist(box.size, exp_size) < 0.001
            ]
            require(len(hits) == 1, f"Cannot identify STEP piece {piece.id}")
            index = hits[0]
            boxes.pop(index)
            finish = resolve_piece_finish(piece, job.appearance)
            items.append(assembly.Item(piece.id, step_list.pop(index), piece.role,
                                       finish={"material": piece.material, **finish}))
        require(not step_list, "Unexpected stock in STEP assembly")
        return items, rec.identity()
    if rec.kind == "cabinet":
        require(not framing, "Framing requires a building project")
        solids = step_solids(rec.files["model.step"])
        return [
            assembly.Item(f"Solid {i}", body, "model")
            for i, body in enumerate(solids, 1)
        ], rec.identity()
    if rec.kind in ("part", "custom", "profile"):
        require(not framing, "Framing requires a building project")
        return [
            assembly.Item(rec.folder.name, step_solid(rec.files["model.step"]), "model")
        ], rec.identity()
    require(rec.kind == "building", "Use review.svg for a 2D plan")
    from ..buildings.model import parse_building
    from ..buildings.solids import solid

    b = parse_building(rec.data, rec.report["paper"], rec.report["scale"])
    return [
        assembly.Item(p.id, solid(p), p.role) for p in (b.frame if framing else b.shell)
    ], rec.identity()


def item_role(source):
    return (
        source.split(":")[0].split("-")[0]
        if source.startswith(("bearing-", "washer-", "screw:"))
        else source
    )


def mesh(item, brep=False, *, linear=0.04, angular=0.12, relative=True, decimals=6):
    from build123d import export_brep

    from ..exchange import tessellate_shape

    body = item.body
    data = {}
    if brep:
        stream = BytesIO()
        require(export_brep(body, stream), "Could not prepare native shape")
        data["brep"] = stream.getvalue().decode("ascii")
    pts, faces = tessellate_shape(body, linear, angular, relative=relative)
    bounds = body.bounding_box()
    size = " × ".join(f"{s:.2f}" for s in bounds.size)
    return dict(
        id=item.name,
        detail=f"{item.name}  /  {item.source}  ·  {size} mm",
        points=[
            [round(x, decimals), round(y, decimals), round(z, decimals)]
            for x, y, z in pts
        ],
        faces=[list(f) for f in faces],
        edges=[],
        role=item_role(item.source),
        **(getattr(item, "finish", None) or {}),
        **data,
    )


def inspection(folder, assembled):
    rec = records.read(folder)
    if rec.kind == "architecture" and not assembled:
        return {**rec.identity(), "viewer": str(rec.directory / "model.html")}
    items, report = bodies(rec, assembled)
    if rec.kind == "wood":
        from ..wood import parse, solids

        meshes = solids.viewer_meshes(
            parse(rec.data), [i.body for i in items], rec.report["size_mm"]
        )
    else:
        meshes = [mesh(i) for i in items]
    page = inspection_page(rec, items, meshes, report, assembled)
    out = folder / "out"
    dest = out / datetime.now(UTC).strftime("inspection-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as temp:
        stage = Path(temp) / "inspection"
        stage.mkdir()
        (stage / "model.html").write_text(page, encoding="utf8")
        (stage / "inspection.json").write_text(
            json.dumps(report, indent=2), encoding="utf8"
        )
        stage.rename(dest)
    return {**report, "viewer": str(dest / "model.html")}


def inspection_page(rec, items, meshes, report, assembled):
    bad = {
        name
        for f in report.get("findings", [])
        if f["code"] == "CLASH"
        for name in f["location"].split(" / ")
    }
    for item, entry in zip(items, meshes):
        if item.name in bad:
            entry["role"] = "clash"
    if len(items) > 1 and assembled:
        ordered = sorted(
            zip(items, meshes),
            key=lambda x: (
                x[0].source.startswith("screw:"),
                x[0].body.bounding_box().center().Z,
            ),
        )
        pitch = max(max(i.body.bounding_box().size) for i in items) * 0.45 / len(items)
        for n, (_, entry) in enumerate(ordered):
            entry["offset"] = [0, 0, (n - (len(items) - 1) / 2) * pitch]
    return viewer.page(
        json.dumps([meshes], separators=(",", ":")),
        rec.folder.name,
        f"{rec.directory.name}   /   {len(items)} solids"
        + ("   /   Clash in red" if bad else ""),
    )


def live_data(rec, assembled, framing, *, brep=True):
    items, report = bodies(rec, assembled, framing)
    data = {
        "schema": 1,
        "units": "mm",
        "revision": rec.directory.name,
        "report": report,
        "objects": [mesh(i, brep=brep) for i in items],
    }
    if rec.kind == "architecture":
        components = {r["id"]: r for r in rec.table("elements.csv")}
        data["levels"] = {r["id"]: float(r["z_mm"]) for r in rec.table("levels.csv")}
        for obj in data["objects"]:
            row = components[obj["id"]]
            obj.update(level=row["level"], material=row["material"])
    return data


def publish_live(folder, assembled, framing):
    data = live_data(records.read(folder), assembled, framing)
    out = folder / "out"
    target = out / "live.json"
    if target.exists():
        old = json.loads(records.regular(target).read_bytes())
        require(
            isinstance(old, dict)
            and old.get("schema") == 1
            and "objects" in old
            and "report" in old,
            "Refusing to replace an unrelated file",
        )
    with TemporaryDirectory(dir=out) as tmp:
        source = Path(tmp) / "snapshot.json"
        source.write_text(json.dumps(data, separators=(",", ":")), encoding="utf8")
        source.replace(target)
    return {**data["report"], "snapshot": str(target), "objects": len(data["objects"])}


_PALETTE = {
    "base": (64, 78, 94),
    "lid": (90, 105, 125),
    "panel": (237, 104, 39),
    "coupon": (231, 116, 44),
    "part": (104, 160, 176),
    "profile": (169, 184, 192),
    "custom": (98, 163, 173),
    "cabinet": (214, 162, 108),
    "wood": (200, 151, 98),
    "wall": (198, 218, 210),
    "gable": (182, 209, 202),
    "roof": (70, 102, 120),
    "floor": (144, 155, 158),
    "window": (83, 178, 203),
    "door": (191, 129, 85),
    "screw": (227, 125, 46),
    "washer": (120, 133, 148),
    "bearing": (150, 166, 189),
    "clash": (245, 61, 36),
    "roof-zone": (48, 92, 102),
    "floor-zone": (94, 122, 130),
    "header": (209, 110, 54),
    "king": (224, 128, 66),
    "jack": (235, 150, 89),
    "rafter": (69, 143, 140),
    "lookout": (84, 158, 156),
    "joist": (189, 138, 92),
    "rim": (166, 112, 76),
}


def _role_color(role, kind):
    base = str(role or "").split("-")[0]
    return (
        _PALETTE.get(str(role or ""))
        or _PALETTE.get(base)
        or _PALETTE.get(kind)
        or (200, 176, 144)
    )


def _glb_bodies(rec, *, assembled=False, framing=False):
    items, report = bodies(rec, assembled=assembled, framing=framing)
    bad = {
        name
        for f in report.get("findings", [])
        if f.get("code") == "CLASH"
        for name in str(f.get("location", "")).split(" / ")
    }
    payload = []
    for item in items:
        entry = mesh(item)
        role = "clash" if item.name in bad else entry["role"]
        appearance = {"color": _role_color(role, rec.kind)}
        if rec.kind == "wood" and "color" in entry and role != "clash":
            from ..wood.appearance import linear_rgb

            appearance.update(color=linear_rgb(entry["color"]), metallic=0.0,
                              roughness={"matte": .65, "satin": .42, "gloss": .23}.get(entry.get("sheen"), .55))
        payload.append(
            {
                "name": entry["id"],
                "points": entry["points"],
                "faces": entry["faces"],
                **appearance,
                "role": role,
            }
        )
    return payload


def glb_bytes(rec, *, assembled=False, framing=False):
    from .. import exchange

    return exchange.glb_bytes(_glb_bodies(rec, assembled=assembled, framing=framing))


def export_glb(rec, path=None, *, assembled=False, framing=False):
    from .. import exchange

    target = Path(path) if path is not None else rec.directory / "model.glb"
    records.regular(target.parent, True)
    require(
        not target.is_symlink() and not target.is_junction(),
        "Linked output path is not supported",
    )
    payload = _glb_bodies(rec, assembled=assembled, framing=framing)
    with TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        exchange.write_glb(payload, staged)
        staged.replace(target)
    return target
