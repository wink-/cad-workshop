"""Gang compatible full-scale face patterns without transforming any coordinates."""
import math
from dataclasses import replace
from itertools import groupby
from pathlib import Path

from . import templates as t
from .instructions import _fmt_in

_SIDES = {"x-": "left", "x+": "right", "y-": "front", "y+": "back", "z-": "bottom", "z+": "top"}
_INDEX_PITCH = 11  # 8 mm thumbnail and 3 mm gutter


def _signature(g):
    # Compare marks after projecting onto the outside face, including mirroring.
    # Retain the datum of each individual workpiece in the index.
    return (
        g.axes, g.piece.size, g.size, g.piece.material,
        tuple(sorted((op.kind, tuple(round(n, 8) for n in g.box(op)), op.depth) for op in g.ops)),
    )


def plan(guides, paper):
    groups = {}
    for g in guides:
        if g.ops:
            groups.setdefault(_signature(g), []).append(g)
    t.require(groups, "No machined faces. Use the standard template for a blank outline.")
    # One index row per original face, even when its pattern can be reused.
    rows = int((t.PAPERS[paper][1] - 73) // _INDEX_PITCH)
    index_count = math.ceil(sum(map(len, groups.values())) / rows)
    sheets, entries = [], []
    for number, group in enumerate(groups.values(), 1):
        code = f"P{number:02}"
        g = group[0]
        pages = []
        for tile in g.tiles():
            # Registration targets extend 6.2 mm beyond the face. Leave a
            # separate caption lane and never rotate a printed datum.
            top = g.paper[1] - 26
            for i, sheet in enumerate(sheets):
                prev = sheet[-1][1]
                if prev.guide.paper != g.paper:
                    continue
                available = prev.origin[1] - 12
                if available - 16 - tile.height >= 30:
                    top = available
                    break
            else:
                i = len(sheets)
                sheets.append([])
            bottom = top - 16 - tile.height
            t.require(bottom >= 30 - 1e-5, "Pattern exceeds printable area.")
            placed = replace(tile, placement=(tile.origin[0], bottom))
            sheets[i].append((code, placed))
            pages.append(index_count + i + 1)
        for face in group:
            entries.append(dict(piece=face.piece.id, face=face.face, pattern=code,
                                pages=pages, first_page=pages[0], columns=g.cols, rows=g.rows,
                                operations=len(face.ops), size_mm=list(g.size),
                                paper_mm=list(g.paper), axes=face.axes, reverse_u=face.reverse))
    return sheets, [entries[i:i+rows] for i in range(0, len(entries), rows)]


def _dim(n):
    return _fmt_in(n, quote=True) + f" ({n:g} mm)"


def _page_label(pages):
    # Keep the tile traversal order, including returns to a previous sheet.
    labels = []
    for page, group in groupby(pages):
        count = len(list(group))
        labels.append(str(page) if count == 1 else f"{page} ({count} tiles)")
    return "p. " + ", ".join(labels)


def _page(c, size, title, total, label):
    w, h = size
    c.setPageSize((w*t.mm, h*t.mm))
    t._text(c, 18, h-13, label, 12, t.TEAL, True)
    t._text(c, 18, h-20, title, 8, t.MUTED, limit=w-67)
    t._text(c, w-14, h-13, f"PAGE {c.getPageNumber()} / {total}", 9, t.INK, True, "right")
    t._scale(c)
    t._text(c, w-13, 16, "Print at 100% / No scaling", 9, t.TEAL, True, "right")
    t._text(c, w-13, 11, "Measure both 100 mm bars.", 7, t.MUTED, align="right")


def _index(c, size, title, total, rows, patterns):
    _page(c, size, title, total, "MACHINED FACES   /   Pattern index")
    w, h = size
    for i, text in enumerate((
        "Outside view. Match the named face and zero corner. Pages follow each row from left to right, bottom row first.",
        "Overlap dashed edges by 12 mm. Align both crosses. Repeat a pattern only for its listed faces.",
        "Crosshairs mark centers. Check the operation schedule, jig settings and actual fittings on scrap before transfer.",
        "Outline-only faces are omitted. Hardware stations are not drilling patterns. Index sketches are not to scale.",
    )):
        t._text(c, 18, h-28-i*4.4, text, 8, t.MUTED, limit=w-34)
    for i, row in enumerate(rows):
        y = h-55-i*_INDEX_PITCH
        g = patterns[row["pattern"]]
        scale = min(21/g.size[0], 8/g.size[1])
        c.setFillColor(t.HexColor("#E5F2EF"))
        c.setStrokeColor(t.TEAL)
        c.rect(19*t.mm, (y-2)*t.mm, g.size[0]*scale*t.mm, g.size[1]*scale*t.mm, fill=1)
        c.setFillColor(t.RUST)
        for op in g.ops:
            a,b,u,v = g.box(op)
            c.rect((19+a*scale)*t.mm,(y-2+b*scale)*t.mm,max(.45,u*scale)*t.mm,
                   max(.45,v*scale)*t.mm,fill=1,stroke=0)
        t._text(c, 44, y+2, row["pattern"]+"    "+row["piece"], 9, t.INK, True, limit=w-113)
        side = row["face"]
        zero = "right" if row["reverse_u"] else "left"
        t._text(c, 44, y-2, f"{_SIDES[side]} / {side.upper()} • zero lower {zero} • {_dim(g.size[0])} × {_dim(g.size[1])}",
                7, t.MUTED, limit=w-113)
        t._text(c, w-14, y, _page_label(row["pages"]), 8, t.TEAL, True, "right", 51)
    c.showPage()


def _caption(c, code, tile, copies):
    g = tile.guide
    w = g.paper[0]
    y = tile.origin[1]+tile.height
    caption = f"{code}   {g.piece.id}   /   {_SIDES[g.face]} {g.face.upper()} face"
    if copies > 1:
        caption += f"   + {copies-1} more • match each face and zero in index"
    t._text(c, 18, y+15, caption,
            9, t.INK, True, limit=w-77)
    t._text(c, w-14, y+15, tile.tag, 8, t.TEAL, True, "right")
    side = "right" if g.reverse else "left"
    arrow = "left" if g.reverse else "right"
    t._text(c, 18, y+11, f"Outside view shown   /   Zero lower {side}   /   +{g.axes[0]} {arrow}, +{g.axes[1]} up"
            f"   /   {_dim(g.size[0])} × {_dim(g.size[1])}", 7.5, t.MUTED, limit=w-33)
    notes = []
    for op, _ in tile.visible():
        dims = " × ".join(_fmt_in(v, quote=True) for v in op.size)
        note = f"{op.kind}  {dims}  /  {_dim(op.depth)} deep"
        if op.kind == "pocket-hole":
            note = f"Pocket jig • {dims} entry reference only. Set jig and stop for actual stock."
        if note not in notes:
            notes.append(note)
    text = "     ".join(notes) or "Continuation tile. Align registration crosses."
    if len(text) > 110:
        text = "Mixed operations. Check individual sizes and depths in operations.csv before transfer."
    t._text(c, 18, y+7.6, text, 7.3, t.RUST, True, limit=w-34)


def render(path, title, guides, paper, *, allow_large=False):
    sheets, index = plan(guides, paper)
    total = len(index) + len(sheets)
    t.require(allow_large or total <= 24, f"Selected {total} pages. Use --piece ID or --all.")
    t.require(total <= 1000, "Over 1000 pages. Limit the selection.")
    fonts = Path(t.reportlab.__file__).parent / "fonts"
    for name, file in (("WorkshopRegular","Vera.ttf"), ("WorkshopBold","VeraBd.ttf")):
        t.registerFont(t.TTFont(name, str(fonts/file)))
    c = t.Canvas(str(path), invariant=True, pageCompression=True)
    c.setTitle(title+" / Compact templates")
    c.setViewerPreference("PrintScaling", "None")
    patterns = {code: tile.guide for sheet in sheets for code, tile in sheet}
    copies = t.Counter(row["pattern"] for rows in index for row in rows)
    for rows in index:
        _index(c, t.PAPERS[paper], title, total, rows, patterns)
    for sheet in sheets:
        _page(c, sheet[0][1].guide.paper, title, total, "CAD WORKSHOP    /    1:1")
        for code, tile in sheet:
            _caption(c, code, tile, copies[code])
            t._pattern(c, tile)
        t._text(c, 18, 21, "Align crosses • 12 mm overlap • Dashed edges continue • Check depths before transfer",
                8, t.TEAL, limit=sheet[0][1].guide.paper[0]-35)
        c.showPage()
    c.save()
    count = verify(path, sheets, index, paper)
    return dict(pages=total, index_pages=len(index), compact=True, patterns=len(patterns),
                bar_mm=t.BAR, verified_segments=count, faces=[r for rows in index for r in rows])


def verify(path, sheets, index, paper):
    reader = t.PdfReader(path)
    texts = t.pdf_texts(path)
    t.require(len(reader.pages) == len(texts) == len(sheets)+len(index), "Template page count mismatch")
    count = 0
    for i, (page, raw) in enumerate(zip(reader.pages, texts, strict=True)):
        sheet = sheets[i-len(index)] if i >= len(index) else []
        size = sheet[0][1].guide.paper if sheet else t.PAPERS[paper]
        t.require(page.rotation == 0 and page.user_unit == 1, "Unexpected template units or rotation")
        for box in (page.mediabox, page.cropbox):
            t.require(math.dist([float(n)/t.mm for n in box], (0,0,*size)) < .005, "Template paper size mismatch")
        text = " ".join(raw.split())
        labels = ["100 mm", "Print at 100%", f"PAGE {i+1} / {len(texts)}"]
        expected = t._bars()
        if not sheet:
            for row in index[i]:
                labels.extend([row["piece"], row["pattern"], _page_label(row["pages"])])
        else:
            t._check_shapes(page, [tile for _,tile in sheet])
        for code, tile in sheet:
            labels.extend([code, tile.guide.piece.id, tile.guide.face.upper()+" face", tile.tag, "Outside view"])
            expected.extend(t._outline(*tile.origin, tile.width, tile.height))
            for a,b in tile.registration():
                expected.extend(t._cross(a,b,2.2))
            for op, box in tile.visible():
                expected.extend(t._tool_lines(op,box))
        t.require(all(" ".join(s.split()) in text for s in labels), "Missing pattern identification")
        actual = list(t.segments(page))
        for a, b in expected:
            t.require(any(math.dist(a,u)<.005 and math.dist(b,v)<.005 for u,v in actual),
                      f"Missing or rescaled mark on page {i+1}")
        count += len(expected)
    return count
