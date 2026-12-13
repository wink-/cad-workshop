"""Local technical drawing extraction. Never promote callouts to measurements."""

import csv
import io
import json
import math
import re
import shutil
import subprocess
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import core
from ..parts.catalog import require
from ..review import records

MAX_PIXELS = 23000000
# Keep bare integers only when the whole label is numeric or the caller supplies units.
VALUE = r"(?:\d+[ -])?\d+/\d+|(?:\d+(?:[.,]\d+)?|[.,]\d+)"
CALLOUT = re.compile(
    rf'(?:(?<![\w.])|(?=±))(?P<prefix>Ø|⌀|R|DIA\.?|±|M)?\s*(?P<value>{VALUE})\s*(?P<unit>millimet(?:re|er)s?|inches|inch|mm|cm|in|m|["″]|°)?(?![A-Za-z_0-9])',
    re.I,
)
UNITS = {"mm": 1, "in": 25.4, "cm": 10, "m": 1000}


def decimal(value):
    if "/" not in value:
        return float(value.replace(",", "."))
    parts = value.replace("-", " ").split()
    n, d = map(int, parts[-1].split("/"))
    require(d != 0, "Invalid fractional dimension")
    return (int(parts[0]) if len(parts) == 2 else 0) + n / d


def labels(text, units=None):
    for hit in CALLOUT.finditer(text):
        prefix = (hit["prefix"] or "").upper()
        unit = (hit["unit"] or "").lower()
        if (
            not prefix
            and not unit
            and not units
            and hit.group(0).strip() != text.strip()
            and not text[hit.end() :].lstrip().startswith("±")
        ):
            continue
        kind = {
            "Ø": "diameter",
            "⌀": "diameter",
            "R": "radius",
            "±": "tolerance",
            "M": "metric thread",
        }.get(prefix, "diameter" if prefix.startswith("DIA") else "dimension")
        if unit.startswith("millimet"):
            unit = "mm"
        if unit in ('"', "″", "inch", "inches"):
            unit = "in"
        if unit == "°":
            kind = "angle"
        if prefix == "M":
            unit = "mm"
        effective = unit or units
        try:
            value = decimal(hit["value"])
        except (ValueError, OverflowError):
            continue
        if not math.isfinite(value) or value > 1e8:
            continue
        yield dict(
            callout=hit.group(0).strip(),
            kind=kind,
            value=value,
            unit=effective or "unknown",
            unit_basis="explicit" if unit else "assumed" if units else "unknown",
            mm=round(value * UNITS[effective], 6) if effective in UNITS else None,
        )


def pdf_page(path, page, output=None):
    import pypdfium2 as pdfium

    try:
        with pdfium.PdfDocument(str(path)) as doc:
            require(1 <= page <= len(doc), "Invalid page number")
            pg = doc[page - 1]
            width, height = pg.get_size()
            require(0 < width <= 50000 and 0 < height <= 50000, "Invalid PDF page size")
            if output:
                scale = min(
                    3.0,
                    math.sqrt((MAX_PIXELS - 100000) / (width * height)),
                    10000 / max(width, height),
                )
                bitmap = pg.render(scale=scale)
                bitmap.to_pil().save(output, "PNG")
                bitmap.close()
                return
            textpage = pg.get_textpage()
            return textpage.get_text_range().splitlines()
    except pdfium.PdfiumError as exc:
        raise ValueError("Could not read the selected PDF page") from exc


