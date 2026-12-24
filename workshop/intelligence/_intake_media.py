"""Media validation, decoding, PDF/SVG extraction, calibration, and private storage for intake."""

from __future__ import annotations

import base64
import hashlib
import io
import math
import os
import re
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from .. import _stateio, core
from ..parts.catalog import require
from ..review import records
from ._providers import DATA_URL_RE, decode_data_url

MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # 12 MiB decoded limit
MAX_REFERENCES = 12
MAX_PIXELS = 24_000_000
DEMO_STORE_MAX = 16
ALLOWED_MIMES = (
    "image/png",
    "image/jpeg",
    "image/webp",
    "application/pdf",
    "image/svg+xml",
)
_EXT_FOR_MIME = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "application/pdf": "pdf",
    "image/svg+xml": "svg",
}
_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")
_SVG_UNSAFE_RE = re.compile(
    r"<!doctype|<!entity|<script\b|javascript:|<foreignobject\b|\bon[a-z]+\s*=|https?://",
    re.IGNORECASE,
)


def _atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    if mode == 0o600:
        _stateio.write_atomic_0600(path, data)
        return
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        tmp.write_bytes(data)
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _ensure_regular_dir(path: Path, *, mode: int = 0o700) -> Path:
    if mode == 0o700:
        return _stateio.ensure_regular_dir(path, exist_ok=False)
    if path.exists() or path.is_symlink() or path.is_junction():
        records.regular(path, True)
    else:
        path.mkdir(mode=mode)
    return path


def _ensure_capture_dir(project_folder: Path) -> Path:
    records.regular(project_folder, True)
    refs_dir = _ensure_regular_dir(project_folder / "references")
    return _ensure_regular_dir(refs_dir / "capture")


def _normalize_mime(mime_type: object) -> str:
    require(isinstance(mime_type, str) and bool(mime_type.strip()), "Supply a valid mime_type.")
    norm = mime_type.strip().lower().split(";", 1)[0]
    if norm == "image/jpg":
        norm = "image/jpeg"
    require(
        norm in ALLOWED_MIMES,
        f"Unsupported file type {norm!r}. Upload PNG, JPEG, WebP, PDF, or SVG.",
    )
    return norm


def _decode_upload(data_url: object, mime_type: object, filename: object) -> tuple[str, str, bytes]:
    require(isinstance(filename, str) and bool(filename.strip()), "Supply a filename.")
    clean_name = Path(filename.strip().replace("\\", "/")).name[:120] or "upload"
    mime = _normalize_mime(mime_type)
    require(isinstance(data_url, str) and bool(data_url.strip()), "Supply a data_url.")
    mime, raw = decode_data_url(
        data_url,
        max_url_bytes=18_000_000,
        max_bytes=MAX_UPLOAD_BYTES,
        expected_mime=mime,
        allowed_mimes=ALLOWED_MIMES,
        strip_ws=True,
        sniff=False,
    )

    if mime == "application/pdf":
        require(raw.startswith(b"%PDF-"), "Uploaded file is not a valid PDF document.")
    elif mime == "image/png":
        require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "Uploaded file is not a valid PNG image.")
    elif mime == "image/jpeg":
        require(raw.startswith(b"\xff\xd8\xff"), "Uploaded file is not a valid JPEG image.")
    elif mime == "image/webp":
        require(
            raw.startswith(b"RIFF") and len(raw) >= 12 and raw[8:12] == b"WEBP",
            "Uploaded file is not a valid WebP image.",
        )
    elif mime == "image/svg+xml":
        require(len(raw) <= 4 * 1024 * 1024, "SVG upload exceeds 4 MiB limit.")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("SVG upload must be valid UTF-8.") from exc
        require(
            not _SVG_UNSAFE_RE.search(text),
            "SVG contains disallowed scripts, entities, or external links.",
        )
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            raise ValueError("Malformed SVG XML.") from exc
        require(root.tag.lower().endswith("svg"), "Uploaded XML is not an SVG root element.")

    return clean_name, mime, raw


def _validate_raster_and_png(raw: bytes, mime: str) -> tuple[bytes, int, int]:
    from PIL import Image

    prev_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(io.BytesIO(raw)) as im:
            w, h = im.size
            require(
                w >= 1 and h >= 1 and w * h <= MAX_PIXELS,
                "Image must be between 1×1 and 24 megapixels.",
            )
            require(
                getattr(im, "n_frames", 1) == 1,
                "Animated images are not supported. Supply a single still image.",
            )
            im.load()
            if mime == "image/png":
                return raw, w, h
            buf = io.BytesIO()
            im.convert("RGBA" if "A" in im.getbands() else "RGB").save(buf, format="PNG")
            return buf.getvalue(), w, h
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("Corrupt or unreadable image upload.") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max


