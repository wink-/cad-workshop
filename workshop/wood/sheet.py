"""Aligned elevations from the same workpiece origins as the STEP assembly."""

from html import escape


def sheet(job, d):
    w, depth, h = [d[k + "_mm"] for k in ("width", "depth", "height")]
    base = [w, depth, h]
    lo = [min(0.0, *(p.origin[i] for p in job.pieces)) for i in range(3)]
    hi = [max(base[i], *(p.origin[i] + p.size[i] for p in job.pieces)) for i in range(3)]
    spans = [hi[i] - lo[i] for i in range(3)]
    ink = "#153b40"
    page = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1320" height="900" viewBox="0 0 1320 900">',
        '<rect width="1320" height="900" fill="#fbfaf6"/>',
        '<rect width="1320" height="100" fill="#143b3f"/>',
        "<style>text{font:17px Arial,sans-serif;fill:#173b41} .note{font-size:15px;fill:#527075}.light{fill:white}.head{font-weight:bold;letter-spacing:2px;font-size:15px}.value{font-weight:bold;font-size:23px}.dim{fill:#a14c24;font-weight:bold;font-size:16px}</style>",
    ]

    def text(x, y, s, cls="", align="start"):
        page.append(
            f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{align}">{escape(str(s))}</text>'
        )

    def line(x, y, u, v, c="#c8d4cf"):
        page.append(f'<path d="M{x},{y} L{u},{v}" stroke="{c}" fill="none"/>')

    text(32, 35, "CAD WORKSHOP   /   WOOD   /   " + d["family"].upper(), "light head")
    text(32, 76, d["name"], "light value")
    text(1287, 36, "ASSEMBLY REVIEW    /    MM", "light head", "end")
    text(1287, 76, f"{w:g} × {depth:g} × {h:g}", "light value", "end")

    def view(label, a, b, c, reverse, box):
        x, y, xmax, ymax = box
        text(x, y + 18, label, "head")
        line(x, y + 31, xmax, y + 31)
        dx, dy = spans[a], spans[b]
        width = xmax - x - 88
        height = ymax - y - 94
        scale = min(width / dx, height / dy)
        x0 = x + 53 + (width - dx * scale) / 2
        y0 = y + 50 + (height + dy * scale) / 2
        x1 = x0 + dx * scale
        y1 = y0 - dy * scale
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
            page.append(
                f'<rect x="{u:g}" y="{v:g}" width="{p.size[a] * scale:g}" height="{p.size[b] * scale:g}" fill="{color}" stroke="{ink}" stroke-width="1.1"/>'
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
        edge = "#a14c24"
        line(x0, y0 + 10, x1, y0 + 10, edge)
        line(x0 - 12, y0, x0 - 12, y1, edge)
        for xx in [x0, x1]:
            line(xx, y0 + 5, xx, y0 + 15, edge)
        for yy in [y0, y1]:
            line(x0 - 17, yy, x0 - 7, yy, edge)
        text((x0 + x1) / 2, y0 + 32, f"{dx:g}", "dim", "middle")
        page.append(
            f'<text class="dim" transform="translate({x0 - 23} {(y0 + y1) / 2}) rotate(-90)" text-anchor="middle">{dy:g}</text>'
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
        text(900, 552 + 45 * i, title)
        text(1287, 552 + 45 * i, n, "value", "end")
        line(900, 565 + 45 * i, 1287, 565 + 45 * i)
    text(900, 751, "Use assembly.pdf for exploded views.", "note")
    text(900, 778, "Verify drilling on the actual hardware.", "note")
    line(32, 832, 1287, 832)
    text(
        32,
        868,
        "Reference views at independent scales. Drill and joint locations are specified in operations.csv and machining.dxf.",
        "note",
    )
    text(1287, 868, "DO NOT SCALE", "head", "end")
    return ("".join(page) + "</svg>").encode()
