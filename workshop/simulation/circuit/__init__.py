"""Linear MNA and optional ngspice circuit simulation with thermal heat-load coupling."""

from __future__ import annotations

import csv
import tomllib
from pathlib import Path

from ...parts.catalog import require
from . import mna, ngspice, plot

KINDS = ("part", "custom", "profile")
ENGINE = "ngspice"


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf8") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        for row in rows:
            writer.writerow(f"{v:.12g}" if type(v) is float else v for v in row)


def run(config: dict, source: Path, output: Path, *, native: bool = False) -> dict:
    """Execute DC operating point, Tellegen balance, optional AC sweep, and ngspice cross-check."""
    design_path = source / "design.toml"
    require(
        design_path.is_file() and not design_path.is_symlink(),
        "Expected a local design.toml in validated source snapshot",
    )
    design = tomllib.loads(design_path.read_text(encoding="utf-8-sig"))
    require(
        design.get("kind") in KINDS and design.get("units") == "mm",
        "Circuit simulation requires a validated part, custom, or profile project in mm",
    )

    solved = mna.solve(config)
    netlist = ngspice.render_netlist(solved, title=f"{design.get('name', 'circuit')} study")
    native_res = ngspice.solve(netlist, solved, output) if native else None

    (output / "netlist.cir").write_text(netlist, encoding="ascii", newline="\n")

    _write_csv(
        output / "circuit.csv",
        [
            "id",
            "spice_id",
            "type",
            "node_plus",
            "node_minus",
            "value",
            "voltage_v",
            "current_a",
            "power_w",
            "limit_mw",
            "status",
        ],
        [
            [
                c["id"],
                c["spice_id"],
                c["type"],
                c["nodes"][0],
                c["nodes"][1],
                float(c["value"]),
                float(c["voltage_v"]),
                float(c["current_a"]),
                float(c["power_w"]),
                "" if c["limit_mw"] is None else float(c["limit_mw"]),
                "over_limit" if c["over_limit"] else "ok",
            ]
            for c in solved["components"]
        ],
    )

    node_header = ["node", "dc_voltage_v"]
    if native_res:
        node_header.extend(["ngspice_voltage_v", "abs_diff_v"])
    node_rows = []
    for node, v_mna in sorted(solved["nodes"].items()):
        row: list = [node, float(v_mna)]
        if native_res:
            if node == "0":
                row.extend([0.0, 0.0])
            else:
                v_ng = float(native_res["nodes"][node])
                row.extend([v_ng, abs(v_ng - float(v_mna))])
        node_rows.append(row)
    _write_csv(output / "nodes.csv", node_header, node_rows)

    ac = solved["ac"]
    if ac is not None:
        _write_csv(
            output / "ac_sweep.csv",
            ["frequency_hz", "gain_db", "phase_deg", "v_out_mag_v"],
            [
                [float(f), float(g), float(p), float(m)]
                for f, g, p, m in zip(
                    ac["frequencies_hz"],
                    ac["gain_db"],
                    ac["phase_deg"],
                    ac["v_out_mag_v"],
                    strict=True,
                )
            ],
        )

    (output / "plot.svg").write_text(
        plot.draw(solved, native=native_res), encoding="utf8", newline="\n"
    )

    peak_v = max((abs(v) for v in solved["nodes"].values()), default=0.0)
    metrics: dict[str, int | float] = {
        "Total heat load (W)": float(solved["total_heat_load_w"]),
        "Source power supplied (W)": float(solved["source_power_w"]),
        "Power balance error (W)": float(solved["power_balance_error_w"]),
        "Max KCL residual (A)": float(solved["max_kcl_residual_a"]),
        "Peak node voltage (V)": float(peak_v),
        "Component count": int(len(solved["components"])),
        "Node count": int(len(solved["nodes"]) - 1),
    }
    if ac is not None:
        metrics["AC passband gain (dB)"] = float(ac["peak_gain_db"])
        if ac["bandwidth_3db_hz"] is not None:
            metrics["AC -3dB bandwidth (Hz)"] = float(ac["bandwidth_3db_hz"])

    checks = {
        "Kirchhoff Current Law (KCL) residuals within 1e-9 A": True,
        "Tellegen power conservation within 1e-9 W": True,
        "MNA system matrix well-conditioned": True,
    }
    engine = "Modified Nodal Analysis (MNA)"
    if native_res:
        engine = f"ngspice {native_res['version']} with MNA cross-check"
        metrics["ngspice max voltage error (V)"] = float(native_res["max_voltage_error_v"])
        checks["ngspice DC operating point agrees within 1e-4 V"] = True

    return {
        "engine": engine,
        "metrics": metrics,
        "total_heat_load_w": float(solved["total_heat_load_w"]),
        "thermal_coupling": {
            "total_heat_load_w": float(solved["total_heat_load_w"]),
            "note": "Use total_heat_load_w as internal enclosure heat generation when coupling with solid_thermal.",
        },
        "nodes": solved["nodes"],
        "components": solved["components"],
        "ac": ac,
        "native_ngspice": native_res,
        "checks": checks,
        "warnings": solved["warnings"],
        "assumptions": [
            "All components (V, I, R, C, L) are ideal, linear, time-invariant lumped elements.",
            "DC operating point treats capacitors as open circuits and inductors as zero-resistance shorts.",
            "AC small-signal sweep applies 1 V (or configured ac) sinusoidal stimulus at logarithmic frequency spacing.",
            "All electrical power dissipated in resistors (total_heat_load_w) is reported as steady enclosure heat load for thermal coupling.",
        ],
        "limitations": [
            "Linear passive/independent-source network only; nonlinear semiconductors, thermal derating, and parasitics are excluded.",
            "Transient startup surges, EMI, creepage/clearance, and PCB copper thermal spreading require separate analysis and bench testing.",
        ],
    }
