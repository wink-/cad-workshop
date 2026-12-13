"""Build isolated one-variable experiments. Never change the master design."""

import json
import math
import re
import tomllib
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from . import core
from .parts.catalog import require
from .review import records

NUMBER = r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"


def change(source, key, value):
    """Allow a simple numeric assignment only. Verify the entire parsed change."""
    require(
        re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*", key),
        "Use a dotted parameter name",
    )
    require(
        len(value) <= 32
        and re.fullmatch(NUMBER, value)
        and math.isfinite(float(value)),
        "Use finite decimal values",
    )
    text = source.decode("utf8")
    expected = tomllib.loads(text.removeprefix("\ufeff"))
    path = key.split(".")
    leaf = path.pop()
    table = expected
    for field in path:
        table = table.get(field)
        require(isinstance(table, dict), "Select a simple table field")
    require(
        type(table.get(leaf)) in (int, float), "Choose an existing numeric parameter"
    )
    table[leaf] = tomllib.loads("v = " + value)["v"]
    pattern = (
        rf"([ \t]*{re.escape(leaf)}[ \t]*=[ \t]*){NUMBER}([ \t]*(?:#[^\r\n]*)?\r?\n?)"
    )
    lines = text.splitlines(keepends=True)
    active = ""
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            match = re.fullmatch(r"\[([a-zA-Z0-9_.-]+)\]\s*(?:#.*)?", line.strip())
            active = match[1] if match else None
        elif active == ".".join(path) and (match := re.fullmatch(pattern, line)):
            lines[i] = match[1] + value + match[2]
            result = "".join(lines)
            require(
                tomllib.loads(result.removeprefix("\ufeff")) == expected,
                "Ambiguous parameter assignment",
            )
            return result.encode("utf8")
    raise ValueError(
        "Use one simple decimal assignment per line in a named table or at the root"
    )


def option(stage, before, key, value):
    candidate = change(before.files["design.toml"], key, value)
    kind = before.kind
    opts = []
    if kind == "part":
        opts = [before.report["profile"]]
    if kind in ("building", "plan"):
        opts = [before.report[k] for k in ("paper", "scale")]
        if key == "scale":
            opts[1] = None
    with TemporaryDirectory() as tmp:
        folder = Path(tmp) / before.folder.name
        folder.mkdir()
        (folder / "design.toml").write_bytes(candidate)
        core.workflow(kind).build(folder, *opts)
        current = records.read(folder)
        metrics = records.describe(current)["metrics"]
        if kind in ("cabinet", "building", "wood"):
            from .cutting import layouts, options

            try:
                _, cut = layouts(current, options(before.folder, {}))
                metrics.update(
                    {
                        k: cut[k]
                        for k in (
                            "stock_count",
                            "estimated_cost",
                            "currency",
                            "utilization_percent",
                            "costs",
                        )
                        if k in cut
                    }
                )
            except ValueError as exc:
                metrics["stock_warning"] = str(exc)
        stage.mkdir()
        for name in ("design.toml", "review.svg"):
            (stage / name).write_bytes(current.files[name])
        return dict(
            value=value,
            ok=True,
            metrics=metrics,
            source_sha256=records.sha(candidate),
            folder=stage.name,
        )


def render(report):
    styles = Path(__file__).with_name("desk.css").read_text(encoding="utf8")
    result = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'">
<title>Options · {escape(report["project"])}</title><style>{styles}</style>
<header><div class="wrap">CAD WORKSHOP &nbsp; / &nbsp; OPTIONS</div></header><main class="wrap"><h1>{escape(report["project"])}</h1>
<p>Varying <strong>{escape(report["key"])}</strong> · Master unchanged · {report["revision"]}</p>
<p>Check assumptions before fabrication. Prices and material quantities are estimates. <a href="options.json">Full measurements</a></p><section class="grid">"""
    for row in report["options"]:
        result += f'<article><div class="pad"><h2>{escape(row["value"])}</h2>'
        if row["ok"]:
            path = row["folder"]
            result += f'<a href="{path}/review.svg"><img src="{path}/review.svg" alt="Review drawing"></a><p><a href="{path}/design.toml" download>Save candidate TOML</a></p><dl>'
            for k, v in row["metrics"].items():
                if k.startswith(("count.", "area_m2.")):
                    continue
                if type(v) == float:
                    v = round(v, 4)
                result += (
                    f"<dt>{escape(k.replace('_', ' '))}</dt><dd>{escape(str(v))}</dd>"
                )
            result += "</dl>"
        else:
            result += f'<p class="warn">Rejected · {escape(row["error"])}</p>'
        result += "</div></article>"
    return result + "</section></main></html>"


def build(folder, key, values):
    require(1 <= len(values) <= 12, "Try 1 to 12 options at a time")
    before = records.read(folder)
    report = dict(project=folder.name, **before.identity(), key=key, options=[])
    out = folder / "out"
    dest = out / datetime.now(UTC).strftime("variants-%Y%m%d-%H%M%S-%fZ")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp) / "options"
        stage.mkdir()
        for i, value in enumerate(values, 1):
            try:
                row = option(stage / f"option-{i:02}", before, key, value)
            except ValueError as exc:
                row = dict(value=value, ok=False, error=str(exc))
            report["options"].append(row)
        report["passed"] = all(row["ok"] for row in report["options"])
        (stage / "options.json").write_text(
            json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8"
        )
        (stage / "index.html").write_text(render(report), encoding="utf8")
        require(
            records.read(folder).identity() == before.identity(),
            "Build changed during experiment",
        )
        stage.rename(dest)
    return dest, report


def register(sub):
    p = sub.add_parser("variants", help="vary a numeric parameter in isolated builds")
    p.add_argument("name")
    p.add_argument("key", help="e.g. dimensions.pitch_x_mm, building.pitch, shelves")
    p.add_argument("values", nargs="+", metavar="VALUE")
    p.add_argument("--json", action="store_true")


def run(args):
    dest, report = build(records.project(args.name), args.key, args.values)
    if args.json:
        print(json.dumps(dict(directory=str(dest), **report), indent=2))
    else:
        for row in report["options"]:
            print(row["value"], "checked" if row["ok"] else row["error"])
        print(dest / "index.html")
    return 0 if report["passed"] else 1
