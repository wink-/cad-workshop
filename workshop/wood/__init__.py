"""Regenerate the whole wood job from the same machined stock and hardware list."""

import csv
import io

from .. import revisions
from ..parts.catalog import require
from . import furniture, joints, params
from .types import Job

FAMILIES = furniture.FAMILIES + joints.FAMILIES
FILES = (
    "design.toml",
    "model.step",
    "review.svg",
    "model.html",
    "assembly.pdf",
    "assembly.html",
    "machining.dxf",
    "panels.csv",
    "cut-list.csv",
    "operations.csv",
    "hardware.csv",
)
OPTIONAL_FILES = ("assembly.html",)


def engine(family):
    require(
        isinstance(family, str) and family in FAMILIES,
        "Select a family from " + ", ".join(FAMILIES),
    )
    return joints if family in joints.FAMILIES else furniture


def starter(name, family="workbench", units="mm"):
    return engine(family).starter(name, family, units)


def parse(data) -> Job:
    data = params.normalize(data)
    job = engine(data.get("family")).parse(data)
    ids = {p.id for p in job.pieces}
    require(
        len(ids) == len(job.pieces) and 0 < len(ids) <= 500,
        "Expected 1 to 500 unique stock pieces",
    )
    for group in (job.hardware, job.operations):
        require(
            len({o.id for o in group}) == len(group)
            and all(o.piece in ids for o in group),
            "Duplicate feature or missing piece",
        )
    from . import solids

    web_issues = solids.check_fastener_web(job)
    require(not web_issues, "; ".join(web_issues))
    if "requirements" in data:
        from . import requirements

        requirements.verify(job, data)
    if job.appearance:
        from .appearance import check_targets

        check_targets(job.pieces, job.appearance)
    return job


def table(header, rows):
    f = io.StringIO()
    writer = csv.writer(f, lineterminator="\n")
    writer.writerow(header.split())
    for row in rows:
        writer.writerow(
            format(n, ".5f").rstrip("0").rstrip(".") if type(n) == float else n
            for n in row
        )
    return f.getvalue().encode("utf8")


def _hardware_table(hardware, *, lengths):
    header = "id kind piece x_mm y_mm z_mm unit_cost"
    joined = any(h.mate for h in hardware)
    if lengths:
        header += " length_mm"
    if joined:
        header += " mate face diameter_mm basis"
    rows = []
    for h in hardware:
        row = (h.id, h.kind, h.piece, *h.at, h.unit_cost)
        if lengths:
            row += (h.length_mm,)
        if joined:
            row += (h.mate, h.face, h.diameter_mm, h.basis)
        rows.append(row)
    return table(header, rows)


def tables(job):
    sheets = []
    boards = []
    for p in job.pieces:
        x, y, z = (p.size[i] for i in p.axes)
        if p.stock == "sheet":
            sheets.append(
                (p.id, p.material, z, x, y, p.grain, *p.origin, *p.size, p.role)
            )
        else:
            boards.append(
                (p.id, p.material, y, z, x, x, 0, 0, p.role, *p.origin, *p.size)
            )
    return {
        "panels.csv": table(
            "id material thickness_mm width_mm height_mm grain x_mm y_mm z_mm span_x_mm span_y_mm span_z_mm role",
            sheets,
        ),
        "cut-list.csv": table(
            "id material face_mm depth_mm long_mm short_mm start_deg end_deg role x_mm y_mm z_mm span_x_mm span_y_mm span_z_mm",
            boards,
        ),
        "hardware.csv": _hardware_table(
            job.hardware, lengths=any(h.length_mm is not None for h in job.hardware)
        ),
        "operations.csv": table(
            "id piece face kind u_mm v_mm diameter_mm span_u_mm span_v_mm depth_mm",
            [
                (
                    o.id,
                    o.piece,
                    o.face,
                    o.kind,
                    *o.uv,
                    *((o.size[0], "", "") if len(o.size) == 1 else ("", *o.size)),
                    o.depth,
                )
                for o in job.operations
            ],
        ),
    }


