"""True-size wood face patterns, tiled with a common datum and registration marks."""

import json
import math
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import reportlab
from pypdf import PdfReader
from reportlab.lib.colors import HexColor
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import registerFont, stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .. import revisions
from ..parts.catalog import require
from ..plans.inspect import iter_ops, pdf_texts, segments
from ..review import records
from .solids import local
from .types import Piece

FILES = ("templates.pdf",)
PAPERS = {
    "a4": (210, 297),
    "a3": (297, 420),
    "letter": (215.9, 279.4),
    "legal": (215.9, 355.6),
    "tabloid": (279.4, 431.8),
}
FACES = ("x+", "x-", "y+", "y-", "z+", "z-")
OVERLAP = 12
BAR = 100
# Leave room outside the clipped pattern for registration, labels and scale.
LEFT, RIGHT, BOTTOM, TOP = 23, 16, 43, 45


def register(sub):
    p = sub.add_parser(
        "templates", help="generate printable 1:1 wood cutting and drilling templates"
    )
    p.add_argument("name")
    pick = p.add_mutually_exclusive_group()
    pick.add_argument("--piece", help="stock ID, e.g. top-01")
    pick.add_argument(
        "--all", action="store_true", help="allow large multi-piece PDF sets"
    )
    p.add_argument("--face", choices=FACES, help="outside face of stock")
    p.add_argument("--compact", action="store_true", help="index and share machined patterns at 1:1")
    p.add_argument("--paper", choices=PAPERS, type=str.lower, default="a4")
    p.add_argument("--json", action="store_true")


def run(args):
    dest, result = build(
        records.project(args.name),
        args.piece,
        args.face,
        args.paper,
        all_pages=getattr(args, "all", False),
        compact=getattr(args, "compact", False),
    )
    if args.json:
        print(json.dumps({**result, "output": str(dest)}, indent=2))
    else:
        print(f"{result['pages']} pages in {dest / 'templates.pdf'}")
        print(result["instructions"])
    return 0


@dataclass(frozen=True)
class Guide:
    piece: Piece
    face: str
    ops: tuple
    size: tuple
    paper: tuple
    cols: int
    rows: int

    @property
    def reverse(self):
        # +U right and +V up face outward only when U x V is the face normal.
        return self.face in ("x-", "y+", "z-")

    @property
    def axes(self):
        return "XYZ".replace(self.face[0].upper(), "")

    def box(self, op):
        """Displayed bounding box. Bore UV is the center, pocket UV the near corner."""
        u, v = op.uv
        if len(op.size) == 1:
            w = h = op.size[0]
            u -= w / 2
            v -= h / 2
        else:
            w, h = op.size
        if self.reverse:
            u = self.size[0] - u - w
        return u, v, w, h

    def tiles(self):
        # Equal-size tiles avoid tiny final strips and preserve exact overlaps.
        step_x = (self.size[0] - OVERLAP) / self.cols
        step_y = (self.size[1] - OVERLAP) / self.rows
        for r in range(self.rows):
            for c in range(self.cols):
                yield Tile(
                    self,
                    c,
                    r,
                    c * step_x,
                    r * step_y,
                    step_x + OVERLAP,
                    step_y + OVERLAP,
                )


@dataclass(frozen=True)
class Tile:
    guide: Guide
    col: int
    row: int
    u: float
    v: float
    width: float
    height: float
    placement: tuple | None = None

    @property
    def origin(self):
        if self.placement is not None:
            return self.placement
        w, h = self.guide.paper
        return (
            LEFT + (w - LEFT - RIGHT - self.width) / 2,
            BOTTOM + (h - BOTTOM - TOP - self.height) / 2,
        )

    @property
    def tag(self):
        return f"C{self.col + 1}/{self.guide.cols}   R{self.row + 1}/{self.guide.rows}"

    def visible(self):
        for op in self.guide.ops:
            x, y, w, h = self.guide.box(op)
            if len(op.size) == 1:
                # Ignore a bore bounding box that only reaches a tile corner.
                cx, cy = x + w / 2, y + h / 2
                dx = max(0, self.u - cx, cx - self.u - self.width)
                dy = max(0, self.v - cy, cy - self.v - self.height)
                if math.hypot(dx, dy) >= w / 2:
                    continue
            if (
                x + w > self.u
                and y + h > self.v
                and x < self.u + self.width
                and y < self.v + self.height
            ):
                yield (
                    op,
                    (x - self.u + self.origin[0], y - self.v + self.origin[1], w, h),
                )

    def registration(self):
        """Two matching crosses per shared edge, outside the workpiece."""
        x, y = self.origin
        for offset, join in (
            (OVERLAP / 2, self.col > 0),
            (self.width - OVERLAP / 2, self.col + 1 < self.guide.cols),
        ):
            if join:
                yield x + offset, y - 4
                yield x + offset, y + self.height + 4
        for offset, join in (
            (OVERLAP / 2, self.row > 0),
            (self.height - OVERLAP / 2, self.row + 1 < self.guide.rows),
        ):
            if join:
                yield x - 4, y + offset
                yield x + self.width + 4, y + offset


