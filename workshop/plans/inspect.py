"""Read back sheet dimensions in physical PDF units, including the plotted scale bar."""

import re
from math import dist
from xml.etree import ElementTree

import pypdfium2
from pypdf import PdfReader

from . import dxf, sheet
from .annotations import PT
from .model import PAPERS, check

_TOKEN_RE = re.compile(
    rb"%[^\r\n]*|<<|>>|<[^>]*>|/[^\x00\t\n\f\r ()<>[\]{}/%]*|\(|[\[\]{})]|[^\x00\t\n\f\r ()<>[\]{}/%]+"
)
_PAREN_RE = re.compile(rb"[\\()]")
_EI_RE = re.compile(rb"[\x00\t\n\f\r ]EI(?=[\x00\t\n\f\r ()<>[\]{}/%]|\Z)")
_WS = rb"[\x00\t\n\f\r ]+"
_NUM = rb"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
_SEG_RE = re.compile(
    rb"%[^\r\n]*"
    rb"|\((?:[^\\()]|\\.)*\)"
    rb"|(\()"
    rb"|<<|>>|<[0-9A-Fa-f\s\x00]*>"
    rb"|/[^\x00\t\n\f\r ()<>[\]{}/%]*"
    rb"|(?<![^\x00\t\n\f\r ()<>[\]{}/%])(?:"
    rb"([qQ])"
    rb"|(BI)"
    rb"|("
    + _NUM
    + rb")"
    + _WS
    + rb"("
    + _NUM
    + rb")"
    + _WS
    + rb"(?:([ml])|("
    + _NUM
    + rb")"
    + _WS
    + rb"("
    + _NUM
    + rb")"
    + _WS
    + rb"("
    + _NUM
    + rb")"
    + _WS
    + rb"("
    + _NUM
    + rb")"
    + _WS
    + rb"cm)"
    rb")(?=[\x00\t\n\f\r ()<>[\]{}/%]|\Z)",
    re.DOTALL,
)
_GRAPHICS_OPS = frozenset((b"q", b"Q", b"cm", b"m", b"l", b"c", b"re", b"W", b"W*"))
_SEGMENT_OPS = frozenset((b"q", b"Q", b"cm", b"m", b"l"))


def _skip_parens(data, pos, n):
    psearch = _PAREN_RE.search
    depth = 1
    while depth > 0:
        pm = psearch(data, pos)
        if pm is None:
            return n
        ch = pm.group(0)
        if ch == b"\\":
            pos = min(n, pm.end() + 1)
        elif ch == b"(":
            depth += 1
            pos = pm.end()
        else:
            depth -= 1
            pos = pm.end()
    return pos


def _skip_inline_image(data, pos, n):
    search = _TOKEN_RE.search
    while pos < n:
        im = search(data, pos)
        if im is None:
            return n
        pos = im.end()
        itok = im.group(0)
        if itok == b"(":
            pos = _skip_parens(data, pos, n)
        elif itok == b"ID":
            eim = _EI_RE.search(data, pos + 1)
            return eim.end() if eim else n
    return pos


def _parse_args(args):
    if not args:
        return ()
    try:
        return tuple(map(float, args))
    except ValueError:
        parsed = []
        for item in args:
            try:
                parsed.append(float(item))
            except ValueError:
                parsed.clear()
        return tuple(parsed)


def pdf_texts(path) -> list[str]:
    doc = pypdfium2.PdfDocument(str(path))
    texts = []
    try:
        for page in doc:
            tp = None
            try:
                tp = page.get_textpage()
                texts.append(tp.get_text_bounded())
            finally:
                if tp is not None:
                    tp.close()
                page.close()
    finally:
        doc.close()
    return texts


def iter_ops(page, ops=_GRAPHICS_OPS):
    contents = page.get_contents()
    if contents is None:
        return
    data = contents.get_data()
    args = []
    pos = 0
    n = len(data)
    search = _TOKEN_RE.search
    while pos < n:
        m = search(data, pos)
        if m is None:
            break
        pos = m.end()
        tok = m.group(0)
        b0 = tok[0]
        if b0 == 40:  # "(" literal string
            pos = _skip_parens(data, pos, n)
            args.clear()
        elif b0 == 37:  # "%" comment
            continue
        elif 48 <= b0 <= 57 or b0 == 45 or b0 == 46 or b0 == 43:
            args.append(tok)
        elif tok == b"BI":
            # Skip inline image dictionary and raw image bytes cleanly.
            pos = _skip_inline_image(data, pos, n)
            args.clear()
        elif ops is None:
            if b0 not in (41, 47, 60, 62, 91, 93, 123, 125):
                yield _parse_args(args), tok
            args.clear()
        elif tok in ops:
            yield _parse_args(args), tok
            args.clear()
        else:
            args.clear()