def _extract_pdf(raw: bytes, page: int) -> tuple[bytes, int, int, list[str]]:
    require(
        isinstance(page, int) and type(page) is not bool and 1 <= page <= 500,
        "PDF page must be a positive integer.",
    )
    lines: list[str] = []
    png_bytes: bytes | None = None
    width = 1200
    height = 900

    try:
        import pypdfium2 as pdfium

        try:
            with pdfium.PdfDocument(raw) as doc:
                require(1 <= page <= len(doc), f"PDF page {page} out of range (1..{len(doc)}).")
                pg = doc[page - 1]
                pw, ph = pg.get_size()
                require(0 < pw <= 50000 and 0 < ph <= 50000, "Invalid PDF page size.")
                scale = min(
                    2.5,
                    math.sqrt((23_000_000) / max(pw * ph, 1.0)),
                    3200.0 / max(pw, ph, 1.0),
                )
                bitmap = pg.render(scale=max(0.5, scale))
                try:
                    pil_im = bitmap.to_pil()
                    width, height = pil_im.size
                    buf = io.BytesIO()
                    pil_im.save(buf, format="PNG")
                    png_bytes = buf.getvalue()
                finally:
                    bitmap.close()
                textpage = pg.get_textpage()
                lines.extend(
                    ln.strip()
                    for ln in textpage.get_text_range().splitlines()
                    if ln.strip()
                )
        except pdfium.PdfiumError as exc:
            raise ValueError("Could not read the uploaded PDF.") from exc
    except ImportError:
        pass

    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        require(1 <= page <= len(reader.pages), f"PDF page {page} out of range (1..{len(reader.pages)}).")
        extracted = reader.pages[page - 1].extract_text() or ""
        for ln in extracted.splitlines():
            clean = ln.strip()
            if clean and clean not in lines:
                lines.append(clean)
    except ImportError:
        if png_bytes is None:
            raise ValueError("PDF support requires pypdfium2 or pypdf.") from None
    except ValueError:
        raise
    except Exception as exc:
        if png_bytes is None:
            raise ValueError("Could not parse the uploaded PDF.") from exc

    if png_bytes is None:
        from PIL import Image, ImageDraw

        im = Image.new("RGB", (width, height), (248, 247, 243))
        draw = ImageDraw.Draw(im)
        draw.rectangle((24, 24, width - 24, height - 24), outline=(40, 60, 70), width=3)
        for idx, line in enumerate(lines[:18]):
            draw.text((48, 48 + idx * 36), line[:90], fill=(20, 40, 50))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        png_bytes = buf.getvalue()

    return png_bytes, width, height, lines


def _extract_svg(raw: bytes) -> tuple[bytes, int, int, list[str]]:
    from PIL import Image, ImageDraw

    text = raw.decode("utf-8-sig")
    root = ET.fromstring(text)
    lines: list[str] = []
    for elem in root.iter():
        if elem.text and elem.text.strip():
            lines.append(elem.text.strip())

    def _num_attr(val: str | None, default: float) -> float:
        if not val:
            return default
        m = re.match(r"[-+]?\d+(?:\.\d+)?", val.strip())
        return float(m.group(0)) if m else default

    vb = root.attrib.get("viewBox")
    vx, vy, vw, vh = (
        0.0,
        0.0,
        _num_attr(root.attrib.get("width"), 800.0),
        _num_attr(root.attrib.get("height"), 600.0),
    )
    if vb:
        parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
            vx, vy, vw, vh = parts

    scale = max(min(1200.0 / max(vw, 1.0), 900.0 / max(vh, 1.0), 4.0), 0.2)
    pw = max(64, min(2400, int(round(vw * scale))))
    ph = max(64, min(2400, int(round(vh * scale))))
    im = Image.new("RGB", (pw, ph), (255, 255, 255))
    draw = ImageDraw.Draw(im)

    def _tx(x: float, y: float) -> tuple[float, float]:
        return (x - vx) * scale, (y - vy) * scale

    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "rect":
            x = _num_attr(elem.attrib.get("x"), 0.0)
            y = _num_attr(elem.attrib.get("y"), 0.0)
            rw = _num_attr(elem.attrib.get("width"), 0.0)
            rh = _num_attr(elem.attrib.get("height"), 0.0)
            if rw > 0 and rh > 0:
                p0 = _tx(x, y)
                p1 = _tx(x + rw, y + rh)
                draw.rectangle((p0[0], p0[1], p1[0], p1[1]), outline=(20, 40, 50), width=3)
        elif tag == "circle":
            cx = _num_attr(elem.attrib.get("cx"), 0.0)
            cy = _num_attr(elem.attrib.get("cy"), 0.0)
            r = _num_attr(elem.attrib.get("r"), 0.0)
            if r > 0:
                p0 = _tx(cx - r, cy - r)
                p1 = _tx(cx + r, cy + r)
                draw.ellipse((p0[0], p0[1], p1[0], p1[1]), outline=(20, 40, 50), width=3)
        elif tag == "line":
            x1 = _num_attr(elem.attrib.get("x1"), 0.0)
            y1 = _num_attr(elem.attrib.get("y1"), 0.0)
            x2 = _num_attr(elem.attrib.get("x2"), 0.0)
            y2 = _num_attr(elem.attrib.get("y2"), 0.0)
            draw.line((*_tx(x1, y1), *_tx(x2, y2)), fill=(20, 40, 50), width=3)
        elif tag in ("polygon", "polyline"):
            pts_raw = re.findall(r"[-+]?\d+(?:\.\d+)?", elem.attrib.get("points", ""))
            pts = [
                _tx(float(pts_raw[i]), float(pts_raw[i + 1]))
                for i in range(0, len(pts_raw) - 1, 2)
            ]
            if len(pts) >= 2:
                if tag == "polygon":
                    pts.append(pts[0])
                draw.line(pts, fill=(20, 40, 50), width=3)

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue(), pw, ph, lines