def _guide(piece, face, ops, paper):
    idx = "xyz".index(face[0])
    size = tuple(n for i, n in enumerate(piece.size) if i != idx)
    require(min(size) > 0, "Invalid face size")
    for op in ops:
        local(piece, op)

    def option(w, h):
        cols = max(1, math.ceil((size[0] - OVERLAP) / (w - LEFT - RIGHT - OVERLAP)))
        rows = max(1, math.ceil((size[1] - OVERLAP) / (h - TOP - BOTTOM - OVERLAP)))
        return Guide(piece, face, ops, size, (w, h), cols, rows)

    normal = PAPERS[paper]
    return min(
        (option(*normal), option(*reversed(normal))),
        key=lambda g: (
            g.cols * g.rows,
            (g.paper[0] > g.paper[1]) != (size[0] > size[1]),
        ),
    )


def layout(job, piece=None, face=None, paper="a4", *, all_pages=False):
    require(paper in PAPERS, "Unsupported template paper")
    require(face is None or face in FACES, "Expected x+, x-, y+, y-, z+ or z-")
    guides = []
    for p in job.pieces:
        if piece is not None and p.id != piece:
            continue
        ops = [o for o in job.operations if o.piece == p.id]
        # An explicit piece can request a blank face. Without one, --face
        # selects just the matching machined faces across the assembly.
        if face:
            faces = (
                [face] if piece is not None or any(o.face == face for o in ops) else []
            )
        elif ops:
            faces = sorted({o.face for o in ops})
        else:
            faces = ["xyz"[p.axes[2]] + "+"]
        for side in faces:
            items = tuple(o for o in ops if o.face == side)
            guides.append(_guide(p, side, items, paper))
    require(guides, "No matching piece or machined face. Check the piece ID and face.")
    pages = sum(g.rows * g.cols for g in guides)
    require(
        piece is not None or all_pages or pages <= 24,
        f"Selected {pages} pages. Use --piece ID to limit the set or --all for every matching piece.",
    )
    require(pages <= 1000, "Over 1000 pages. Select a piece, face or larger paper.")
    return guides


INK = HexColor("#142F43")
MUTED = HexColor("#425D70")
TEAL = HexColor("#006964")
RUST = HexColor("#A93814")
GRID = HexColor("#CEDCE2")


def _text(c, x, y, text, size=8, color=INK, bold=False, align="left", limit=None):
    font = "WorkshopBold" if bold else "WorkshopRegular"
    if limit:
        size = min(size, limit * mm * size / max(stringWidth(text, font, size), 1))
    c.setFont(font, size)
    c.setFillColor(color)
    draw = {
        "left": c.drawString,
        "right": c.drawRightString,
        "center": c.drawCentredString,
    }
    draw[align](x * mm, y * mm, text)


def _line(c, segment):
    a, b = segment
    c.line(a[0] * mm, a[1] * mm, b[0] * mm, b[1] * mm)


def _outline(x, y, w, h):
    a, b, c, d = (x, y), (x + w, y), (x + w, y + h), (x, y + h)
    return [(a, b), (b, c), (c, d), (d, a)]


def _bars():
    return [((14, 13), (14 + BAR, 13)), ((11, 50), (11, 50 + BAR))]


def _cross(x, y, r):
    return [((x - r, y), (x + r, y)), ((x, y - r), (x, y + r))]


def _tool_lines(op, box):
    x, y, w, h = box
    return (
        _cross(x + w / 2, y + h / 2, w / 2)
        if len(op.size) == 1
        else _outline(x, y, w, h)
    )


def _scale(c):
    c.setStrokeColor(INK)
    c.setLineWidth(0.25 * mm)
    for line in _bars():
        _line(c, line)
    for n in range(0, BAR + 1, 10):
        radius = 1.8 if n % 50 == 0 else 0.9
        _line(c, ((14 + n, 13 - radius), (14 + n, 13 + radius)))
        _line(c, ((11 - radius, 50 + n), (11 + radius, 50 + n)))
    _text(c, 14, 16, "100 mm    /    horizontal", 7, MUTED)
    _text(c, 8, 153, "100 mm", 6, MUTED)
    _text(c, 8, 46, "vertical", 6, MUTED)


