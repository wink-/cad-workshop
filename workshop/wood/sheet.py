"""Aligned elevations from the same workpiece origins as the STEP assembly."""

from html import escape

from .appearance import resolve_piece_color
from .instructions import _fmt_in, _is_imperial


def sheet(job, d, *, legacy_palette=False):
    w, depth, h = [d[k + "_mm"] for k in ("width", "depth", "height")]
    imperial = _is_imperial(d)

    def fmt_dim(v, *, unit=False):
        if imperial:
            return f"{_fmt_in(v)} in" if unit else _fmt_in(v, quote=True)
        return f"{v:g} mm" if unit else f"{v:g}"

    def fmt_size(vals):
        if imperial:
            return " × ".join(_fmt_in(v) for v in vals) + " in"
        return " × ".join(f"{v:g}" for v in vals)
    base = [w, depth, h]
    keepouts = tuple(getattr(job, "keepouts", ()) or ())
    casters = getattr(job, "casters", None)
    wings = tuple(getattr(job, "wings", ()) or ())
    mounted_h = float(casters["mounted_height_mm"]) if casters else 0.0
    wood_lo = [min(0.0, *(p.origin[i] for p in job.pieces)) for i in range(3)]
    wood_hi = [max(base[i], *(p.origin[i] + p.size[i] for p in job.pieces)) for i in range(3)]
    wood_spans = [wood_hi[i] - wood_lo[i] for i in range(3)]
    lo = list(wood_lo)
    hi = list(wood_hi)
    if keepouts:
        lo = [min(lo[i], *(k.origin[i] for k in keepouts)) for i in range(3)]
        hi = [max(hi[i], *(k.origin[i] + k.size[i] for k in keepouts)) for i in range(3)]
    if casters:
        lo[2] = min(lo[2], -mounted_h)
    spans = [hi[i] - lo[i] for i in range(3)]
    appearance = getattr(job, "appearance", None)
    use_appearance = isinstance(appearance, dict) and bool(appearance)
    ink = "#153b40"
    page = [
        '<svg xmlns="http://www.w3.org/2000/svg" class="review-sheet" width="1320" height="900" viewBox="0 0 1320 900">',
        '<rect width="1320" height="900" fill="#fbfaf6"/>',
        '<rect width="1320" height="100" fill="#143b3f"/>',
        "<style>.review-sheet text{font:17px Arial,sans-serif;fill:#173b41}.review-sheet .note{font-size:15px;fill:#527075}.review-sheet .floor-note{font-size:11px}.review-sheet .light{fill:white}.review-sheet .head{font-weight:bold;letter-spacing:2px;font-size:15px}.review-sheet .value{font-weight:bold;font-size:23px}.review-sheet .value-sm{font-size:20px}.review-sheet .clear-label{font-size:15px}.review-sheet .dim{fill:#a14c24;font-weight:bold;font-size:16px}.review-sheet .subdim{fill:#0e6b64;font-weight:bold;font-size:14px;paint-order:stroke;stroke:#fbfaf6;stroke-width:4px}.review-sheet .clear-val{fill:#0e6b64;font-weight:bold;font-size:16px}</style>",
    ]

    def text(x, y, s, cls="", align="start", **attrs):
        extra = "".join(
            f' {k.replace("_", "-")}="{escape(str(v))}"' for k, v in attrs.items()
        )
        page.append(
            f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{align}"{extra}>{escape(str(s))}</text>'
        )

    def line(x, y, u, v, c="#c8d4cf"):
        page.append(f'<path d="M{x},{y} L{u},{v}" stroke="{c}" fill="none"/>')

    text(32, 35, "CAD WORKSHOP   /   WOOD   /   " + d["family"].upper(), "light head")
    text(32, 76, d["name"], "light value")
    text(
        1287,
        36,
        "ASSEMBLY REVIEW    /    IN" if imperial else "ASSEMBLY REVIEW    /    MM",
        "light head",
        "end",
        data_unit_label="1",
    )
    text(
        1287,
        76,
        fmt_size((w, depth, h)),
        "light value",
        "end",
        data_mm_size=f"{w:g},{depth:g},{h:g}",
    )

    def view(label, a, b, c, reverse, box):
        x, y, xmax, ymax = box
        text(x, y + 18, label, "head")
        line(x, y + 31, xmax, y + 31)
        dx, dy = spans[a], spans[b]
        wood_dx, wood_dy = wood_spans[a], wood_spans[b]
        width = xmax - x - 88
        height = ymax - y - 94
        scale = min(width / dx, height / dy)
        x0 = x + 53 + (width - dx * scale) / 2
        y0 = y + 50 + (height + dy * scale) / 2
        wx0 = x0 + (wood_lo[a] - lo[a]) * scale
        wx1 = x0 + (wood_hi[a] - lo[a]) * scale
        wy0 = y0 - (wood_lo[b] - lo[b]) * scale
        wy1 = y0 - (wood_hi[b] - lo[b]) * scale
        for p in sorted(
            job.pieces, key=lambda p: p.origin[c] + p.size[c] / 2, reverse=reverse
        ):
            u = x0 + (p.origin[a] - lo[a]) * scale
            v = y0 - (p.origin[b] - lo[b] + p.size[b]) * scale
            color = "#dfb889" if p.stock == "board" else "#e8d9bb"
            if any(k in p.id for k in ("door", "drawer", "face")) or p.role in (
                "wing",
                "wing-cleat",
            ):
                color = "#b2d4cb"
            if "back" in p.id or p.role == "caster-block":
                color = "#d0dcdf"
            stroke_color = ink
            if use_appearance and p.role != "caster-block":
                rgb = resolve_piece_color(p, appearance, legacy_palette=legacy_palette)
                if rgb is not None:
                    r, g, b_val = rgb
                    color = f"#{round(r * 255):02x}{round(g * 255):02x}{round(b_val * 255):02x}"
                    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b_val
                    if luminance < 0.25:
                        stroke_color = "#cbd5e1"
            page.append(
                f'<rect x="{u:g}" y="{v:g}" width="{p.size[a] * scale:g}" height="{p.size[b] * scale:g}" fill="{color}" stroke="{stroke_color}" stroke-width="1.1"/>'
            )
            face = "xyz"[c] + ("-" if reverse else "+")
            for op in job.operations:
                if op.piece != p.id or op.face != face:
                    continue
                sx = u + op.uv[0] * scale
                sy = y0 - (p.origin[b] - lo[b] + op.uv[1]) * scale
                if len(op.size) == 1:
                    page.append(
                        f'<circle cx="{sx}" cy="{sy}" r="{max(0.9, op.size[0] * scale / 2)}" fill="#8c411b"/>'
                    )
                else:
                    page.append(
                        f'<rect x="{sx}" y="{sy - op.size[1] * scale}" width="{op.size[0] * scale}" height="{op.size[1] * scale}" fill="#c48559" stroke="{ink}"/>'
                    )
        if a == 0 and b == 1 and c == 2:
            # The top view paints the tabletop last. Redraw covered frame members
            # as dashed outlines so legs and rails stay visible.
            for p in job.pieces:
                covered = any(
                    other.id != p.id
                    and other.origin[2] + 1e-6 >= p.origin[2] + p.size[2]
                    and p.origin[0] < other.origin[0] + other.size[0]
                    and other.origin[0] < p.origin[0] + p.size[0]
                    and p.origin[1] < other.origin[1] + other.size[1]
                    and other.origin[1] < p.origin[1] + p.size[1]
                    for other in job.pieces
                )
                if not covered:
                    continue
                u = x0 + (p.origin[a] - lo[a]) * scale
                v = y0 - (p.origin[b] - lo[b] + p.size[b]) * scale
                page.append(
                    f'<rect x="{u:g}" y="{v:g}" width="{p.size[a] * scale:g}" height="{p.size[b] * scale:g}" fill="none" stroke="{ink}" stroke-width="1.1" stroke-dasharray="5,3"/>'
                )
        for k in keepouts:
            ku = x0 + (k.origin[a] - lo[a]) * scale
            kv = y0 - (k.origin[b] - lo[b] + k.size[b]) * scale
            page.append(
                f'<rect x="{ku:g}" y="{kv:g}" width="{k.size[a] * scale:g}" height="{k.size[b] * scale:g}" fill="#d97706" fill-opacity="0.10" stroke="#b54708" stroke-width="1.3" stroke-dasharray="6,4"/>'
            )
        edge = "#a14c24"
        line(wx0, y0 + 10, wx1, y0 + 10, edge)
        line(x0 - 12, wy0, x0 - 12, wy1, edge)
        for xx in [wx0, wx1]:
            line(xx, y0 + 5, xx, y0 + 15, edge)
        for yy in [wy0, wy1]:
            line(x0 - 17, yy, x0 - 7, yy, edge)
        text(
            (wx0 + wx1) / 2,
            y0 + 32,
            fmt_dim(wood_dx),
            "dim",
            "middle",
            data_mm_val=f"{wood_dx:g}",
        )
        page.append(
            f'<text class="dim" transform="translate({x0 - 23} {(wy0 + wy1) / 2}) rotate(-90)" text-anchor="middle" data-mm-val="{wood_dy:g}">{escape(fmt_dim(wood_dy))}</text>'
        )
        teal = "#0e6b64"
        if a == 0 and b == 2 and wings and wood_dx > w + 1e-3:
            core_x0 = x0 + (0.0 - lo[0]) * scale
            core_x1 = x0 + (w - lo[0]) * scale
            y_dim = wy1 - 12
            line(core_x0, y_dim, core_x1, y_dim, teal)
            for xx in (core_x0, core_x1):
                line(xx, y_dim - 4, xx, y_dim + 4, teal)
            text(
                (core_x0 + core_x1) / 2,
                y_dim + 4 if y_dim - 14 < y + 32 else y_dim - 5,
                fmt_dim(w),
                "subdim",
                "middle",
                data_mm_val=f"{w:g}",
            )
        if b == 2 and casters:
            floor_y = y0 - (-mounted_h - lo[2]) * scale
            x_span_end = x0 + dx * scale
            page.append(
                f'<path d="M{x0 - 8:g},{floor_y:g} L{x_span_end + 8:g},{floor_y:g}" stroke="#527075" stroke-width="1.2" stroke-dasharray="6,4" fill="none"/>'
            )
            text(x0 + 2, floor_y - 4, "FLOOR", "note floor-note")
            if a == 1:
                deck_h = round(h + mounted_h, 3)
                deck_y = y0 - (h - lo[2]) * scale
                rx = x_span_end + 12
                line(rx, floor_y, rx, deck_y, teal)
                for yy in (floor_y, deck_y):
                    line(rx - 5, yy, rx + 5, yy, teal)
                page.append(
                    f'<text class="subdim" transform="translate({rx + 16:g} {(floor_y + deck_y) / 2:g}) rotate(-90)" text-anchor="middle" data-mm-val="{deck_h:g}">{escape(fmt_dim(deck_h))}</text>'
                )

    view("01   FRONT", 0, 2, 1, True, (32, 125, 856, 471))
    view("02   TOP", 0, 1, 2, False, (32, 485, 856, 813))
    view("03   RIGHT", 1, 2, 0, False, (900, 125, 1287, 471))
    text(900, 503, "04   JOB SUMMARY", "head")
    line(900, 516, 1287, 516)
    for i, (title, n) in enumerate(
        [
            ("Sheet parts", sum(p.stock == "sheet" for p in job.pieces)),
            ("Lumber blanks", sum(p.stock == "board" for p in job.pieces)),
            ("Hardware items", len(job.hardware)),
            ("Drilling and routing operations", len(job.operations)),
        ]
    ):
        ry = 540 + 32 * i
        text(900, ry, title)
        text(1287, ry, n, "value value-sm", "end")
        line(900, ry + 10, 1287, ry + 10)

    clearances = []
    if casters:
        deck_h = round(h + mounted_h, 3)
        clearances.append(("Deck above floor", fmt_dim(deck_h, unit=True), deck_h))
    wing_pieces = [p for p in job.pieces if p.role == "wing"]
    if wing_pieces:
        wing_top = round(
            max(p.origin[2] + p.size[2] for p in wing_pieces)
            + (mounted_h if casters else 0.0),
            3,
        )
        clearances.append(
            (
                "Wing top above floor" if casters else "Wing hinge Z",
                fmt_dim(wing_top, unit=True),
                wing_top,
            )
        )
    left_risers = [
        p for p in job.pieces if p.role == "riser-post" and p.origin[0] < w / 2
    ]
    right_risers = [
        p for p in job.pieces if p.role == "riser-post" and p.origin[0] >= w / 2
    ]
    if left_risers and right_risers:
        clear_x = round(
            min(p.origin[0] for p in right_risers)
            - max(p.origin[0] + p.size[0] for p in left_risers),
            3,
        )
        if clear_x > 0:
            clearances.append(("Riser clear X span", fmt_dim(clear_x, unit=True), clear_x))
    if keepouts:
        clearances.append(("Keep-outs cleared", f"{len(keepouts)} envelopes", None))

    if clearances:
        text(900, 672, "KEY CLEARANCES", "head")
        line(900, 682, 1287, 682)
        for j, (label, val_text, mm_val) in enumerate(clearances[:4]):
            cy = 703 + 23 * j
            text(900, cy, label, "clear-label")
            if mm_val is not None:
                text(
                    1287,
                    cy,
                    val_text,
                    "clear-val",
                    "end",
                    data_mm_val=f"{mm_val:g}",
                    data_mm_unit="in",
                )
            else:
                text(1287, cy, val_text, "clear-val", "end")
            line(900, cy + 7, 1287, cy + 7)
        note_y = max(760, 703 + 23 * len(clearances[:4]) + 10)
        text(900, min(note_y, 798), "Use assembly.pdf for exploded views.", "note")
        text(900, min(note_y + 22, 820), "Verify drilling on the actual hardware.", "note")
    else:
        text(900, 682, "Use assembly.pdf for exploded views.", "note")
        text(900, 709, "Verify drilling on the actual hardware.", "note")
    line(32, 832, 1287, 832)
    text(
        32,
        868,
        "Reference views at independent scales. Drill and joint locations are specified in operations.csv and machining.dxf.",
        "note",
    )
    text(1287, 868, "DO NOT SCALE", "head", "end")
    return ("".join(page) + "</svg>").encode()
