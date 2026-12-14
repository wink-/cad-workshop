"""IPC-2221 trace sizing, optional tool discovery, example showcase, and CLI."""

from __future__ import annotations

import json
import math
import os
import shutil
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import apps, core, custom
from ..evidence import stamp
from ..parts import catalog
from ..parts.catalog import number, require
from .enclosure import create_enclosure_project, plan_enclosure
from .kicad import parse_pcb

_MIL_TO_MM = 0.0254
_MIL_TO_M = 2.54e-5
_THICKNESS_MIL_PER_OZ = 1.378
_COPPER_RHO_20C = 1.7241e-8  # ohm*m annealed IACS copper at 20 C
_COPPER_ALPHA = 0.00393  # 1/K temperature coefficient


def ipc2221_trace(
    current_a: float,
    copper_oz: float = 1.0,
    temp_rise_c: float = 10.0,
    length_mm: float = 50.0,
    internal: bool = False,
    ambient_c: float = 25.0,
) -> dict:
    """Calculate minimum copper trace width using IPC-2221 empirical sizing."""
    require(isinstance(internal, bool), "internal must be a boolean")
    i_amps = number(float(current_a), "current_a", 1e-4, 500.0)
    oz = number(float(copper_oz), "copper_oz", 0.1, 20.0)
    rise = number(float(temp_rise_c), "temp_rise_c", 0.1, 200.0)
    length = number(float(length_mm), "length_mm", 0.1, 10000.0)
    ambient = number(float(ambient_c), "ambient_c", -65.0, 200.0)

    k = 0.024 if internal else 0.048
    area_mil2 = (i_amps / (k * (rise ** 0.44))) ** (1.0 / 0.725)
    thickness_mil = _THICKNESS_MIL_PER_OZ * oz
    thickness_mm = thickness_mil * _MIL_TO_MM
    min_width_mil = area_mil2 / thickness_mil
    min_width_mm = min_width_mil * _MIL_TO_MM

    final_temp_c = ambient + rise
    rho = _COPPER_RHO_20C * (1.0 + _COPPER_ALPHA * (final_temp_c - 20.0))
    area_m2 = area_mil2 * (_MIL_TO_M ** 2)
    resistance_ohm = rho * (length / 1000.0) / area_m2
    voltage_drop_v = i_amps * resistance_ohm
    power_loss_w = (i_amps ** 2) * resistance_ohm

    warnings: list[str] = []
    if i_amps > 35.0:
        warnings.append(
            f"Current {i_amps:g} A exceeds IPC-2221 chart maximum (35 A); verify with thermal simulation or bench test."
        )
    if min_width_mil > 400.0:
        warnings.append(
            f"Required width {min_width_mil:.1f} mil exceeds IPC-2221 400 mil curve; consider heavier copper or parallel pours."
        )
    if rise > 100.0 or final_temp_c > 105.0:
        warnings.append(
            f"Final trace temperature {final_temp_c:.1f} °C approaches or exceeds common FR-4 thermal limits."
        )
    if oz < 0.5 or oz > 3.0:
        warnings.append(
            f"Copper weight {oz:g} oz is outside the standard IPC-2221 0.5–3 oz curves."
        )
    if voltage_drop_v > 0.5:
        warnings.append(
            f"Trace DC drop is {voltage_drop_v:.3f} V over {length:g} mm; widen trace if supply margin is tight."
        )

    return {
        "current_a": round(i_amps, 6),
        "copper_oz": round(oz, 6),
        "temp_rise_c": round(rise, 6),
        "length_mm": round(length, 6),
        "ambient_c": round(ambient, 6),
        "internal": internal,
        "layer": "internal" if internal else "external",
        "k_factor": k,
        "area_mil2": round(area_mil2, 6),
        "thickness_mm": round(thickness_mm, 6),
        "min_width_mil": round(min_width_mil, 6),
        "min_width_mm": round(min_width_mm, 6),
        "resistance_ohm": round(resistance_ohm, 8),
        "voltage_drop_v": round(voltage_drop_v, 6),
        "power_loss_w": round(power_loss_w, 6),
        "final_temp_c": round(final_temp_c, 6),
        "warnings": warnings,
    }


def _executable_from_env(var_name: str) -> tuple[bool, str | None]:
    raw = os.environ.get(var_name)
    if not raw:
        return False, None
    path = Path(raw).expanduser()
    if path.is_file() and os.access(path, os.X_OK):
        return True, str(path)
    return True, None


