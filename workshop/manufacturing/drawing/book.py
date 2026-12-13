"""Paper layout, inspection schedule and continuation sheets."""

from math import ceil

from reportlab.pdfgen.canvas import Canvas

from .model import fmt
from .plot import INK, MID, PALE, PT, RULE, RUST, TEAL, WHITE, Paper
from .views import views

TITLES = {
    "plate": "Mounting plate",
    "flange": "Circular flange",
    "standoff": "Hex standoff",
    "coupon": "Bore gauge strip",
    "spacer": "Round spacer",
}


def block(q, p, s, name, page, total, signature):
    w, h = q.w, q.h
    for a, b in [
        ((8, 8), (w - 8, 8)),
        ((8, h - 8), (w - 8, h - 8)),
        ((8, 8), (8, h - 8)),
        ((w - 8, 8), (w - 8, h - 8)),
        ((8, 40), (w - 8, 40)),
        ((w - 128, 8), (w - 128, 40)),
        ((151, 8), (151, 40)),
    ]:
        q.line(a, b, INK, 0.35)
    q.rect(8, 8, 3, 32, TEAL)
    q.text(17, 32, "CAD WORKSHOP    /    NOMINAL PART", 7.6, TEAL, True)
    q.text(17, 19, TITLES[p.part], 15, INK, True)
    q.text(158, 32, "PROJECT    /    " + name, 9.6, INK, True, limit=w - 292)
    q.text(158, 24, "Material    " + s.material, 8.4, MID, limit=w - 292)
    q.text(
        158,
        16,
        "STEP    " + signature + "    /    REVIEW ONLY",
        7.8,
        RUST,
        True,
        limit=w - 292,
    )
    x = w - 120
    for i, (label, value) in enumerate(
        [
            ("SCALE", s.scale if page == 1 else "NTS"),
            ("PAPER", s.paper.upper()),
            ("REV", s.revision),
            ("SHEET", f"M{page:02} / {total:02}"),
        ]
    ):
        q.text(x + i * 27, 31, label, 7.1, MID, True)
        q.text(x + i * 27, 19, value, 11, INK, True, limit=25)


def sidebar(q, p, s, rows, all_rows):
    x = q.right + 8
    right = q.w - 16
    q.line((q.right, 40), (q.right, q.h - 8), INK, 0.35)

    def heading(y, title):
        q.text(x, y, title, 9.3, TEAL, True)
        q.line((x, y - 4), (right, y - 4), RULE, 0.22)

    heading(q.h - 18, "THROUGH BORES    /    MM")
    q.text(right, q.h - 18, f"{all_rows:02} TOTAL", 8, MID, True, "right")
    columns = [0, 35, 58, 81, 103]

    def row(y, values, bold=False):
        for j, (v, dx) in enumerate(zip(values, columns)):
            q.text(
                x + dx,
                y,
                v,
                7.8,
                TEAL if not j else INK,
                bold or not j,
                "right" if j else "left",
                limit=20,
            )

    row(q.h - 30, ["ID", "X", "Y", "Ø", "± Ø"], True)
    for i, r in enumerate(rows):
        y = q.h - 39 - i * 7.5
        if i % 2 == 0:
            q.rect(x - 1.8, y - 3.7, 107, 7.4, PALE)
        row(y, [r[0], *(fmt(r[j]) for j in (2, 6, 10, 11))])
    if len(rows) < all_rows:
        q.text(x, y - 9, "See following sheets for remaining IDs.", 7.6, MID)
    heading(180, "ACCEPTANCE LIMITS")
    limits = [
        ("External dimensions", f"±{fmt(s.general_tolerance_mm)} mm"),
        ("X and Y separately", f"±{fmt(s.coordinate_tolerance_mm)} mm"),
        ("Hardware fit", f"{p.hardware.id}    /    {p.fit}"),
    ]
    if p.part != "coupon":
        bore = p.holes[-1].diameter
        limits.append(
            ("Fastener Ø", f"{fmt(bore - p.tolerance)} to {fmt(bore + p.tolerance)}")
        )
    if p.part == "flange":
        bore = p.holes[0].diameter
        limits.append(
            (
                "H01 center Ø",
                f"{fmt(bore - s.other_bore_tolerance_mm)} to {fmt(bore + s.other_bore_tolerance_mm)}",
            )
        )
    if p.part == "coupon":
        limits.extend(
            [
                ("Gauge diameter", f"±{fmt(s.other_bore_tolerance_mm)} mm"),
                ("Corner clip", f"2 legs of {fmt(p.dims['pitch_mm'] / 4)} mm"),
            ]
        )
    for i, (key, v) in enumerate(limits):
        y = 168 - i * 8
        q.text(x, y, key, 8.3, MID)
        q.text(right, y, v, 8.5, INK, True, "right", limit=49)
    heading(123, "INSPECTION NOTES")
    lines = {
        "flange": "H01 at center. H02 starts at +X. Number CCW.",
        "plate": "H01 / H02 lower row. H03 / H04 upper row.",
        "coupon": "H01 is nearest the clipped corner. Inspect left to right.",
        "standoff": "Measure external size across opposing flats.",
        "spacer": "Measure both diameters about the same axis.",
    }
    for i, note in enumerate(
        [
            lines[p.part],
            "Measure X / Y from the blank midplanes.",
            "Base face is Z = 0. All bores run through +Z.",
            "REF dimensions follow the coordinate schedule.",
            "Use finished sizes. Printer correction is excluded.",
            "Check mating parts, material and limits before use.",
        ]
    ):
        q.text(x, 112 - 6.3 * i, note, 8, MID, limit=104)
    q.line((x, 70), (right, 70), RULE, 0.22)
    q.text(x, 63, f"{fmt(50 / s.factor)} mm model", 8, INK, True)
    for i in range(5):
        q.rect(x + i * 10, 54, 10, 3.1, INK if not i % 2 else RULE)
    q.line((x, 54), (x + 50, 54), INK, 0.25, length=50)
    q.text(right, 60, "Print at 100%", 8, TEAL, True, "right")
    q.text(right, 54, "Check bar = 50 mm", 8, MID, False, "right")


