"""Read back sheet dimensions in physical PDF units, including the plotted scale bar."""

from math import dist
from xml.etree import ElementTree

from pypdf import PdfReader, Transformation

from . import dxf, sheet
from .annotations import PT
from .model import PAPERS, check


def segments(page):
    matrix = Transformation()
    stack = []
    start = None
    for args, op in page.get_contents().operations:
        if op == b"q":
            stack.append(matrix)
        elif op == b"Q":
            matrix = stack.pop()
        elif op == b"cm":
            matrix = Transformation(tuple(map(float, args))).transform(matrix)
        elif op in (b"m", b"l"):
            pt = tuple(v / PT for v in matrix.apply_on(tuple(map(float, args))))
            if op == b"l" and start is not None:
                yield start, pt
            start = pt


def verify_pdf(path, plan, notes):
    pdf = PdfReader(path)
    check(len(pdf.pages) == 1, "Expected a single plan sheet")
    return verify_page(pdf.pages[0], plan, notes)


def verify_page(page, plan, notes, plot=None):
    w, h = PAPERS[plan.paper]
    check(page.user_unit == 1 and not page.rotation, "Unexpected PDF rotation or unit")
    for box in (page.mediabox, page.cropbox):
        check(
            dist([float(v) / PT for v in box], (0, 0, w, h)) < 0.01,
            "Incorrect physical page size",
        )
    text = page.extract_text()
    for token in [
        plan.title,
        sheet.scale_label(plan),
        "A-101",
        plan.area(plan.net),
        *notes.tags,
    ]:
        check(token in text, f"Missing PDF label {token!r}")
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