def _grid(c, tile):
    x, y = tile.origin
    for horizontal, base, length, span in (
        (True, tile.u, tile.width, tile.height),
        (False, tile.v, tile.height, tile.width),
    ):
        reverse = horizontal and tile.guide.reverse
        start = tile.guide.size[0] - base - length if reverse else base
        for coord in range(
            math.ceil(start / 50) * 50, math.ceil((start + length) / 50) * 50, 50
        ):
            offset = length - (coord - start) if reverse else coord - start
            if min(offset, length - offset) < 0.5:
                continue
            if horizontal:
                _line(c, ((x + offset, y), (x + offset, y + span)))
                if 13 < offset < length - 13:
                    _text(c, x + offset, y - 4.5, str(coord), 6, MUTED, align="center")
            else:
                _line(c, ((x, y + offset), (x + span, y + offset)))
                if 13 < offset < length - 13:
                    _text(
                        c, x - 1, y + offset - 0.8, str(coord), 6, MUTED, align="right"
                    )


def _pattern(c, tile):
    g = tile.guide
    x, y = tile.origin
    c.setStrokeColor(GRID)
    c.setLineWidth(0.12 * mm)
    _grid(c, tile)
    # Dashed continuation edges are never cut lines.
    outer = (
        tile.row == 0,
        tile.col + 1 == g.cols,
        tile.row + 1 == g.rows,
        tile.col == 0,
    )
    for edge, solid in zip(_outline(x, y, tile.width, tile.height), outer):
        c.setStrokeColor(INK if solid else TEAL)
        c.setLineWidth((0.32 if solid else 0.18) * mm)
        c.setDash([] if solid else [3, 3])
        _line(c, edge)
    c.setDash([])
    c.setStrokeColor(TEAL)
    c.setLineWidth(0.24 * mm)
    for a, b in tile.registration():
        c.circle(a * mm, b * mm, 1.3 * mm)
        for line in _cross(a, b, 2.2):
            _line(c, line)
    c.saveState()
    path = c.beginPath()
    path.rect(x * mm, y * mm, tile.width * mm, tile.height * mm)
    c.clipPath(path, stroke=0)
    c.setStrokeColor(RUST)
    c.setFillColor(HexColor("#FCE0CD"))
    for op, box in tile.visible():
        a, b, w, h = box
        c.setLineWidth(0.22 * mm)
        if len(op.size) == 1:
            c.circle((a + w / 2) * mm, (b + h / 2) * mm, w / 2 * mm, stroke=1, fill=1)
        else:
            c.rect(a * mm, b * mm, w * mm, h * mm, fill=1, stroke=0)
        c.setLineWidth(0.14 * mm if len(op.size) == 1 else 0.25 * mm)
        for line in _tool_lines(op, box):
            _line(c, line)
    c.restoreState()


def _summary(tile):
    groups = Counter((op.kind, op.size, op.depth) for op, _ in tile.visible())
    if not groups:
        if tile.guide.ops:
            return "No operations on this tile. Continue the grid into adjacent tiles."
        return "Blank face. Use the solid outline to check the stock."
    facts = []
    for (kind, size, depth), count in groups.items():
        shape = f"dia {size[0]:g}" if len(size) == 1 else f"{size[0]:g} x {size[1]:g}"
        facts.append(
            f"{count} x {kind.replace('-', ' ')}   {shape}   /   {depth:g} deep"
        )
    if len(groups) == 1 and sum(groups.values()) <= 3:
        u, v = tile.guide.axes
        points = "   ".join(f"({op.uv[0]:g}, {op.uv[1]:g})" for op, _ in tile.visible())
        datum = "centers" if len(next(iter(groups))[1]) == 1 else "low corner"
        facts.append(f"{u}, {v} {datum}   {points}")
    return "     |     ".join(facts)


def _locator(c, tile):
    """Match a sheet to its column and row, with row 1 at the bottom."""
    g = tile.guide
    if g.cols * g.rows == 1:
        return
    pw, ph = g.paper
    w, h = 29 / g.cols, 10 / g.rows
    c.setLineWidth(0.15 * mm)
    c.setFillColor(TEAL)
    c.setStrokeColor(MUTED)
    x, y = pw - 42, ph - 36
    c.rect(
        (x + w * tile.col) * mm,
        (y + h * tile.row) * mm,
        w * mm,
        h * mm,
        fill=1,
        stroke=0,
    )
    for i in range(g.cols + 1):
        _line(c, ((x + i * w, y), (x + i * w, y + 10)))
    for i in range(g.rows + 1):
        _line(c, ((x, y + i * h), (x + 29, y + i * h)))


