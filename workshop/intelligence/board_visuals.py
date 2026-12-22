"""Extract and optionally rasterize shop-packet SVG visuals for review board packets.

Works offline with zero external dependencies for SVG extraction. When
`rsvg-convert` is installed, renders crisp PNG sheets (bounded width/bytes)
suitable for multimodal vision reviewers.
"""

from __future__ import annotations

import hashlib
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from html import escape
from pathlib import Path

_SVG_RE = re.compile(r"<svg\b[^>]*>.*?</svg>", re.DOTALL | re.IGNORECASE)
_VIEWBOX_RE = re.compile(
    r'viewBox\s*=\s*["\']\s*([0-9.eE+-]+)[,\s]+([0-9.eE+-]+)[,\s]+([0-9.eE+-]+)[,\s]+([0-9.eE+-]+)\s*["\']',
    re.IGNORECASE,
)
_LABEL_RE = re.compile(r'aria-label\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
_OPEN_TAG_RE = re.compile(r"^<svg\b[^>]*>", re.IGNORECASE)
_ASM_ROW_RE = re.compile(
    r'<tr[^>]*data-part="([^"]+)"[^>]*>.*?<span[^>]*class="badge"[^>]*>\s*(\d{2})\s*</span>',
    re.DOTALL | re.IGNORECASE,
)
_BADGE_IN_SVG_RE = re.compile(r">\s*(\d{2})\s*</text>")

MAX_PNG_SHEETS = 8
MAX_PNG_WIDTH = 1280
MAX_SINGLE_PNG_BYTES = 1_200_000
MAX_TOTAL_PNG_BYTES = 4_000_000


def _optimize_png(png_bytes: bytes, *, max_dim: int = 1280) -> bytes:
    """Compress vector CAD line-art PNGs via 64-color palette quantization when Pillow is available."""
    try:
        import io
        from PIL import Image

        im = Image.open(io.BytesIO(png_bytes))
        if max(im.size) > max_dim:
            im.thumbnail((max_dim, max_dim))
        if im.mode != "P":
            im = im.convert("RGB").quantize(colors=64)
        buf = io.BytesIO()
        im.save(buf, format="PNG", optimize=True)
        out = buf.getvalue()
        return out if out.startswith(b"\x89PNG") and len(out) < len(png_bytes) else png_bytes
    except Exception:
        return png_bytes


@dataclass(frozen=True)
class VisualSheet:
    id: str
    kind: str
    label: str
    svg_name: str
    svg_bytes: bytes
    png_name: str | None
    png_bytes: bytes | None
    width_px: int | None
    height_px: int | None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.svg_bytes).hexdigest()

    def manifest(self, prefix: str = "visuals") -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "svg": f"{prefix}/{self.svg_name}",
            "png": f"{prefix}/{self.png_name}" if self.png_name and self.png_bytes else None,
            "sha256": self.sha256,
            "svg_bytes": len(self.svg_bytes),
            "png_bytes": len(self.png_bytes) if self.png_bytes else 0,
            "width_px": self.width_px,
            "height_px": self.height_px,
        }


def _extract_svgs(html_text: str) -> list[tuple[str, str]]:
    out = []
    for match in _SVG_RE.finditer(html_text):
        svg = match.group(0)
        lbl_match = _LABEL_RE.search(svg)
        label = lbl_match.group(1).strip() if lbl_match else f"diagram-{len(out) + 1}"
        out.append((label, svg))
    return out


def _svg_viewbox(svg: str) -> tuple[float, float, float, float]:
    m = _VIEWBOX_RE.search(svg)
    if m:
        return tuple(float(m.group(i)) for i in range(1, 5))  # type: ignore[return-value]
    w_m = re.search(r'\bwidth\s*=\s*["\']([0-9.]+)', svg)
    h_m = re.search(r'\bheight\s*=\s*["\']([0-9.]+)', svg)
    return (0.0, 0.0, float(w_m.group(1)) if w_m else 800.0, float(h_m.group(1)) if h_m else 400.0)