def _parse_calibration(calibration: object, img_w: int, img_h: int) -> dict | None:
    if calibration is None:
        return None
    require(isinstance(calibration, dict), "calibration must be an object.")
    p1 = calibration.get("p1")
    p2 = calibration.get("p2")
    span = calibration.get("span_mm")
    require(
        isinstance(p1, (list, tuple))
        and len(p1) == 2
        and isinstance(p2, (list, tuple))
        and len(p2) == 2,
        "calibration requires p1: [x, y] and p2: [x, y].",
    )
    x1, y1 = float(p1[0]), float(p1[1])
    x2, y2 = float(p2[0]), float(p2[1])
    require(
        all(math.isfinite(v) for v in (x1, y1, x2, y2)),
        "calibration coordinates must be finite numbers.",
    )
    require(
        isinstance(span, (int, float))
        and type(span) is not bool
        and math.isfinite(float(span))
        and 0.1 <= float(span) <= 100_000.0,
        "calibration.span_mm must be between 0.1 and 100000.",
    )
    px_dist = math.hypot(x2 - x1, y2 - y1)
    require(px_dist >= 1.0, "Calibration reference points must be at least 1 pixel apart.")
    mm_per_px = float(span) / px_dist
    return {
        "p1": [x1, y1],
        "p2": [x2, y2],
        "span_mm": float(span),
        "px_dist": px_dist,
        "mm_per_px": mm_per_px,
        "image_size_px": [img_w, img_h],
    }


def _try_trace_silhouette(png_bytes: bytes, mm_per_px: float) -> tuple[dict | None, list[str]]:
    """Run capture.image.trace cleanly on calibrated rasters; fall back gracefully on photos."""
    try:
        from ..capture import image as cap_image
    except ImportError:
        return None, []
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "ref.png"
        path.write_bytes(png_bytes)
        try:
            return cap_image.trace(path, mm_per_px=mm_per_px), []
        except ValueError:
            pass
        try:
            return cap_image.trace(path, mm_per_px=mm_per_px, invert=True), []
        except ValueError as exc:
            return None, [f"Silhouette trace fell back to bounding estimate: {exc}"]


def _save_private_reference(
    intake_id: str,
    ext: str,
    mime: str,
    filename: str,
    raw: bytes,
    *,
    project_folder: Path | None,
    home: Path | None,
    demo: bool,
    demo_store: dict | None,
) -> None:
    if project_folder is not None:
        cap_dir = _ensure_capture_dir(project_folder)
        _atomic_write_bytes(cap_dir / f"{intake_id}.{ext}", raw)
        return

    if demo:
        if demo_store is not None:
            while len(demo_store) >= DEMO_STORE_MAX:
                demo_store.pop(next(iter(demo_store)))
            demo_store[intake_id] = {
                "filename": filename,
                "ext": ext,
                "mime": mime,
                "bytes": raw,
            }
        return

    root = home if home is not None else core.data_root()
    records.regular(root, True)
    cad_dir = _ensure_regular_dir(root / ".cad")
    intake_dir = _ensure_regular_dir(cad_dir / "intake")
    _atomic_write_bytes(intake_dir / f"{intake_id}.{ext}", raw)