def _labels(c, project, tile, page, total):
    g = tile.guide
    w, h = g.paper
    u, v = g.axes
    start, end = tile.u, tile.u + tile.width
    if g.reverse:
        start, end = g.size[0] - start, g.size[0] - end
    direction = "left" if g.reverse else "right"
    corner = "right" if g.reverse else "left"
    _text(c, 13, h - 13, "CAD WORKSHOP    /    1:1", 8, TEAL, True)
    _text(c, 60, h - 13, project, 8, MUTED, limit=w - 115)
    _text(c, w - 13, h - 13, f"PAGE  {page} / {total}", 8, TEAL, True, "right")
    _text(
        c,
        13,
        h - 22,
        f"{g.piece.id}   /   {g.face.upper()} face",
        15,
        bold=True,
        limit=w - 76,
    )
    _text(c, w - 13, h - 22, tile.tag, 11, INK, True, "right")
    _text(
        c,
        13,
        h - 29,
        f"Outside view    |    +{u} {direction}    /    +{v} up    |    Piece zero at lower {corner}    |    {g.size[0]:g} x {g.size[1]:g} mm",
        8.5,
        MUTED,
        limit=w - 60 if g.rows * g.cols > 1 else w - 26,
    )
    _text(
        c,
        13,
        h - 35,
        f"Tile limits in mm    /    {u}  {start:.2f} to {end:.2f}    /    {v}  {tile.v:.2f} to {tile.v + tile.height:.2f}",
        8,
        TEAL,
        True,
        limit=w - 60 if g.rows * g.cols > 1 else w - 26,
    )
    _locator(c, tile)
    text = _summary(tile)
    if stringWidth(text, "WorkshopBold", 7) > (w - 26) * mm:
        text = "Multiple mark sizes. Check each center, diameter and depth against the operations schedule."
    _text(c, 13, 30, text, 8.5, RUST, True, limit=w - 26)
    if g.rows * g.cols > 1:
        note = f"Join matching crosses   /   {OVERLAP} mm overlap   /   dashed edges continue   /   count repeated marks once"
    else:
        note = "Solid outline = stock edge    /    shaded marks = material removed    /    check the face and depth"
    _text(c, 13, 24, note, 7.8, MUTED, limit=w - 26)
    _text(c, w - 13, 16, "Print at 100%   /   No scaling", 8.5, TEAL, True, "right")
    _text(
        c, w - 13, 11.5, "Measure both bars before transfer.", 7, MUTED, align="right"
    )
    _scale(c)


def draw(path, project, guides):
    fonts = Path(reportlab.__file__).parent / "fonts"
    registerFont(TTFont("WorkshopRegular", str(fonts / "Vera.ttf")))
    registerFont(TTFont("WorkshopBold", str(fonts / "VeraBd.ttf")))
    total = sum(g.cols * g.rows for g in guides)
    c = Canvas(str(path), invariant=True, pageCompression=True)
    c.setTitle(f"{project} / Wood templates")
    c.setAuthor("CAD Workshop")
    c.setCreator("CAD Workshop")
    c.setSubject("Full-scale wood templates")
    c.setViewerPreference("PrintScaling", "None")
    for g in guides:
        c.setPageSize(tuple(n * mm for n in g.paper))
        for tile in g.tiles():
            _labels(c, project, tile, c.getPageNumber(), total)
            _pattern(c, tile)
            c.showPage()
    c.save()


def _check_shapes(page, tile):
    # ReportLab draws circles as four cubic arcs. Recheck every quadrant
    # endpoint and the clipping rectangle in physical page coordinates.
    marks = []
    tiles = tile if isinstance(tile, list) else [tile]
    clips = []
    clipped = False
    previous = None
    for args, command in iter_ops(page):
        if command == b"cm":
            require(
                [float(a) for a in args] == [1, 0, 0, 1, 0, 0],
                "Unexpected template scale transform",
            )
        if command in (b"W", b"W*"):
            require(len(clips) < len(tiles), "Unexpected pattern clip")
            target = tiles[len(clips)]
            require(
                previous is not None
                and math.dist(previous, (*target.origin, target.width, target.height))
                < 0.005,
                "Wrong template clip",
            )
            clipped = True
            clips.append(previous)
        elif command == b"Q":
            clipped = False
        elif command == b"c" and clipped:
            marks.append(tuple(float(a) / mm for a in args[-2:]))
        previous = tuple(float(a) / mm for a in args) if command == b"re" else None
    expected = []
    for op, (x, y, w, h) in (mark for t in tiles for mark in t.visible()):
        if len(op.size) == 1:
            expected.extend(
                [(x + w / 2, y + h), (x, y + h / 2), (x + w / 2, y), (x + w, y + h / 2)]
            )
    require(
        len(clips) == len(tiles)
        and len(expected) == len(marks)
        and all(math.dist(a, b) < 0.005 for a, b in zip(expected, marks)),
        "Incorrect PDF clipping or bore diameter",
    )