def extra(q, rows):
    q.text(17, q.h - 20, "BORE INSPECTION    /    CONTINUED", 12, INK, True)
    q.text(
        q.w - 17,
        q.h - 20,
        "All dimensions in mm    /    Through from Z = 0",
        8.6,
        MID,
        False,
        "right",
    )
    columns = [0, 1, 2, 4, 5, 6, 8, 9, 10, 11, 12, 13]
    headers = [
        "ID",
        "Purpose",
        "X",
        "X min",
        "X max",
        "Y",
        "Y min",
        "Y max",
        "Ø",
        "± Ø",
        "Ø min",
        "Ø max",
    ]
    dx = (q.w - 32) / len(columns)

    def row(y, values, head=False):
        for i, v in enumerate(values):
            q.text(
                18 + dx * i,
                y,
                v,
                8.1,
                WHITE if head else INK,
                head or i == 0,
                limit=dx - 3,
            )

    q.rect(16, q.h - 39, q.w - 32, 8, TEAL)
    row(q.h - 35, headers, True)
    for i, r in enumerate(rows):
        y = q.h - 44 - 8 * i
        if i % 2 == 0:
            q.rect(16, y - 4, q.w - 32, 8, PALE)
        row(y, [r[j] if j < 2 else fmt(r[j]) for j in columns])
    q.text(
        17,
        48,
        "Reference frame and acceptance notes follow sheet M01. Use holes.csv for additional decimal places.",
        8,
        MID,
    )


def write(output, p, s, holes, name, signature):
    capacity = int((s.size[1] - 236) / 7.5) + 1
    per_page = int((s.size[1] - 102) / 8) + 1
    total = 1 + ceil(max(0, len(holes) - capacity) / per_page)
    canvas = Canvas(
        str(output / "drawing.pdf"),
        pagesize=tuple(x * PT for x in s.size),
        invariant=1,
        pageCompression=1,
    )
    canvas.setTitle(f"{name} / {TITLES[p.part]} / Rev {s.revision}")
    canvas.setAuthor("CAD Workshop")
    pages = []
    for i in range(total):
        q = Paper(canvas, s)
        block(q, p, s, name, i + 1, total, signature)
        if i == 0:
            views(q, p, s)
            sidebar(q, p, s, holes[:capacity], len(holes))
            q.preview(output / "preview.svg")
        else:
            j = capacity + (i - 1) * per_page
            extra(q, holes[j : j + per_page])
        q.check_clearance()
        canvas.showPage()
        pages.append(q)
    canvas.save()
    return pages