def ocr_image(path):
    from PIL import Image

    binary = shutil.which("tesseract")
    require(
        binary,
        "Scanned text requires Tesseract OCR on PATH. Install it locally or supply a searchable PDF or DXF.",
    )
    with Image.open(path) as im:
        require(im.width * im.height <= MAX_PIXELS, "Image exceeds 24 megapixels")
        payload = io.BytesIO()
        im.convert("L").save(payload, "PNG")
    try:
        result = subprocess.run(
            [binary, "stdin", "stdout", "--psm", "11", "tsv"],
            input=payload.getvalue(),
            capture_output=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("OCR exceeded 60 seconds") from exc
    require(result.returncode == 0, "Tesseract failed. Check local language files.")
    groups = {}
    for row in csv.DictReader(
        io.StringIO(result.stdout.decode("utf8")),
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    ):
        if not row.get("text", "").strip():
            continue
        key = tuple(row[k] for k in ("block_num", "par_num", "line_num"))
        groups.setdefault(key, []).append(row)
    for rows in groups.values():
        yield (
            " ".join(r["text"] for r in rows),
            round(min(float(r["conf"]) for r in rows), 2),
            [int(rows[0][k]) for k in ("left", "top")],
        )


def dxf_rows(path, units):
    import ezdxf

    try:
        doc = ezdxf.readfile(path)
    except ezdxf.DXFError as exc:
        raise ValueError("Unreadable DXF") from exc
    known = {1: "in", 4: "mm", 5: "cm", 6: "m"}.get(doc.units)
    for entity in doc.modelspace():
        typ = entity.dxftype()
        origin = f"{typ} {entity.dxf.handle}"
        if typ == "DIMENSION":
            dimtype = entity.dxf.dimtype & 15
            annotation = entity.dxf.get("text", "")
            if dimtype in (0, 1, 3, 4):
                value = entity.get_measurement()
                length_unit = known or units
                if isinstance(value, (float, int)) and math.isfinite(value):
                    yield dict(
                        callout=f"{value:g}",
                        kind={3: "diameter", 4: "radius"}.get(dimtype, "dimension"),
                        value=value,
                        unit=length_unit or "unknown",
                        unit_basis="DXF"
                        if known
                        else "assumed"
                        if units
                        else "unknown",
                        mm=round(value * UNITS[length_unit], 6)
                        if length_unit
                        else None,
                        method="DXF geometry",
                        location=origin,
                        text=annotation,
                    )
            if annotation in ("", "<>", " "):
                continue
        elif typ in ("TEXT", "MTEXT"):
            annotation = entity.plain_text()
        else:
            continue
        for row in labels(annotation.replace("%%c", "Ø"), units or known):
            yield dict(**row, method="DXF label", location=origin, text=annotation)


def extract(path, *, units=None, page=1, ocr="auto"):
    suffix = path.suffix.lower()
    require(
        page >= 1 and (page == 1 or suffix == ".pdf"), "Select a valid page on a PDF"
    )
    require(
        suffix.lower()
        in (".pdf", ".dxf", ".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tiff", ".tif"),
        "Use a PDF, DXF, or raster drawing",
    )
    if suffix == ".dxf":
        return list(dxf_rows(path, units))
    if suffix == ".pdf" and ocr != "always":
        rows = [
            dict(
                **row, method="PDF text", location=f"page {page} line {idx}", text=text
            )
            for idx, text in enumerate(pdf_page(path, page), 1)
            for row in labels(text, units)
        ]
        if rows or ocr == "never":
            return rows
    require(ocr != "never", "Raster text requires OCR")
    with TemporaryDirectory() as tmp:
        if suffix == ".pdf":
            raster = Path(tmp) / "page.png"
            pdf_page(path, page, raster)
            path = raster
        return [
            dict(
                **row,
                method="OCR",
                location=f"page {page} px {xy}",
                text=text,
                confidence=confidence,
            )
            for text, confidence, xy in ocr_image(path)
            for row in labels(text, units)
        ]


def write(path, *, page=1, ocr="auto", units=None, out=None):
    path = records.regular(path)
    require(path.stat().st_size <= 256 * 1024**2, "Drawing exceeds 256 MiB")
    digest = records.sha(path.read_bytes())
    rows = extract(path, units=units, page=page, ocr=ocr)
    require(records.sha(path.read_bytes()) == digest, "Input changed during reading")
    require(
        rows,
        "No dimension candidates found. Check units, selected page, scan quality and OCR mode.",
    )
    report = dict(
        schema=1,
        source_sha256=digest,
        page=page,
        classification="drawing candidates",
        candidates=rows,
        note="Verify each candidate against the drawing and actual part. Callouts, OCR and drawing geometry can differ. Unknown units are left unresolved.",
    )
    out = out or core.data_root() / "out"
    out.mkdir(exist_ok=True)
    records.regular(out, True)
    dest = out / datetime.now(UTC).strftime("dimensions-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        columns = (
            "callout",
            "kind",
            "mm",
            "unit",
            "unit_basis",
            "value",
            "method",
            "confidence",
            "location",
            "text",
        )
        with (stage / "dimensions.csv").open("w", newline="", encoding="utf8") as f:
            writer = csv.writer(f)
            writer.writerow(columns)
            for r in rows:
                writer.writerow(
                    [
                        ("'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s)
                        if isinstance(s, str)
                        else s
                        for s in [r.get(k) for k in columns]
                    ]
                )
        (stage / "dimensions.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8"
        )
        table = "".join(
            "<tr>"
            + "".join(
                f"<td>{escape(str(r.get(k) if r.get(k) is not None else '—'))}</td>"
                for k in columns
            )
            + "</tr>"
            for r in rows
        )
        headings = "".join(f"<th>{k.replace('_', ' ')}</th>" for k in columns)
        html = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
        <title>Drawing dimensions</title><style>body{{font:15px/1.5 system-ui;color:#16363e;margin:5%}}th,td{{padding:9px;text-align:left}}th{{background:#173943;color:white}}tr:nth-child(even){{background:#edf4f4}}table{{border-collapse:collapse}}div{{overflow:auto}}</style>
        <p>CAD WORKSHOP / DRAWING REVIEW</p><h1>{len(rows)} dimension candidates</h1><p>{report["note"]}</p>
        <div><table><thead><tr>{headings}</tr></thead><tbody>{table}</tbody></table></div></html>"""
        (stage / "index.html").write_text(html, encoding="utf8")
        stage.rename(dest)
    return dest, report
