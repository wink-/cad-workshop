"""Offline drawing-reading exercise. Only the participant pack leaves the evaluator."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from ..parts.catalog import require
from . import read, write

VERSION = "drawing-review-1"
VARIANTS = ("plate-a", "plate-b", "plate-c")
TRACKS = {
    "codex": 1,
    "gemini": 1,
    "codex-gemini-review": 2,
    "gemini-codex-implementation": 2,
    "local": 1,
}

# The drafting function and evaluator share the printed dimensions. Targets
# come from the independent design brief, never from transcribing the image.
_FIELDS = (
    "plate_width",
    "plate_depth",
    "pitch_x",
    "pitch_y",
    "hole_diameter",
    "center_bore",
    "plate_thickness",
)
_PRINTED = {
    "plate-a": (120.0, 72.0, 74.0, 44.0, 8.0, 26.5, 5.5),
    "plate-b": (124.02, 74.5, 78.25, 42.0, 8.98, 24.0, 6.25),
    "plate-c": (118.0, 70.0, 72.5, 42.02, 7.5, 27.25, 6.98),
}
_TARGETS = {
    "plate-a": (120.0, 72.0, 76.0, 44.0, 8.0, 28.0, 6.0),
    "plate-b": (124.0, 75.0, 78.25, 42.0, 9.0, 24.0, 6.25),
    "plate-c": (118.0, 70.0, 72.5, 42.0, 7.0, 27.25, 7.0),
}
_BRIEF = """Read the fixture plate drawing. Transcribe the printed dimension for each
field in millimeters. Compare it with its design target. Use the callouts,
never the pixel scale. Cite the view and the relevant dimension or leader.
In the top view, plate_width and plate_depth are the overall horizontal and
vertical spans. pitch_x and pitch_y are horizontal and vertical center distances
between the small holes. hole_diameter applies to each small hole. center_bore
is the large central hole diameter. Read plate_thickness in the edge view.
Use unknown when a value cannot be read. Do not assume how many conflicts exist."""


@cache
def _png(variant):
    import cv2
    import numpy as np

    dimensions = dict(zip(_FIELDS, _PRINTED[variant], strict=True))
    sheet = np.full((900, 1200, 3), 255, np.uint8)
    ink, blue, grey, white = (58, 40, 24), (155, 83, 12), (152, 141, 129), (255,) * 3
    aa = cv2.LINE_AA

    def line(a, b, color=blue, width=1):
        cv2.line(sheet, a, b, color, width, aa)

    def label(x, y, text, color=blue, size=0.7, clear=False):
        font = cv2.FONT_HERSHEY_DUPLEX
        (w, h), _ = cv2.getTextSize(text, font, size, 1)
        if clear:
            cv2.rectangle(
                sheet, (x - w // 2 - 7, y - h), (x + w // 2 + 7, y + h), white, -1
            )
        cv2.putText(sheet, text, (x - w // 2, y + h // 2), font, size, color, 1, aa)

    def arrow(x, y, dx, dy):
        ends = [(x + dx * 12 + dy * n, y + dy * 12 - dx * n) for n in (-3, 3)]
        cv2.fillConvexPoly(sheet, np.array([(x, y), *ends], np.int32), blue, aa)

    def horizontal(a, b, y, base, number):
        for x, direction in ((a, 1), (b, -1)):
            line((x, base - 7), (x, y - 10))
            arrow(x, y, direction, 0)
        line((a, y), (b, y))
        label((a + b) // 2, y, number, clear=True)

    def vertical(a, b, x, base, number):
        d = 1 if base < x else -1
        for y, direction in ((a, 1), (b, -1)):
            line((base + 7 * d, y), (x + 10 * d, y))
            arrow(x, y, 0, direction)
        line((x, a), (x, b))
        y = (a + b) // 2
        if b - a < 60:
            label(x + 56, y, number)
        else:
            label(x, y, number, clear=True)

    def text(field):
        return f"{dimensions[field]:.2f}"

    def span(field):
        return round(6 * dimensions[field])

    cv2.rectangle(sheet, (20, 20), (1180, 880), ink, 2)
    cv2.rectangle(sheet, (20, 20), (1180, 77), ink, -1)
    label(185, 48, "FIXTURE PLATE", white, 1.05)
    rev = variant[-1].upper()
    label(928, 48, f"CW-D01     /     REV {rev}     /     1 OF 1", white, 0.62)
    line((20, 809), (1180, 809), ink)
    label(262, 844, "READ CALLOUTS     /     DO NOT SCALE", ink, 0.61)
    label(951, 844, "ALL DIMENSIONS IN MILLIMETERS", ink, 0.65)
    label(122, 158, "TOP", ink)
    label(122, 739, "EDGE", ink)

    left, top = 245, 213
    right, bottom = left + span("plate_width"), top + span("plate_depth")
    cx, cy = (left + right) // 2, (top + bottom) // 2
    x1, x2 = cx - span("pitch_x") // 2, cx + span("pitch_x") // 2
    y1, y2 = cy - span("pitch_y") // 2, cy + span("pitch_y") // 2
    z1, z2 = 723, 723 + span("plate_thickness")
    cv2.rectangle(sheet, (left, top), (right, bottom), ink, 3, aa)
    cv2.rectangle(sheet, (left, z1), (right, z2), ink, 3, aa)
    holes = [(cx, cy, span("center_bore"))]
    holes += [(x, y, span("hole_diameter")) for x in (x1, x2) for y in (y1, y2)]
    for x, y, diameter in holes:
        r = round(diameter / 2)
        cv2.circle(sheet, (2 * x, 2 * y), diameter, ink, 2, aa, shift=1)
        line((x - r - 10, y), (x + r + 10, y), grey)
        line((x, y - r - 10), (x, y + r + 10), grey)
        for side in (x - r, x + r):
            for z in range(z1 + 4, z2 - 3, 10):
                line((side, z), (side, z + 5), ink)

    horizontal(left, right, 116, top, text("plate_width"))
    horizontal(x1, x2, 167, y1, text("pitch_x"))
    vertical(top, bottom, 126, left, text("plate_depth"))
    vertical(y1, y2, 1050, x2, text("pitch_y"))
    vertical(z1, z2, 1050, right, text("plate_thickness"))
    # Leader arrows end on the edge of the referenced hole.
    offset = round(span("hole_diameter") / 8**0.5)
    x, y = x1 + offset, y1 - offset
    elbow = x + y - 248
    line((x, y), (elbow, 248))
    arrow(x, y, 1, -1)
    line((elbow, 248), (elbow + 222, 248))
    label(elbow + 111, 234, "4X DIA " + text("hole_diameter") + " THRU", size=0.62)
    edge = cx + round(span("center_bore") / 2)
    line((edge, cy), (727, cy))
    arrow(edge, cy, 1, 0)
    line((727, cy), (766, 390))
    line((766, 390), (945, 390))
    label(856, 375, "DIA " + text("center_bore") + " THRU", size=0.62)
    ok, data = cv2.imencode(".png", sheet, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    require(ok, "Failed to encode the drawing.")
    return data.tobytes()


def case(variant="plate-a"):
    """The complete synthetic participant input, without the scoring key."""
    require(variant in VARIANTS, "Unknown drawing variant.")
    return {
        "brief": _BRIEF,
        "targets": dict(zip(_FIELDS, _TARGETS[variant], strict=True)),
        "image_png": _png(variant),
    }


def control(variant="plate-a"):
    """Local reference only. No participant input or model output is used."""
    from ..intelligence import protocol

    locations = {
        "plate_width": "Top view, outer horizontal dimension.",
        "plate_depth": "Top view, left vertical dimension.",
        "pitch_x": "Top view, inner horizontal dimension between centers.",
        "pitch_y": "Top view, right vertical dimension between centers.",
        "hole_diameter": "Top view, four-hole diameter leader.",
        "center_bore": "Top view, central through-hole leader.",
        "plate_thickness": "Edge view, right vertical dimension.",
    }
    return {
        "observations": [
            {
                "field": key,
                "observed_mm": value,
                "finding": protocol.finding(value, target),
                "evidence": locations[key],
            }
            for (key, target), value in zip(
                case(variant)["targets"].items(), _PRINTED[variant], strict=True
            )
        ]
    }


def score(response, variant="plate-a"):
    """Compare readings to the sheet separately from comparing labels to the brief."""
    from ..intelligence import protocol

    item = case(variant)
    rows = protocol.validate(item, response)["observations"]
    missed, false_alarms, unknown, errors, fields = [], [], [], {}, {}
    for row, printed in zip(rows, _PRINTED[variant], strict=True):
        key, value = row["field"], row["observed_mm"]
        target = item["targets"][key]
        expected = protocol.finding(printed, target)
        if expected == "conflict" and row["finding"] != "conflict":
            missed.append(key)
        if expected == "match" and row["finding"] == "conflict":
            false_alarms.append(key)
        error = None
        if value is None:
            unknown.append(key)
        else:
            error = abs(Decimal(str(value)) - Decimal(str(printed)))
            if error > protocol.TOLERANCE:
                errors[key] = float(error)
        fields[key] = {
            "printed_mm": printed,
            "target_mm": target,
            "observed_mm": value,
            "error_mm": float(error) if error is not None else None,
            "finding": row["finding"],
            "expected": expected,
            "passed": key not in errors and expected == row["finding"],
        }
    known = [r["error_mm"] for r in fields.values() if r["error_mm"] is not None]
    correct = sum(r["passed"] for r in fields.values())
    return {
        "passed": correct == len(fields),
        "correct": correct,
        "total": len(fields),
        "coverage": len(known) / len(fields),
        "missed_defects": missed,
        "false_positives": false_alarms,
        "unknown": unknown,
        "dimensional_errors": errors,
        "mean_abs_error_mm": sum(known) / len(known) if known else None,
        "max_abs_error_mm": max(known, default=None),
        "fields": fields,
    }


def template():
    from ..intelligence import protocol

    item = case()
    return {
        "suite": VERSION,
        "case_sha256": protocol.digest(item),
        "trial": "",
        "track": "",
        "models": [],
        "seconds": None,
        "cost_usd": None,
        "response": protocol.template(item),
        "correction": None,
    }


def _pack():
    from ..intelligence import protocol

    def encode(data):
        return (json.dumps(data, indent=2, allow_nan=False) + "\n").encode()

    item, blank = case(), template()
    files = {
        "drawing.png": item["image_png"],
        "prompt.txt": protocol.request(item).encode(),
        "targets.json": encode(item["targets"]),
        "response.json": encode(blank["response"]),
        "submission.json": encode(blank),
    }
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in files.items():
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    return files | {"drawings.zip": stream.getvalue()}


def _validate(entry):
    from . import grader, results, suite

    blank = template()
    require(
        isinstance(entry, dict)
        and entry.keys() == blank.keys()
        and len(suite.canonical(entry)) <= results.LIMIT
        and entry["suite"] == VERSION
        and entry["case_sha256"] == blank["case_sha256"],
        "Use the current drawing submission template and original case digest.",
    )
    track = entry["track"]
    require(
        isinstance(track, str)
        and track in TRACKS
        and isinstance(entry["models"], list)
        and len(entry["models"]) == TRACKS[track],
        "Choose a supported track with one exact model identifier per stage.",
    )
    for text in (entry["trial"], *entry["models"]):
        require(
            isinstance(text, str)
            and text.strip()
            and text.isprintable()
            and len(text) <= 100,
            "Supply short printable trial and model identifiers.",
        )
    require(
        TRACKS[track] == 1 or entry["correction"] is not None,
        "Paired trials need both the original response and the final response.",
    )
    for key in ("seconds", "cost_usd"):
        n = entry[key]
        require(
            n is None
            or (grader.numeric(n) and (n > 0 if key == "seconds" else n >= 0)),
            f"Invalid {key}. Use null when unknown.",
        )


def _changes(before, after):
    def passing(result):
        return {k for k, row in result["fields"].items() if row["passed"]}

    old, new = passing(before), passing(after)
    return {"fixed": sorted(new - old), "regressed": sorted(old - new)}


def evaluate(entry=None):
    from . import suite

    reference = entry is None
    if reference:
        entry = template() | {
            "track": "reference",
            "trial": "reference",
            "response": control(),
        }
    else:
        _validate(entry)
    first = score(entry["response"])
    revised = entry["correction"]
    final = score(revised) if revised is not None else first
    data = {
        "entry": entry,
        "reference": reference,
        "initial": first,
        "final": final,
        "changes": _changes(first, final),
    }
    return data | {"sha256": suite.digest(data)}


def replay(report):
    """Regenerate the input, verify the exact envelope and recompute both scores."""
    from . import suite

    require(
        isinstance(report, dict) and isinstance(report.get("entry"), dict),
        "Expected a drawing result.json report.",
    )
    fresh = evaluate(None if report.get("reference") is True else report["entry"])
    require(
        suite.canonical(fresh) == suite.canonical(report),
        "Drawing evidence changed. Rescore the original submission.",
    )
    return fresh


def compare(entries):
    require(2 <= len(entries) <= 32, "Compare between 2 and 32 drawing attempts.")
    reports = [replay(e) if "entry" in e else evaluate(e) for e in entries]
    require(
        len({r["entry"]["trial"] for r in reports}) == len(entries),
        "Use distinct trial identifiers.",
    )
    rows = []
    for report in reports:
        entry, final = report["entry"], report["final"]
        rows.append(
            {
                **{
                    k: entry[k]
                    for k in ("trial", "track", "models", "seconds", "cost_usd")
                },
                **{k: v for k, v in final.items() if k != "fields"},
                "sha256": report["sha256"],
                "initial_correct": report["initial"]["correct"],
                "correction_changes": report["changes"],
                "vs_baseline": _changes(reports[0]["final"], final),
            }
        )
    return {
        "suite": VERSION,
        "baseline": rows[0]["trial"],
        "rows": rows,
        "regressions": any(row["vs_baseline"]["regressed"] for row in rows),
    }


def register(actions):
    parser = actions.add_parser(
        "drawings", help="evaluate synthetic drawing readings offline"
    )
    commands = parser.add_subparsers(dest="drawing_action", required=True)
    for name, description in (
        ("pack", "create the participant ZIP with a blank submission"),
        ("reference", "score the evaluator-only control"),
        ("run", "score an original file submission and optional correction"),
        ("verify", "replay an existing report"),
        ("compare", "compare file submissions or replayed reports, baseline first"),
    ):
        p = commands.add_parser(name, help=description, allow_abbrev=False)
        p.add_argument("--json", action="store_true", help="print JSON (default)")
        if name != "verify":
            p.add_argument(
                "--output", type=Path, help="new folder outside the checkout"
            )
        if name == "compare":
            p.add_argument("inputs", nargs="+", type=Path)
            p.add_argument("--fail-on-regression", action="store_true")
        if name in ("verify", "run"):
            p.add_argument("input", type=Path)


def run(args):
    from ..intelligence import projects
    from . import results

    action = args.drawing_action
    status = 0
    if action == "verify":
        report = replay(read(args.input, results.REPORT_LIMIT))
        print(json.dumps({"ok": True, "sha256": report["sha256"]}))
        return 0
    if action == "pack":
        files = _pack()
        data = {"suite": VERSION, "case_sha256": template()["case_sha256"]}
    elif action == "compare":
        require(2 <= len(args.inputs) <= 32, "Compare 2 to 32 attempts.")
        data = compare([read(p, results.REPORT_LIMIT) for p in args.inputs])
        files = {"comparison.json": data}
        status = int(args.fail_on_regression and data["regressions"])
    else:
        report = evaluate(
            None if action == "reference" else read(args.input, results.LIMIT)
        )
        files = {"result.json": report}
        data = {k: v for k, v in report.items() if k not in ("entry", "initial")}
        status = int(not report["final"]["passed"])
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%fZ")
    dest = args.output or (
        Path.home() / "CAD Workshop Evidence" / f"drawings-{action}-{stamp}"
    )
    projects.destination(dest)
    write(files, action, dest)
    print(json.dumps({"directory": str(dest), **data}, indent=2, allow_nan=False))
    return status