def _inner_svg_content(svg: str) -> str:
    open_m = _OPEN_TAG_RE.search(svg)
    if not open_m:
        return svg
    end = svg.rfind("</svg>")
    if end == -1:
        return svg
    return svg[open_m.end() : end]


def _ensure_standalone_svg(svg: str, title: str | None = None) -> bytes:
    if 'xmlns="' not in svg[:200] and "xmlns='" not in svg[:200]:
        svg = svg.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    if title:
        _, _, w, h = _svg_viewbox(svg)
        pad = 28
        wrapped = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(round(w))}" '
            f'height="{int(round(h + pad))}" viewBox="0 0 {w:g} {h + pad:g}">'
            f'<rect width="100%" height="100%" fill="#ffffff"/>'
            f'<text x="12" y="19" font-family="system-ui,sans-serif" font-size="14" '
            f'font-weight="700" fill="#163036">{escape(title)}</text>'
            f'<svg x="0" y="{pad}" width="{w:g}" height="{h:g}" '
            f'viewBox="0 0 {w:g} {h:g}">{_inner_svg_content(svg)}</svg></svg>'
        )
        return wrapped.encode("utf8")
    return svg.encode("utf8")


def _wrap_legend(entries: list[str], max_chars: int = 118) -> list[str]:
    lines: list[str] = []
    cur = ""
    for item in entries:
        sep = "  ·  " if cur else ""
        if cur and len(cur) + len(sep) + len(item) > max_chars:
            lines.append(cur)
            cur = item
        else:
            cur = f"{cur}{sep}{item}"
    if cur:
        lines.append(cur)
    return lines


def _compose_cut_plan_svg(
    items: list[tuple[str, str]],
    stock_meta: dict[str, str] | None = None,
    shop_meta: dict[str, list[str]] | None = None,
) -> bytes:
    """Stack cut-map SVGs vertically into one clean sheet with per-blank part legends."""
    pad = 16
    label_h = 20
    header_h = 38
    legend_line_h = 15
    max_w = 960.0
    placed = []
    y = header_h
    for label, svg in items:
        vx, vy, vw, vh = _svg_viewbox(svg)
        inner_w = max_w - 2 * pad
        scale = min(1.0, inner_w / max(vw, 1.0)) if vw > inner_w else (inner_w / max(vw, 1.0))
        # Clamp tall 2D sheet SVGs so they stay balanced next to linear boards.
        disp_w = vw * scale
        disp_h = vh * scale
        if disp_h > 420.0:
            shrink = 420.0 / disp_h
            disp_w *= shrink
            disp_h *= shrink
        display_label = f"{label} · {stock_meta[label]}" if stock_meta and label in stock_meta else label
        legend_lines = _wrap_legend(shop_meta[label]) if shop_meta and label in shop_meta else []
        placed.append((display_label, svg, (vx, vy, vw, vh), pad, y + label_h, disp_w, disp_h, legend_lines))
        y += label_h + disp_h + (len(legend_lines) * legend_line_h + 6 if legend_lines else 0) + 14
    total_h = max(y + 8, 120.0)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(round(max_w))}" '
        f'height="{int(round(total_h))}" viewBox="0 0 {max_w:g} {total_h:g}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<rect x="0" y="0" width="100%" height="32" fill="#163036"/>',
        f'<text x="{pad}" y="21" font-family="system-ui,sans-serif" font-size="14" '
        f'font-weight="700" fill="#ffffff">Cut Plan Maps ({len(items)} stock blanks)</text>',
    ]
    for label, svg, (vx, vy, vw, vh), px, py, dw, dh, legend_lines in placed:
        parts.append(
            f'<text x="{px}" y="{py - 5:g}" font-family="ui-monospace,monospace" '
            f'font-size="12" font-weight="700" fill="#006e63">{escape(label)}</text>'
        )
        parts.append(
            f'<svg x="{px:g}" y="{py:g}" width="{dw:g}" height="{dh:g}" '
            f'viewBox="{vx:g} {vy:g} {vw:g} {vh:g}">{_inner_svg_content(svg)}</svg>'
        )
        ly = py + dh + 13
        for line in legend_lines:
            parts.append(
                f'<text x="{px}" y="{ly:g}" font-family="ui-monospace,monospace" '
                f'font-size="10.5" fill="#3a5258">{escape(line)}</text>'
            )
            ly += legend_line_h
    parts.append("</svg>")
    return "".join(parts).encode("utf8")