def attach_intake_to_project(
    intake_id: str | None,
    project_folder: Path,
    *,
    home: Path | None = None,
    demo: bool = False,
    demo_store: dict | None = None,
) -> Path | None:
    """Copy a previously uploaded intake reference into projects/<name>/references/capture/."""
    if not isinstance(intake_id, str) or not intake_id.strip():
        return None
    clean_id = intake_id.strip()
    require(_SAFE_ID_RE.fullmatch(clean_id) is not None, "Invalid intake_id.")
    records.regular(project_folder, True)

    raw_bytes: bytes | None = None
    ext: str | None = None
    if demo and demo_store is not None and clean_id in demo_store:
        entry = demo_store[clean_id]
        raw_bytes = entry["bytes"]
        ext = entry["ext"]
    elif not demo:
        root = home if home is not None else core.data_root()
        intake_dir = root / ".cad" / "intake"
        if intake_dir.is_dir() and not intake_dir.is_symlink() and not intake_dir.is_junction():
            for cand_ext in ("png", "jpg", "webp", "pdf", "svg"):
                cand = intake_dir / f"{clean_id}.{cand_ext}"
                if cand.exists() or cand.is_symlink():
                    records.regular(cand)
                    raw_bytes = cand.read_bytes()
                    ext = cand_ext
                    break

    if raw_bytes is None or ext is None:
        return None

    cap_dir = _ensure_capture_dir(project_folder)
    dest = cap_dir / f"{clean_id}.{ext}"
    _atomic_write_bytes(dest, raw_bytes)
    return dest


def _reference_sheet(primary_png: bytes, extras: list[dict], total_bytes: int, *,
                     text_views: list[tuple[int, list[str]]] | None = None) -> tuple[bytes, list[tuple[str, str, bytes]]]:
    """Validate every secondary view before saving. Only the first view has a scale."""
    from PIL import Image, ImageDraw, ImageOps

    require(isinstance(extras, list) and len(extras) < MAX_REFERENCES, "Choose up to 12 references.")
    count = 1 + len(extras)
    columns = math.ceil(math.sqrt(count))
    rows = math.ceil(count / columns)
    # Keep fine print legible in the frequent photo + plan case, within the
    # pixel budget of the existing four-view sheet. Do not upscale small inputs.
    size = 1280 if count == 2 else 1920 // columns
    sheet = Image.new("RGB", (size * columns, size * rows), (244, 246, 245))
    draw = ImageDraw.Draw(sheet)
    references: list[tuple[str, str, bytes]] = []

    def tile(index: int, png: bytes) -> None:
        x, y = (index % columns) * size, (index // columns) * size
        with Image.open(io.BytesIO(png)) as im:
            im.thumbnail((size - 16, size - 42))
            thumb = ImageOps.exif_transpose(im).convert("RGBA")
            sheet.paste(
                thumb,
                (x + (size - thumb.width) // 2, y + 28 + (size - 30 - thumb.height) // 2),
                thumb,
            )
        draw.text(
            (x + 8, y + 7),
            "View 1 (main)" if index == 0 else f"View {index + 1}",
            fill=(29, 68, 60),
            font_size=16,
        )

    tile(0, primary_png)
    for index, item in enumerate(extras, 1):
        require(
            isinstance(item, dict) and set(item) == {"data_url", "mime_type", "filename"},
            "Supply a filename, MIME type and data URL for each reference.",
        )
        name, mime, raw = _decode_upload(item["data_url"], item["mime_type"], item["filename"])
        total_bytes += len(raw)
        require(total_bytes <= MAX_UPLOAD_BYTES, "Choose up to 12 MiB of references per build.")
        lines = []
        if mime == "application/pdf":
            png, _, _, lines = _extract_pdf(raw, 1)
        elif mime == "image/svg+xml":
            png, _, _, lines = _extract_svg(raw)
        else:
            png = _validate_raster_and_png(raw, mime)[0]
        if lines and text_views is not None:
            text_views.append((index + 1, [line[:200] for line in lines[:100]]))
        tile(index, png)
        references.append((name, mime, raw))
    buf = io.BytesIO()
    sheet.save(buf, format="PNG")
    return buf.getvalue(), references


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_image_mime_from_data_url(data_url: str) -> str:
    m = DATA_URL_RE.fullmatch(data_url.strip())
    require(m is not None, "image_data_url must be a base64 image data URL.")
    img_mime = "image/jpeg" if m.group(1).lower() == "image/jpg" else m.group(1).lower()
    require(
        img_mime in ("image/png", "image/jpeg", "image/webp"),
        "Photoreal image must be PNG, JPEG, or WebP.",
    )
    return img_mime