def locate_kicad_cli() -> str | None:
    """Passively discover optional kicad-cli via CAD_KICAD_CLI or apps.locate('kicad')."""
    set_in_env, found = _executable_from_env("CAD_KICAD_CLI")
    if set_in_env:
        return found
    try:
        located = apps.locate("kicad")
    except KeyError:
        located = None
    if located:
        return located
    return shutil.which("kicad-cli")


def locate_ngspice() -> str | None:
    """Passively discover optional ngspice via CAD_NGSPICE or apps.locate('ngspice')."""
    set_in_env, found = _executable_from_env("CAD_NGSPICE")
    if set_in_env:
        return found
    try:
        located = apps.locate("ngspice")
    except KeyError:
        located = None
    if located:
        return located
    return shutil.which("ngspice")


def discover_tools() -> dict[str, str | None]:
    """Return discovered paths (or None) for optional ECAD/circuit binaries."""
    return {
        "kicad_cli": locate_kicad_cli(),
        "ngspice": locate_ngspice(),
    }


def _render_example_html(
    board: dict,
    enclosure_summary: dict,
    trace: dict,
    review_svg: str,
) -> str:
    b = board["board"]
    hole_rows = "".join(
        f"<tr><td>{escape(h['ref'])}</td><td>{h['x_rel_mm']:.2f}</td>"
        f"<td>{h['y_rel_mm']:.2f}</td><td>{h['drill_mm']:.2f}</td>"
        f"<td>{escape(h['pad_type'])}</td></tr>"
        for h in board["mounting_holes"]
    )
    conn_rows = "".join(
        f"<tr><td>{escape(c['ref'])}</td><td>{escape(c['edge'])}</td>"
        f"<td>{c['offset_mm']:.2f}</td><td>{c['width_mm']:.2f}</td>"
        f"<td>{c['height_mm']:.2f}</td></tr>"
        for c in board["connectors"]
    )
    assumptions_html = "".join(
        f"<li>{escape(item)}</li>" for item in board["assumptions"]
    )
    est = enclosure_summary["estimate"]
    env = " &times; ".join(f"{v:g}" for v in enclosure_summary["envelope_mm"])
    css = (
        "*{box-sizing:border-box}body{margin:0;background:#f4f6f4;color:#102e3a;"
        "font:15px/1.5 system-ui,sans-serif}header{background:#102e3a;color:#fff;padding:18px 28px}"
        "main{width:min(1100px,92%);margin:28px auto;display:grid;gap:18px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:18px}"
        "section{background:#fff;border:1px solid #d1dcd8;border-radius:10px;padding:20px}"
        "h1,h2{margin:0 0 10px}table{width:100%;border-collapse:collapse;font-size:14px}"
        "th,td{padding:6px 8px;border-bottom:1px solid #e4ece9;text-align:left}"
        ".svg-wrap svg{width:100%;height:auto;display:block}"
        ".links{display:flex;gap:14px;margin-top:10px}a{color:#0b6659;font-weight:600}"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Electronics Workflow Example · CAD Workshop</title>"
        f"<style>{css}</style></head><body>"
        "<header><strong>CAD Workshop · Electronics &amp; Enclosure Example</strong></header>"
        "<main>"
        "<div class='grid'>"
        "<section><h2>Parsed KiCad PCB</h2>"
        f"<p>Board: <strong>{b['width_mm']:g} &times; {b['depth_mm']:g} &times; {b['thickness_mm']:g} mm</strong>"
        f" ({board['footprint_count']} footprints, {board['net_count']} nets)</p>"
        "<h3>Mounting holes (mm, bottom-left origin)</h3>"
        "<table><thead><tr><th>Ref</th><th>X</th><th>Y</th><th>Drill</th><th>Type</th></tr></thead>"
        f"<tbody>{hole_rows}</tbody></table>"
        "<h3>Edge connectors</h3>"
        "<table><thead><tr><th>Ref</th><th>Edge</th><th>Offset</th><th>Width</th><th>Height</th></tr></thead>"
        f"<tbody>{conn_rows}</tbody></table></section>"
        f"<section><h2>Generated Custom Enclosure ({escape(enclosure_summary['name'])})</h2>"
        f"<p>Envelope: <strong>{env} mm</strong> · Profile: <code>{escape(enclosure_summary['profile'])}</code></p>"
        f"<p>Volume: {enclosure_summary['volume_mm3'] / 1000:.2f} cm&sup3; · Verified bores: {enclosure_summary['verified_bores']}</p>"
        f"<p>Estimate: {est['filament_g']:.2f} g filament, {est['time_min']:.1f} min, "
        f"{escape(est['currency'])} {est['total_cost']:.2f}</p>"
        "<div class='links'><a href='model.html'>Inspect 3D Model</a>"
        "<a href='design.toml'>View design.toml</a>"
        "<a href='checks.json'>View checks.json</a></div>"
        "<h3>IPC-2221 Power Trace Check (3 A, 1 oz, &Delta;T 10 &deg;C, 40 mm)</h3>"
        f"<p>Minimum width: <strong>{trace['min_width_mm']:.3f} mm</strong> ({trace['min_width_mil']:.1f} mil)<br>"
        f"Resistance: {trace['resistance_ohm']:.4f} &Omega; · Drop: {trace['voltage_drop_v']:.4f} V · "
        f"Dissipation: {trace['power_loss_w']:.4f} W</p></section>"
        "</div>"
        f"<section><h2>Enclosure Drawing</h2><div class='svg-wrap'>{review_svg}</div></section>"
        f"<section><h2>Assumptions &amp; Limits</h2><ul>{assumptions_html}</ul></section>"
        "</main></body></html>\n"
    )