def inputs(folder, paper, scale):
    raw, d = revisions.source(folder)
    d = params.normalize(d)
    return raw, parse(d), d


def draw(folder, job, d):
    from . import drawing, instructions, instructions_html, solids
    from .sheet import sheet

    for name, blob in tables(job).items():
        (folder / name).write_bytes(blob)
    solids.write(folder, job, d)
    drawing.write(folder / "machining.dxf", job)
    instructions.write(folder / "assembly.pdf", job, d)
    instructions_html.write(folder / "assembly.html", job, d)
    (folder / "review.svg").write_bytes(sheet(job, d))


def _mobility_report(job, d, net_wood_mm3):
    casters = job.casters
    if not casters:
        return None
    mounted_h = casters["mounted_height_mm"]
    wood_h = d["height_mm"]
    max_wood_z = max(p.origin[2] + p.size[2] for p in job.pieces)
    finished_elevation_mm = round(wood_h + mounted_h, 3)
    max_floor_elevation_mm = round(max_wood_z + mounted_h, 3)
    caster_hw = [h for h in job.hardware if h.kind == "caster"]
    vols = [p.size[0] * p.size[1] * p.size[2] for p in job.pieces]
    total_vol = sum(vols)
    wood_mass_kg = round(net_wood_mm3 * 1e-9 * 550.0, 3)
    cg_x = sum(v * (p.origin[0] + p.size[0] / 2) for p, v in zip(job.pieces, vols)) / total_vol
    cg_y = sum(v * (p.origin[1] + p.size[1] / 2) for p, v in zip(job.pieces, vols)) / total_vol
    cg_z_wood = (
        sum(v * (p.origin[2] + p.size[2] / 2) for p, v in zip(job.pieces, vols))
        / total_vol
    )
    payload_kg = casters["payload_kg"]
    total_mass_kg = wood_mass_kg + payload_kg
    cg_x = (wood_mass_kg * cg_x + payload_kg * (d["width_mm"] / 2)) / total_mass_kg
    cg_y = (wood_mass_kg * cg_y + payload_kg * (d["depth_mm"] / 2)) / total_mass_kg
    cg_z_floor = (
        mounted_h
        + (wood_mass_kg * cg_z_wood + payload_kg * casters["payload_cg_z_mm"])
        / total_mass_kg
    )
    xs = [h.at[0] for h in caster_hw]
    ys = [h.at[1] for h in caster_hw]
    swivel_inset = max(casters["plate_mm"]) * 0.5
    x_lo, x_hi = min(xs) + swivel_inset, max(xs) - swivel_inset
    y_lo, y_hi = min(ys) + swivel_inset, max(ys) - swivel_inset
    dx = max(0.0, min(cg_x - x_lo, x_hi - cg_x))
    dy = max(0.0, min(cg_y - y_lo, y_hi - cg_y))
    d_eff = min(dx, dy)
    h_tip = max(finished_elevation_mm, max_floor_elevation_mm)
    f_horiz_kgf = round(total_mass_kg * d_eff / h_tip, 2)
    f_horiz_n = round(f_horiz_kgf * 9.80665, 1)
    wing_tip_loads = []
    by_id = {p.id: p for p in job.pieces}
    for w in job.wings:
        wp = by_id[w.piece]
        wx0, wy0, _ = wp.origin
        wx1, wy1 = wx0 + wp.size[0], wy0 + wp.size[1]
        if wx0 < x_lo:
            wing_tip_loads.append(total_mass_kg * max(0.0, cg_x - x_lo) / (x_lo - wx0))
        if wx1 > x_hi:
            wing_tip_loads.append(total_mass_kg * max(0.0, x_hi - cg_x) / (wx1 - x_hi))
        if wy0 < y_lo:
            wing_tip_loads.append(total_mass_kg * max(0.0, cg_y - y_lo) / (y_lo - wy0))
        if wy1 > y_hi:
            wing_tip_loads.append(total_mass_kg * max(0.0, y_hi - cg_y) / (wy1 - y_hi))
    screening = {
        "estimated_wood_mass_kg": wood_mass_kg,
        "payload_kg": payload_kg,
        "total_mass_kg": round(total_mass_kg, 3),
        "center_of_gravity_floor_mm": [
            round(cg_x, 2),
            round(cg_y, 2),
            round(cg_z_floor, 2),
        ],
        "swivel_trail_inset_mm": round(swivel_inset, 2),
        "effective_half_track_mm": round(d_eff, 2),
        "tipping_horizontal_force_kgf": f_horiz_kgf,
        "tipping_horizontal_force_n": f_horiz_n,
        "disclaimer": (
            "Analytical screening estimate only. Assumes rigid joints, level floor, locked wheels, "
            "550 kg/m3 wood density and worst-case swivel trail. Verify stability, brake hold and "
            "caster load capacity physically before use."
        ),
    }
    if wing_tip_loads:
        screening["wing_edge_vertical_tip_load_kg"] = round(min(wing_tip_loads), 2)
    return {
        "caster_count": casters["count"],
        "mounted_height_mm": mounted_h,
        "plate_mm": casters["plate_mm"],
        "load_rating_kg": casters["load_rating_kg"],
        "rated_total_capacity_kg": round(casters["count"] * casters["load_rating_kg"], 2),
        "finished_elevation_mm": finished_elevation_mm,
        "max_floor_elevation_mm": max_floor_elevation_mm,
        "static_tipping_screening": screening,
    }