def _extract_assembly_badges(asm_html: str) -> dict[str, str]:
    """Return {badge_number: part_id} from assembly.html part-row tables."""
    mapping: dict[str, str] = {}
    for pid, badge in _ASM_ROW_RE.findall(asm_html):
        mapping[badge] = pid
    return mapping


def _compose_plate_grid_svg(
    items: list[tuple[str, str]],
    sheet_idx: int,
    total_sheets: int,
    badge_map: dict[str, str] | None = None,
) -> bytes:
    """Arrange up to 6 assembly plates in a crisp 2-column grid with a numbered parts legend."""
    cols = 2
    rows = math.ceil(len(items) / cols)
    cell_w, cell_h = 620.0, 400.0
    pad = 16.0
    header_h = 36.0
    label_h = 22.0
    legend_entries: list[str] = []
    if badge_map:
        seen_badges = sorted(
            {
                b
                for _, svg in items
                for b in _BADGE_IN_SVG_RE.findall(svg)
                if b in badge_map
            }
        )
        legend_entries = [f"{b} {badge_map[b]}" for b in seen_badges]
    legend_lines = _wrap_legend(legend_entries, max_chars=145)
    legend_h = len(legend_lines) * 18.0 + 28.0 if legend_lines else 0.0
    total_w = cols * cell_w + (cols + 1) * pad
    total_h = header_h + rows * (cell_h + label_h) + (rows + 1) * pad + legend_h
    title = (
        f"Assembly Plates (sheet {sheet_idx}/{total_sheets})"
        if total_sheets > 1
        else "Assembly Plates"
    )
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(round(total_w))}" '
        f'height="{int(round(total_h))}" viewBox="0 0 {total_w:g} {total_h:g}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<rect x="0" y="0" width="100%" height="32" fill="#163036"/>',
        f'<text x="{pad:g}" y="21" font-family="system-ui,sans-serif" font-size="14" '
        f'font-weight="700" fill="#ffffff">{escape(title)}</text>',
    ]
    for idx, (label, svg) in enumerate(items):
        r, c = divmod(idx, cols)
        x = pad + c * (cell_w + pad)
        y = header_h + pad + r * (cell_h + label_h + pad)
        vx, vy, vw, vh = _svg_viewbox(svg)
        parts.append(
            f'<rect x="{x:g}" y="{y:g}" width="{cell_w:g}" height="{cell_h + label_h:g}" '
            f'rx="6" fill="#fbfaf6" stroke="#d1dde0" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{x + 10:g}" y="{y + 16:g}" font-family="system-ui,sans-serif" '
            f'font-size="12.5" font-weight="700" fill="#006e63">{escape(label)}</text>'
        )
        parts.append(
            f'<svg x="{x + 6:g}" y="{y + label_h + 2:g}" width="{cell_w - 12:g}" '
            f'height="{cell_h - 8:g}" viewBox="{vx:g} {vy:g} {vw:g} {vh:g}" '
            f'preserveAspectRatio="xMidYMid meet">{_inner_svg_content(svg)}</svg>'
        )
    if legend_lines:
        ly_top = header_h + rows * (cell_h + label_h) + (rows + 1) * pad
        parts.append(
            f'<rect x="{pad:g}" y="{ly_top:g}" width="{total_w - 2 * pad:g}" '
            f'height="{legend_h - 10:g}" rx="6" fill="#eef4f2" stroke="#d1dde0" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{pad + 12:g}" y="{ly_top + 17:g}" font-family="system-ui,sans-serif" '
            f'font-size="11.5" font-weight="700" fill="#163036">Parts legend (on this sheet):</text>'
        )
        ly = ly_top + 34.0
        for line in legend_lines:
            parts.append(
                f'<text x="{pad + 12:g}" y="{ly:g}" font-family="ui-monospace,monospace" '
                f'font-size="11" fill="#2c454c">{escape(line)}</text>'
            )
            ly += 18.0
    parts.append("</svg>")
    return "".join(parts).encode("utf8")