def example() -> dict:
    """Run disposable KiCad PCB -> custom enclosure build/validate + IPC-2221 showcase."""
    pcb_path = core.ROOT / "examples/electronics/controller.kicad_pcb"
    board = parse_pcb(pcb_path)
    trace = ipc2221_trace(
        current_a=3.0,
        copper_oz=1.0,
        temp_rise_c=10.0,
        length_mm=40.0,
        internal=False,
        ambient_c=25.0,
    )

    out_base = core.ROOT / "out"
    out_base.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=out_base) as tmp:
        root = Path(tmp)
        projects_dir = root / "projects"
        folder = create_enclosure_project(pcb_path, "controller-enclosure", base=projects_dir)
        custom.build(folder)
        val_dest, val_report = custom.validate(folder)

        enclosure_summary = {
            "name": val_report["name"],
            "profile": val_report["profile"],
            "envelope_mm": val_report["envelope_mm"],
            "volume_mm3": val_report["volume_mm3"],
            "verified_bores": val_report["checks"]["step"]["verified_bores"],
            "estimate": val_report["estimate"],
            "checks": val_report["checks"],
        }
        stage = root / "stage"
        stage.mkdir()
        for name in ("review.svg", "design.toml", "checks.json", "model.html"):
            shutil.copyfile(val_dest / name, stage / name)
        review_svg = (stage / "review.svg").read_text(encoding="utf8")
        (stage / "index.html").write_text(
            _render_example_html(board, enclosure_summary, trace, review_svg),
            encoding="utf8",
        )
        dest = out_base / f"electronics-{stamp()}"
        stage.rename(dest)

    return {
        "ok": True,
        "file": str(dest / "index.html"),
        "board": board,
        "enclosure": enclosure_summary,
        "trace": trace,
    }


def register(sub) -> None:
    """Register `cad electronics` CLI subcommands."""
    parser = sub.add_parser(
        "electronics",
        help="inspect KiCad PCBs, generate custom enclosures, and size IPC-2221 traces",
    )
    actions = parser.add_subparsers(dest="electronics_action", required=True)

    inspect_cmd = actions.add_parser(
        "inspect", help="parse a KiCad .kicad_pcb file and report dimensions and connectors"
    )
    inspect_cmd.add_argument("pcb", type=Path)
    inspect_cmd.add_argument("--json", action="store_true")

    enc_cmd = actions.add_parser(
        "enclosure",
        help="create a CAD Workshop custom enclosure project from a KiCad .kicad_pcb file",
    )
    enc_cmd.add_argument("pcb", type=Path)
    enc_cmd.add_argument("name")
    enc_cmd.add_argument("--clearance", type=float, default=1.0)
    enc_cmd.add_argument("--wall", type=float, default=2.4)
    enc_cmd.add_argument("--floor", type=float, default=2.4)
    enc_cmd.add_argument("--standoff", type=float, default=5.0)
    enc_cmd.add_argument("--standoff-od", type=float, default=6.0)
    enc_cmd.add_argument("--lid-clearance", type=float, default=3.0)
    enc_cmd.add_argument("--profile", default=catalog.DEFAULT_PROFILE)
    enc_cmd.add_argument("--json", action="store_true")

    trace_cmd = actions.add_parser(
        "trace", help="compute IPC-2221 copper trace width, resistance, and thermal drop"
    )
    trace_cmd.add_argument("--current-a", type=float, required=True)
    trace_cmd.add_argument("--oz", type=float, default=1.0)
    trace_cmd.add_argument("--rise-c", type=float, default=10.0)
    trace_cmd.add_argument("--length-mm", type=float, default=50.0)
    trace_cmd.add_argument("--internal", action="store_true")
    trace_cmd.add_argument("--ambient-c", type=float, default=25.0)
    trace_cmd.add_argument("--json", action="store_true")