def verify(path, guides):
    """Read physical PDF coordinates, including both bars and all pattern edges."""
    reader = PdfReader(path)
    texts = pdf_texts(path)
    require(
        len(reader.pages) == sum(g.cols * g.rows for g in guides)
        and len(texts) == len(reader.pages),
        "Template page count mismatch",
    )
    lines_checked = 0
    tiles = (tile for g in guides for tile in g.tiles())
    for page, text, tile in zip(reader.pages, texts, tiles, strict=True):
        g = tile.guide
        require(
            page.user_unit == 1 and page.rotation == 0,
            "Unexpected template units or rotation",
        )
        for box in (page.mediabox, page.cropbox):
            require(
                math.dist([float(q) / mm for q in box], (0, 0, *g.paper)) < 0.005,
                "Template paper size mismatch",
            )
        norm = " ".join(text.split())
        require(
            all(
                " ".join(t.split()) in norm
                for t in (
                    g.piece.id,
                    g.face.upper() + " face",
                    tile.tag,
                    "100 mm",
                    "Print at 100%",
                    "Outside view",
                )
            ),
            "Missing template identification or scale label",
        )
        expected = _bars() + _outline(*tile.origin, tile.width, tile.height)
        for a, b in tile.registration():
            expected.extend(_cross(a, b, 2.2))
        for op, box in tile.visible():
            expected.extend(_tool_lines(op, box))
        _check_shapes(page, tile)
        actual = list(segments(page))
        for a, b in expected:
            require(
                any(
                    math.dist(a, start) < 0.005 and math.dist(b, end) < 0.005
                    for start, end in actual
                ),
                f"Missing or rescaled template mark on {g.piece.id} {g.face} {tile.tag}",
            )
        lines_checked += len(expected)
    return {
        "pages": len(reader.pages),
        "bar_mm": BAR,
        "verified_segments": lines_checked,
    }


def checked_job(rec):
    from . import parse, tables

    require(rec.kind == "wood", "Templates require a built wood project")
    job = parse(rec.data)
    for name, expected in tables(job).items():
        require(
            rec.files[name] == expected,
            f"Current {name} differs from the build. Rebuild before transferring marks.",
        )
    return job


def face_index(guides):
    """Match draw()'s page order for a PDF with one tile per sheet."""
    faces = []
    start = 1
    for g in guides:
        faces.append(
            {
                "piece": g.piece.id,
                "face": g.face,
                "size_mm": list(g.size),
                "paper_mm": list(g.paper),
                "operations": len(g.ops),
                "first_page": start,
                "columns": g.cols,
                "rows": g.rows,
                "axes": g.axes,
                "reverse_u": g.reverse,
            }
        )
        start += g.rows * g.cols
    return faces


def build(folder, piece=None, face=None, paper="a4", *, all_pages=False, compact=False):
    rec = records.read(folder)
    job = checked_job(rec)
    guides = layout(job, piece, face, paper, all_pages=all_pages or compact)
    dest = folder / "out" / datetime.now(UTC).strftime("templates-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "templates"
        stage.mkdir()
        pdf = stage / FILES[0]
        title = f"{folder.name}   /   {rec.directory.name}"
        if compact:
            from .compact import render

            checks = render(pdf, title, guides, paper, allow_large=all_pages or piece is not None)
            faces = checks.pop("faces")
        else:
            draw(pdf, title, guides)
            checks = verify(pdf, guides)
            faces = face_index(guides)
        result = {
            **rec.identity(),
            **checks,
            "paper": paper,
            "scale": 1,
            "overlap_mm": OVERLAP,
            "faces": faces,
            "instructions": "Print at 100% without fitting. Measure both 100 mm bars, align matching crosses and verify cutting depths.",
            "sha256": revisions.hashes(stage, FILES),
        }
        (stage / "checks.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf8"
        )
        require(records.read(folder).identity() == rec.identity(), "Build changed. Retry templates.")
        stage.rename(dest)
    return dest, result
