"""Standard SPICE netlist generator and optional ngspice batch cross-checker."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ... import apps
from ...parts.catalog import require

_VERSION_RE = re.compile(r"ngspice[- ]+(?:rework[- ]+)?(\d+(?:\.\d+)*)", re.IGNORECASE)
_KV_VOLTAGE_RE = re.compile(
    r"^(?:v\()?([A-Za-z0-9_.-]+)\)?\s*(?:=|\s)\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?)$"
)


def render_netlist(solved: dict, *, title: str = "CAD Workshop Circuit Study") -> str:
    """Render a deterministic SPICE .cir netlist from a solved MNA circuit."""
    clean_title = " ".join(str(title).splitlines()).strip() or "CAD Workshop Circuit"
    lines = [f"* {clean_title}"]
    ac_map = solved.get("ac_excitations", {})

    for comp in solved["components"]:
        sid = comp["spice_id"]
        n_plus, n_minus = comp["nodes"]
        val = comp["value"]
        ctype = comp["type"]
        if ctype in ("V", "I"):
            ac_val = ac_map.get(comp["id"], 0.0)
            lines.append(
                f"{sid} {n_plus} {n_minus} DC {val:.12g} AC {ac_val:.12g}"
            )
        else:
            lines.append(f"{sid} {n_plus} {n_minus} {val:.12g}")

    lines.append(".op")
    if solved.get("ac"):
        s = solved["settings"]
        lines.append(
            f".ac dec {s['points_per_decade']} {s['ac_start_hz']:.12g} {s['ac_stop_hz']:.12g}"
        )
    lines.append(".end")
    return "\n".join(lines) + "\n"


def executable() -> Path:
    """Locate ngspice without executing project-supplied paths."""
    override = os.environ.get("CAD_NGSPICE")
    if override:
        path = Path(override).expanduser()
        require(
            path.is_absolute() and path.is_file() and os.access(path, os.X_OK),
            "Set CAD_NGSPICE to an absolute executable path",
        )
        return path
    found = shutil.which("ngspice")
    if found:
        return Path(found)
    try:
        located = apps.locate("ngspice")
    except KeyError:
        located = None
    if located:
        return Path(located)
    raise ValueError(
        "Missing ngspice. Install ngspice on PATH or set CAD_NGSPICE to its absolute executable path."
    )


def parse_op_voltages(log: str, expected_nodes: list[str]) -> dict[str, float]:
    """Extract DC operating point node voltages from ngspice batch stdout."""
    want = {node.lower(): node for node in expected_nodes if node != "0"}
    parsed: dict[str, float] = {}
    in_table = False

    for raw_line in log.splitlines():
        line = raw_line.strip()
        if not line:
            if in_table and parsed:
                in_table = False
            continue
        low = line.lower()
        if low.startswith("node") and "voltage" in low:
            in_table = True
            continue
        if in_table and set(line.replace(" ", "")) <= {"-"}:
            continue
        if in_table and ("source" in low and "current" in low):
            in_table = False
            continue

        m = _KV_VOLTAGE_RE.match(line)
        if m:
            key = m.group(1).lower()
            if key in want:
                val = float(m.group(2).replace("D", "E").replace("d", "e"))
                require(math.isfinite(val), f"Non-finite ngspice voltage at {want[key]}")
                parsed[want[key]] = val

    missing = [node for node in expected_nodes if node != "0" and node not in parsed]
    require(
        not missing,
        f"ngspice output missing DC operating point voltage(s) for: {', '.join(missing)}",
    )
    return parsed


def solve(netlist_text: str, solved: dict, folder: Path) -> dict:
    """Run ngspice in batch mode and cross-check DC node voltages within 1e-4 V."""
    program = executable()
    with TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        cir = work / "netlist.cir"
        cir.write_text(netlist_text, encoding="ascii", newline="\n")
        try:
            proc = subprocess.run(
                [str(program), "-b", cir.name],
                cwd=work,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=45,
                check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(
                "ngspice could not start or exceeded the 45 second limit"
            ) from exc

        log = proc.stdout.decode("utf8", "replace")
        require(
            proc.returncode == 0
            and "simulation aborted" not in log.lower()
            and "fatal error" not in log.lower()
            and "singular matrix" not in log.lower(),
            "ngspice simulation failed. Check netlist syntax and operating point.",
        )

    ver_match = _VERSION_RE.search(log)
    version = ver_match.group(1) if ver_match else "unknown"
    expected_nodes = [n for n in solved["nodes"] if n != "0"]
    ng_voltages = parse_op_voltages(log, expected_nodes)

    errors = [
        abs(ng_voltages[node] - solved["nodes"][node]) for node in expected_nodes
    ]
    max_err = max(errors, default=0.0)
    require(
        max_err <= 1e-4,
        f"ngspice DC node voltages differ from MNA by {max_err:.6g} V (> 1e-4 V)",
    )
    return {
        "version": version,
        "nodes": ng_voltages,
        "max_voltage_error_v": float(max_err),
    }