def run(args) -> int:
    """Execute `cad electronics` or `cad example electronics` subcommands."""
    if getattr(args, "command", None) == "example":
        data = example()
        if getattr(args, "json", False):
            print(json.dumps(data, indent=2, allow_nan=False))
        else:
            b = data["board"]["board"]
            enc = data["enclosure"]
            print(
                f"PCB {b['width_mm']:g} × {b['depth_mm']:g} mm -> enclosure {enc['name']} "
                f"({enc['verified_bores']} verified bores)"
            )
            print(f"Electronics example written to {data['file']}")
        return 0
    action = args.electronics_action
    if action == "inspect":
        result = parse_pcb(args.pcb)
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            b = result["board"]
            print(
                f"PCB {b['width_mm']:g} × {b['depth_mm']:g} × {b['thickness_mm']:g} mm · "
                f"{len(result['mounting_holes'])} mounting holes · "
                f"{len(result['connectors'])} edge connectors"
            )
            for c in result["connectors"]:
                print(
                    f"  {c['ref']}: {c['edge']} @ {c['offset_mm']:g} mm "
                    f"({c['width_mm']:g} × {c['height_mm']:g} mm)"
                )
        return 0

    if action == "enclosure":
        folder = create_enclosure_project(
            args.pcb,
            args.name,
            clearance_mm=args.clearance,
            wall_mm=args.wall,
            floor_mm=args.floor,
            standoff_height_mm=args.standoff,
            standoff_od_mm=args.standoff_od,
            lid_clearance_mm=args.lid_clearance,
            profile=args.profile,
        )
        parsed = parse_pcb(args.pcb)
        plan = plan_enclosure(
            parsed,
            args.name,
            clearance_mm=args.clearance,
            wall_mm=args.wall,
            floor_mm=args.floor,
            standoff_height_mm=args.standoff,
            standoff_od_mm=args.standoff_od,
            lid_clearance_mm=args.lid_clearance,
            profile=args.profile,
        )
        payload = {
            "ok": True,
            "name": args.name,
            "file": str(folder / "design.toml"),
            "board": parsed["board"],
            "mounting_holes": parsed["mounting_holes"],
            "connectors": parsed["connectors"],
            "assumptions": plan["assumptions"],
            "warnings": plan["warnings"],
        }
        if args.json:
            print(json.dumps(payload, indent=2, allow_nan=False))
        else:
            p = plan["parameters"]
            print(
                f"Created enclosure {args.name} ({p['shell_w']:g} × {p['shell_d']:g} × {p['shell_h']:g} mm)"
            )
            print(folder)
        return 0

    if action == "trace":
        result = ipc2221_trace(
            current_a=args.current_a,
            copper_oz=args.oz,
            temp_rise_c=args.rise_c,
            length_mm=args.length_mm,
            internal=args.internal,
            ambient_c=args.ambient_c,
        )
        if args.json:
            print(json.dumps(result, indent=2, allow_nan=False))
        else:
            print(
                f"{result['layer'].title()} trace: {result['min_width_mm']:.3f} mm "
                f"({result['min_width_mil']:.1f} mil) · {result['resistance_ohm']:.4f} Ω · "
                f"{result['voltage_drop_v']:.4f} V drop · {result['power_loss_w']:.4f} W"
            )
            for warning in result["warnings"]:
                print("Warning:", warning)
        return 0

    raise ValueError(f"Unknown electronics command {action!r}")