def report(folder, job, d):
    from . import drawing, instructions, instructions_html, solids
    from .sheet import sheet

    for name, blob in tables(job).items():
        actual = (folder / name).read_bytes()
        if (
            name == "hardware.csv"
            and actual != blob
            and not job.connections
            and not isinstance(d.get("hardware", {}).get("slide_length_mm"), list)
        ):
            # Saved single-length revisions predate the optional length column.
            blob = _hardware_table(job.hardware, lengths=False)
        require(actual == blob, f"Incorrect schedule {name}")
    actual = (folder / "review.svg").read_bytes()
    if actual != sheet(job, d):
        # Old revisions colored all boards as frame stock, even on slatted shelves.
        # Reproduce the complete historical drawing. The recorded hash still applies.
        require(
            job.appearance and not d.get("requirements")
            and not {"parts", "materials"}.intersection(job.appearance)
            and actual == sheet(job, d, legacy_palette=True),
            "Incorrect review drawing",
        )
    checks = solids.verify(folder / "model.step", job, d)
    checks.update(drawing.verify(folder / "machining.dxf", job))
    checks.update(instructions.verify(folder / "assembly.pdf", job, d))
    checks.update(instructions_html.verify(folder / "assembly.html", job, d))
    if job.connections:
        checks.update(connected_faces=len(job.connections),
                      connection_stations=sum(r["count"] for r in job.connections))
    result = dict(
        kind="wood",
        family=d["family"],
        size_mm=[d[k + "_mm"] for k in ("width", "depth", "height")],
        pieces=len(job.pieces),
        panels=sum(p.stock == "sheet" for p in job.pieces),
        boards=sum(p.stock == "board" for p in job.pieces),
        operations=len(job.operations),
        hardware_count=len(job.hardware),
        currency=d["currency"],
        steps=job.steps,
        checks=checks,
        status="Concept. Check measured stock, hardware patterns, joints, tip restraint and load capacity.",
    )
    mobility = _mobility_report(job, d, checks["net_wood_mm3"])
    if mobility is not None:
        result["mobility"] = mobility
    return result


def build(folder, *, out=None):
    from . import requirements

    def checked_inputs(project, paper, scale):
        raw, job, data = inputs(project, paper, scale)
        requirements.check_history(project, data)
        return raw, job, data

    return revisions.publish(
        folder, "wood", checked_inputs, draw, report, FILES, None, None, out
    )


def validate(folder):
    return revisions.validate(folder, "wood", inputs, report, FILES)