def segments(page):
    contents = page.get_contents()
    if contents is None:
        return
    data = contents.get_data()
    a, b, c, d, e, f = 1.0, 0.0, 0.0, 1.0, 0.0, 0.0
    stack = []
    start = None
    pt_div = PT
    pos = 0
    n = len(data)
    finditer = _SEG_RE.finditer
    while pos < n:
        for m in finditer(data, pos):
            li = m.lastindex
            if li is None:
                continue
            if li == 6:
                x = float(m[4])
                y = float(m[5])
                pt = ((x * a + y * c + e) / pt_div, (x * b + y * d + f) / pt_div)
                if m[6] == b"l":
                    if start is not None:
                        yield start, pt
                start = pt
            elif li == 2:
                if m[2] == b"q":
                    stack.append((a, b, c, d, e, f))
                else:
                    a, b, c, d, e, f = stack.pop()
            elif li == 10:
                a0 = float(m[4])
                b0 = float(m[5])
                c0 = float(m[7])
                d0 = float(m[8])
                e0 = float(m[9])
                f0 = float(m[10])
                a, b, c, d, e, f = (
                    a0 * a + b0 * c,
                    a0 * b + b0 * d,
                    c0 * a + d0 * c,
                    c0 * b + d0 * d,
                    e0 * a + f0 * c + e,
                    e0 * b + f0 * d + f,
                )
            elif li == 1:
                pos = _skip_parens(data, m.end(), n)
                break
            else:
                pos = _skip_inline_image(data, m.end(), n)
                break
        else:
            break


def verify_pdf(path, plan, notes):
    pdf = PdfReader(path)
    check(len(pdf.pages) == 1, "Expected a single plan sheet")
    texts = pdf_texts(path)
    check(len(texts) == 1, "Expected a single plan sheet")
    return verify_page(pdf.pages[0], plan, notes, text=texts[0])


def verify_page(page, plan, notes, plot=None, text=None):
    w, h = PAPERS[plan.paper]
    check(page.user_unit == 1 and not page.rotation, "Unexpected PDF rotation or unit")
    for box in (page.mediabox, page.cropbox):
        check(
            dist([float(v) / PT for v in box], (0, 0, w, h)) < 0.01,
            "Incorrect physical page size",
        )
    text = " ".join((page.extract_text() if text is None else text).split())
    for token in [
        plan.title,
        sheet.scale_label(plan),
        "A-101",
        plan.area(plan.net),
        *notes.tags,
    ]:
        check(" ".join(str(token).split()) in text, f"Missing PDF label {token!r}")
    lines = list(segments(page))

    def measured(a, b):
        for first, last in lines:
            if dist(first, a) < 0.005 and dist(last, b) < 0.005:
                return dist(first, last)
        raise ValueError(f"Missing or rescaled PDF line at {a} to {b} mm")

    plot = plot or sheet.frame(plan, notes)
    for dim in notes.dimensions:
        length = measured(*map(plot, dim.line))
        check(abs(length - dim.length / plan.scale) < 0.005, "Dimension scale mismatch")
    for op in plan.openings:
        for a, b in op.lines:
            length = measured(plot(a), plot(b))
            check(abs(length - op.width / plan.scale) < 0.005, "Opening scale mismatch")
    bar, _ = sheet.bar(plan)
    actual = measured((w - 65, 44), (w - 65 + bar, 44))
    return {
        "paper_mm": [w, h],
        "denominator": plan.scale,
        "bar_mm": round(actual, 3),
        "dimensions_verified": len(notes.dimensions),
        "openings_verified": len(plan.openings),
    }


def verify(folder, plan, notes):
    root = ElementTree.parse(folder / "review.svg").getroot()
    check(root.tag.endswith("svg"), "Invalid plan preview")
    return {
        "pdf": verify_pdf(folder / "plan.pdf", plan, notes),
        "dxf": dxf.verify(folder / "plan.dxf", plan, notes),
    }