def _png_dimensions(png_bytes: bytes) -> tuple[int | None, int | None]:
    if len(png_bytes) >= 24 and png_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        w = int.from_bytes(png_bytes[16:20], "big")
        h = int.from_bytes(png_bytes[20:24], "big")
        return w, h
    return None, None


def _rasterize_svg(svg_bytes: bytes, *, max_width: int = MAX_PNG_WIDTH) -> bytes | None:
    tool = shutil.which("rsvg-convert")
    if not tool:
        return None
    try:
        proc = subprocess.run(
            [tool, "--background-color=white", f"--width={max_width}", "--keep-aspect-ratio", "-f", "png"],
            input=svg_bytes,
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not proc.stdout.startswith(b"\x89PNG"):
        return None
    data = _optimize_png(proc.stdout)
    if len(data) <= MAX_SINGLE_PNG_BYTES:
        return data
    # Re-render narrower once if the PNG exceeded the single-image budget.
    if max_width > 960:
        return _rasterize_svg(svg_bytes, max_width=960)
    return data


def rasterizer_available() -> bool:
    return bool(shutil.which("rsvg-convert"))


def extract_visuals(
    rec_files: dict[str, bytes],
    cut_dir: Path | None = None,
    *,
    rec_dir: Path | None = None,
    stock_meta: dict[str, str] | None = None,
    shop_meta: dict[str, list[str]] | None = None,
    render_png: bool = True,
) -> list[VisualSheet]:
    """Extract orthographic, cut-plan, and assembly visual sheets from checked exports."""
    sheets: list[VisualSheet] = []

    def add(sid: str, kind: str, label: str, svg_bytes: bytes) -> None:
        if len(sheets) >= MAX_PNG_SHEETS:
            return
        png_bytes = _rasterize_svg(svg_bytes) if render_png else None
        w, h = _png_dimensions(png_bytes) if png_bytes else (None, None)
        sheets.append(
            VisualSheet(
                id=sid,
                kind=kind,
                label=label,
                svg_name=f"{sid}.svg",
                svg_bytes=svg_bytes,
                png_name=f"{sid}.png" if png_bytes else None,
                png_bytes=png_bytes,
                width_px=w,
                height_px=h,
            )
        )

    # 1. Orthographic review sheet (review.svg)
    review_raw = rec_files.get("review.svg")
    if review_raw is None and rec_dir is not None and (rec_dir / "review.svg").is_file() and not (rec_dir / "review.svg").is_symlink():
        review_raw = (rec_dir / "review.svg").read_bytes()
    if review_raw:
        add("review-ortho", "ortho", "2D orthographic review sheet", _ensure_standalone_svg(review_raw.decode("utf-8-sig", errors="replace")))

    # 2. Cut plan maps (from cutting-*/cutting.html)
    if cut_dir is not None and (cut_dir / "cutting.html").is_file() and not (cut_dir / "cutting.html").is_symlink():
        cut_html = (cut_dir / "cutting.html").read_text(encoding="utf-8-sig", errors="replace")
        cut_svgs = _extract_svgs(cut_html)
        if cut_svgs:
            add(
                "cut-plan",
                "cut_plan",
                f"Cut plan maps ({len(cut_svgs)} stock blanks)",
                _compose_cut_plan_svg(cut_svgs, stock_meta=stock_meta, shop_meta=shop_meta),
            )

    # 3. Assembly plates (from assembly.html, skipping repeated mini locator insets)
    asm_raw = rec_files.get("assembly.html")
    if asm_raw is None and rec_dir is not None and (rec_dir / "assembly.html").is_file() and not (rec_dir / "assembly.html").is_symlink():
        asm_raw = (rec_dir / "assembly.html").read_bytes()
    if asm_raw:
        asm_html = asm_raw.decode("utf-8-sig", errors="replace")
        badge_map = _extract_assembly_badges(asm_html)
        plates = [
            (lbl, svg)
            for lbl, svg in _extract_svgs(asm_html)
            if lbl.lower() != "front elevation locator"
        ]
        if plates:
            chunk_size = 6
            chunks = [plates[i : i + chunk_size] for i in range(0, len(plates), chunk_size)]
            for idx, chunk in enumerate(chunks, 1):
                if len(sheets) >= MAX_PNG_SHEETS:
                    break
                sid = f"assembly-plates-{idx}"
                lbl = (
                    f"Assembly plates ({idx}/{len(chunks)}: {', '.join(c[0] for c in chunk[:3])}"
                    f"{'...' if len(chunk) > 3 else ''})"
                )
                add(
                    sid,
                    "assembly_plates",
                    lbl,
                    _compose_plate_grid_svg(chunk, idx, len(chunks), badge_map=badge_map),
                )

    return sheets


def png_attachments(sheets: list[VisualSheet]) -> list[bytes]:
    """Return bounded PNG payloads in manifest order for multimodal reviewers."""
    out: list[bytes] = []
    total = 0
    for s in sheets:
        if not s.png_bytes:
            continue
        if len(out) >= MAX_PNG_SHEETS or total + len(s.png_bytes) > MAX_TOTAL_PNG_BYTES:
            break
        out.append(s.png_bytes)
        total += len(s.png_bytes)
    return out


def render_bundle_html(packet: dict, sheets: list[VisualSheet]) -> bytes:
    """Offline visual preview HTML for inspecting the exact review-board packet."""
    name = escape(str(packet["project"]["name"]))
    fp = escape(packet["fingerprint"][:12])
    cards = []
    for s in sheets:
        src = f"visuals/{s.png_name}" if s.png_name and s.png_bytes else f"visuals/{s.svg_name}"
        cards.append(
            f'<section class="card"><h2>{escape(s.label)}</h2>'
            f'<p class="meta">{escape(s.kind)} · SVG {len(s.svg_bytes):,} B'
            f'{f" · PNG {len(s.png_bytes):,} B ({s.width_px}×{s.height_px})" if s.png_bytes else ""}'
            f' · <a href="visuals/{escape(s.svg_name)}">SVG</a>'
            f'{f" · <a href=\"visuals/{escape(s.png_name)}\">PNG</a>" if s.png_name and s.png_bytes else ""}</p>'
            f'<img src="{escape(src)}" alt="{escape(s.label)}"></section>'
        )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{name} · Review Board Packet</title>
<style>
body{{margin:0;padding:24px;background:#f4f7f6;color:#163036;font:14px/1.45 system-ui,-apple-system,sans-serif}}
header{{max-width:1280px;margin:0 auto 18px;padding:14px 18px;background:#163036;color:#fff;border-radius:10px;border-bottom:3px solid #006e63}}
header h1{{margin:0 0 4px;font-size:19px}}
header p{{margin:0;color:#c7d8dc;font-size:12.5px;font-family:ui-monospace,monospace}}
main{{max-width:1280px;margin:0 auto;display:grid;gap:16px}}
.card{{background:#fff;border:1px solid #d1dde0;border-radius:10px;padding:14px}}
.card h2{{margin:0 0 4px;font-size:15px;color:#006e63}}
.meta{{margin:0 0 10px;font-size:12px;color:#526a73;font-family:ui-monospace,monospace}}
.meta a{{color:#006e63}}
img{{display:block;max-width:100%;height:auto;border:1px solid #e4ecea;border-radius:6px;background:#fff}}
</style></head><body>
<header><h1>{name} · Independent Review Board Packet</h1>
<p>schema: {escape(packet["schema"])} · fingerprint: {fp} · skills_included: false · visuals: {len(sheets)} · packet.json included</p></header>
<main>{''.join(cards)}</main></body></html>
"""
    return html.encode("utf8")
