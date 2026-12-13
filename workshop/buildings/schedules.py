"""Separate measured quantities, waste assumptions and individual conceptual cuts."""

import csv
import io
from collections import defaultdict
from .framing import stock_face
from ..plans.model import check


def csv_bytes(header, rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(header.split())
    for row in rows:
        writer.writerow(round(n, 5) if isinstance(n, float) else n for n in row)
    return stream.getvalue().encode("utf8")


def areas(b):
    exterior = interior = 0
    for r in b.runs:
        net = r.length * b.spec.wall_height - sum(
            o.width * o.height for _, _, o in r.openings
        )
        if r.side:
            exterior += net
            # End walls butt to the eave walls. Include both exposed corner returns.
            if r.axis:
                exterior += (b.span - r.length) * b.spec.wall_height
        else:
            interior += 2 * net
    return {
        "Floor deck": b.width * b.span,
        "Exterior walls": exterior,
        "Gable ends": b.span**2 * b.slope / 2,
        "Partition faces": interior,
        "Roof deck": b.roof_area,
    }


def files(b):
    s = b.spec
    cuts = []
    stock = defaultdict(float)
    parts = []
    for p in b.shell + b.frame:
        model = "framing" if p.length else "building"
        low, high = p.bounds
        parts.append(
            [model, p.id, p.group, p.role, p.opening, *low, *high, p.volume / 1e9]
        )
        if p.length:
            face = stock_face(p, s)
            stock[face, p.depth] += p.length
            cuts.append(
                [
                    p.id,
                    p.group,
                    p.opening,
                    p.role,
                    face,
                    p.depth,
                    p.length,
                    p.short or p.length,
                    p.length / 25.4,
                    p.angle_start,
                    p.angle_end,
                    "concept",
                ]
            )
    material = []

    def add(item, amount, unit, factor, us):
        material.append(
            [
                item,
                unit,
                amount,
                s.waste_percent,
                amount * (1 + s.waste_percent / 100),
                us,
                amount * factor,
            ]
        )

    for kind, area in areas(b).items():
        add(kind, area / 1e6, "m2", 1 / 0.3048**2, "ft2")
    for (face, depth), total in sorted(stock.items()):
        add(f"Timber {face:g} x {depth:g} mm", total / 1000, "m", 1 / 0.3048, "ft")
    return {
        "components.csv": csv_bytes(
            "assembly id host role opening x_min_mm y_min_mm z_min_mm x_max_mm y_max_mm z_max_mm volume_m3",
            parts,
        ),
        "cut-list.csv": csv_bytes(
            "id host opening role face_mm depth_mm long_mm short_mm long_in start_off_square_deg end_off_square_deg status",
            cuts,
        ),
        "takeoff.csv": csv_bytes(
            "material unit net waste_percent with_allowance us_unit net_us", material
        ),
    }


def verify(folder, b):
    for name, data in files(b).items():
        check((folder / name).read_bytes() == data, f"{name} does not match the model")
    with (folder / "cut-list.csv").open(encoding="utf8", newline="") as f:
        rows = list(csv.DictReader(f))
    check(
        [r["id"] for r in rows] == [p.id for p in b.frame],
        "Member count or IDs changed",
    )
    check(
        abs(sum(float(row["long_mm"]) for row in rows) - sum(p.length for p in b.frame))
        < 0.02,
        "Cut lengths differ",
    )
    return len(rows)
