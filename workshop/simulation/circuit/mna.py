"""Linear Modified Nodal Analysis (MNA) DC operating point and AC small-signal solver."""

from __future__ import annotations

import math
import re
from collections import deque
from dataclasses import dataclass

import numpy as np

from ...parts.catalog import number, require

_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,31}$")
_NODE_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
_VALID_TYPES = ("V", "I", "R", "C", "L")


@dataclass(frozen=True)
class Component:
    id: str
    spice_id: str
    type: str
    n_plus: str
    n_minus: str
    value: float
    limit_mw: float | None = None
    ac: float | None = None


@dataclass(frozen=True)
class AnalysisSettings:
    ac_start_hz: float
    ac_stop_hz: float
    points_per_decade: int
    max_total_power_w: float | None
    output_node: str | None


def _norm_node(raw: str) -> str:
    require(
        isinstance(raw, str) and bool(_NODE_RE.fullmatch(raw)),
        f"Invalid circuit node name {raw!r}",
    )
    return "0" if raw.lower() in ("0", "gnd") else raw


def _spice_name(comp_id: str, kind: str) -> str:
    return comp_id if comp_id[0].upper() == kind else f"{kind}_{comp_id}"


def parse_circuit(config: dict) -> tuple[list[Component], AnalysisSettings]:
    """Validate circuit topology schema, node invariants, and analysis settings."""
    require(isinstance(config, dict), "Circuit configuration must be a table")
    unknown_top = set(config) - {"components", "analysis", "title", "description"}
    require(not unknown_top, f"Unknown circuit keys: {', '.join(sorted(unknown_top))}")

    raw_comps = config.get("components")
    require(
        isinstance(raw_comps, list) and 1 <= len(raw_comps) <= 256,
        "Supply 1 to 256 [[components]] entries",
    )

    seen_ids: set[str] = set()
    seen_spice: set[str] = set()
    node_fold_map: dict[str, str] = {"0": "0"}
    components: list[Component] = []

    for row in raw_comps:
        require(isinstance(row, dict), "Each component must be a table")
        unknown = set(row) - {"id", "type", "nodes", "value", "limit_mw", "ac"}
        require(not unknown, f"Unknown component fields: {', '.join(sorted(unknown))}")
        for key in ("id", "type", "nodes", "value"):
            require(key in row, f"Component missing {key}")

        cid = row["id"]
        require(
            isinstance(cid, str) and bool(_ID_RE.fullmatch(cid)),
            f"Invalid component id {cid!r}",
        )
        require(cid.lower() not in seen_ids, f"Duplicate component id {cid!r}")
        seen_ids.add(cid.lower())

        ctype = row["type"]
        require(
            isinstance(ctype, str) and ctype in _VALID_TYPES,
            f"Component {cid} type must be one of {_VALID_TYPES}",
        )
        sp_id = _spice_name(cid, ctype)
        require(
            sp_id.lower() not in seen_spice,
            f"SPICE element name collision for {cid!r}",
        )
        seen_spice.add(sp_id.lower())

        nodes = row["nodes"]
        require(
            isinstance(nodes, list) and len(nodes) == 2,
            f"Component {cid} must define nodes = [n_plus, n_minus]",
        )
        np_name = _norm_node(nodes[0])
        nm_name = _norm_node(nodes[1])
        require(np_name != nm_name, f"Component {cid} connects node {np_name} to itself")

        for node in (np_name, nm_name):
            folded = node.lower()
            if folded in node_fold_map:
                require(
                    node_fold_map[folded] == node,
                    f"Case-ambiguous node names {node!r} and {node_fold_map[folded]!r}",
                )
            else:
                node_fold_map[folded] = node

        val = float(number(row["value"], f"{cid}.value", -1e12, 1e12))
        if ctype == "R":
            number(val, f"{cid}.value", 1e-6, 1e12)
        elif ctype == "C":
            number(val, f"{cid}.value", 1e-15, 1e3)
        elif ctype == "L":
            number(val, f"{cid}.value", 1e-12, 1e3)
        else:
            number(val, f"{cid}.value", -1e4, 1e4)

        limit_mw = None
        if "limit_mw" in row and row["limit_mw"] is not None:
            limit_mw = float(number(row["limit_mw"], f"{cid}.limit_mw", 1e-6, 1e9))

        ac = None
        if "ac" in row and row["ac"] is not None:
            ac = float(number(row["ac"], f"{cid}.ac", -1e4, 1e4))

        components.append(
            Component(
                id=cid,
                spice_id=sp_id,
                type=ctype,
                n_plus=np_name,
                n_minus=nm_name,
                value=val,
                limit_mw=limit_mw,
                ac=ac,
            )
        )

    all_nodes = {c.n_plus for c in components} | {c.n_minus for c in components}
    require("0" in all_nodes, "Circuit requires ground node '0' or 'gnd'")

    raw_analysis = config.get("analysis", {})
    require(isinstance(raw_analysis, dict), "analysis must be a table")
    unknown_a = set(raw_analysis) - {
        "ac_start_hz",
        "ac_stop_hz",
        "points_per_decade",
        "max_total_power_w",
        "output_node",
    }
    require(not unknown_a, f"Unknown analysis keys: {', '.join(sorted(unknown_a))}")

    ac_start = float(number(raw_analysis.get("ac_start_hz", 10.0), "ac_start_hz", 1e-3, 1e9))
    ac_stop = float(
        number(raw_analysis.get("ac_stop_hz", 1e6), "ac_stop_hz", ac_start * 1.0001, 1e12)
    )
    pts_raw = raw_analysis.get("points_per_decade", 10)
    require(
        type(pts_raw) is int and 1 <= pts_raw <= 200,
        "points_per_decade must be an integer between 1 and 200",
    )
    max_power = None
    if raw_analysis.get("max_total_power_w") is not None:
        max_power = float(
            number(raw_analysis["max_total_power_w"], "max_total_power_w", 1e-9, 1e6)
        )
    out_node = None
    if raw_analysis.get("output_node") is not None:
        out_node = _norm_node(raw_analysis["output_node"])
        require(
            out_node != "0" and out_node in all_nodes,
            f"output_node {out_node!r} must name a non-ground circuit node",
        )

    settings = AnalysisSettings(
        ac_start_hz=ac_start,
        ac_stop_hz=ac_stop,
        points_per_decade=pts_raw,
        max_total_power_w=max_power,
        output_node=out_node,
    )
    return components, settings


def _check_graph(components: list[Component], nodes: list[str]) -> None:
    """Ensure full connectivity to ground, DC paths to ground, and no V/L loops."""
    adj_all: dict[str, list[str]] = {n: [] for n in nodes + ["0"]}
    adj_dc: dict[str, list[str]] = {n: [] for n in nodes + ["0"]}
    for c in components:
        adj_all[c.n_plus].append(c.n_minus)
        adj_all[c.n_minus].append(c.n_plus)
        if c.type in ("R", "V", "L"):
            adj_dc[c.n_plus].append(c.n_minus)
            adj_dc[c.n_minus].append(c.n_plus)

    def reachable(adj: dict[str, list[str]]) -> set[str]:
        seen = {"0"}
        q = deque(["0"])
        while q:
            cur = q.popleft()
            for nxt in adj[cur]:
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        return seen

    all_set = set(nodes) | {"0"}
    disconnected = sorted(all_set - reachable(adj_all))
    require(
        not disconnected,
        f"Disconnected circuit node(s) with no path to ground: {', '.join(disconnected)}",
    )
    dc_isolated = sorted(all_set - reachable(adj_dc))
    require(
        not dc_isolated,
        f"Floating DC node(s) with no resistive/source path to ground: {', '.join(dc_isolated)}",
    )

    vl = [c for c in components if c.type in ("V", "L")]
    if vl:
        node_idx = {n: i for i, n in enumerate(nodes)}
        inc = np.zeros((len(vl), len(nodes)), dtype=np.float64)
        for row_i, c in enumerate(vl):
            if c.n_plus != "0":
                inc[row_i, node_idx[c.n_plus]] += 1.0
            if c.n_minus != "0":
                inc[row_i, node_idx[c.n_minus]] -= 1.0
        rank = int(np.linalg.matrix_rank(inc))
        require(
            rank == len(vl),
            "Voltage-source or DC inductor loop detected (singular KVL constraints)",
        )


def _ac_excitations(components: list[Component]) -> dict[str, float]:
    explicit = {c.id: c.ac for c in components if c.ac is not None}
    if explicit:
        return {c.id: explicit.get(c.id, 0.0) for c in components}
    for kind in ("V", "I"):
        for c in components:
            if c.type == kind:
                return {item.id: (1.0 if item.id == c.id else 0.0) for item in components}
    return {c.id: 0.0 for c in components}


def _choose_output_node(
    nodes: list[str], components: list[Component], ac_map: dict[str, float], requested: str | None
) -> str:
    if requested is not None:
        return requested
    driven = {
        c.n_plus if c.n_minus == "0" else c.n_minus
        for c in components
        if c.type == "V" and ac_map.get(c.id, 0.0) != 0.0 and "0" in (c.n_plus, c.n_minus)
    }
    candidates = [n for n in nodes if n not in driven]
    if not candidates:
        candidates = list(nodes)
    for preferred in ("vout", "out", "vfilt", "load"):
        for cand in candidates:
            if cand.lower() == preferred:
                return cand
    return candidates[-1]


def solve(config: dict) -> dict:
    """Solve DC operating point (with KCL/Tellegen checks) and AC sweep when reactive."""
    components, settings = parse_circuit(config)
    nodes = sorted(
        ({c.n_plus for c in components} | {c.n_minus for c in components}) - {"0"}
    )
    require(bool(nodes), "Circuit has no non-ground nodes")
    _check_graph(components, nodes)

    node_idx = {n: i for i, n in enumerate(nodes)}
    vl = [c for c in components if c.type in ("V", "L")]
    vl_idx = {c.id: i for i, c in enumerate(vl)}
    n_nodes = len(nodes)
    dim = n_nodes + len(vl)

    a_dc = np.zeros((dim, dim), dtype=np.float64)
    b_dc = np.zeros(dim, dtype=np.float64)

    for c in components:
        ip = node_idx.get(c.n_plus)
        im = node_idx.get(c.n_minus)
        if c.type == "R":
            g = 1.0 / c.value
            if ip is not None:
                a_dc[ip, ip] += g
            if im is not None:
                a_dc[im, im] += g
            if ip is not None and im is not None:
                a_dc[ip, im] -= g
                a_dc[im, ip] -= g
        elif c.type in ("V", "L"):
            k = n_nodes + vl_idx[c.id]
            if ip is not None:
                a_dc[ip, k] += 1.0
                a_dc[k, ip] += 1.0
            if im is not None:
                a_dc[im, k] -= 1.0
                a_dc[k, im] -= 1.0
            if c.type == "V":
                b_dc[k] = c.value
        elif c.type == "I":
            if ip is not None:
                b_dc[ip] -= c.value
            if im is not None:
                b_dc[im] += c.value

    cond = float(np.linalg.cond(a_dc))
    require(
        math.isfinite(cond) and cond < 1e14,
        "Circuit DC MNA matrix is singular or poorly conditioned",
    )
    try:
        x_dc = np.linalg.solve(a_dc, b_dc)
    except np.linalg.LinAlgError as exc:
        raise ValueError("Failed to solve circuit MNA equations") from exc
    require(np.isfinite(x_dc).all(), "Non-finite DC operating point solution")

    v_node = {"0": 0.0, **{n: float(x_dc[i]) for i, n in enumerate(nodes)}}
    comp_results: list[dict] = []
    leaving = {n: 0.0 for n in nodes}
    warnings: list[str] = []

    for c in components:
        v_drop = v_node[c.n_plus] - v_node[c.n_minus]
        if c.type == "R":
            i_branch = v_drop / c.value
        elif c.type == "C":
            i_branch = 0.0
        elif c.type in ("V", "L"):
            i_branch = float(x_dc[n_nodes + vl_idx[c.id]])
        else:  # I
            i_branch = c.value

        power_w = v_drop * i_branch
        if c.n_plus != "0":
            leaving[c.n_plus] += i_branch
        if c.n_minus != "0":
            leaving[c.n_minus] -= i_branch

        over_limit = bool(c.limit_mw is not None and power_w * 1000.0 > c.limit_mw)
        if over_limit:
            warnings.append(
                f"Component {c.id} dissipates {power_w * 1000.0:.2f} mW, exceeding limit_mw = {c.limit_mw:g} mW."
            )

        comp_results.append(
            {
                "id": c.id,
                "spice_id": c.spice_id,
                "type": c.type,
                "nodes": [c.n_plus, c.n_minus],
                "value": c.value,
                "ac": c.ac,
                "voltage_v": v_drop,
                "current_a": i_branch,
                "power_w": power_w,
                "limit_mw": c.limit_mw,
                "over_limit": over_limit,
            }
        )

    max_abs_i = max((abs(row["current_a"]) for row in comp_results), default=0.0)
    max_kcl = max(abs(val) for val in leaving.values())
    require(
        max_kcl <= 1e-9 * max(1.0, max_abs_i),
        f"KCL residual {max_kcl:.3e} A exceeded tolerance",
    )

    p_passive = sum(row["power_w"] for row in comp_results if row["type"] in ("R", "C", "L"))
    p_sources = sum(row["power_w"] for row in comp_results if row["type"] in ("V", "I"))
    power_err = abs(p_passive + p_sources)
    require(
        power_err <= 1e-9 * max(1.0, abs(p_passive)),
        f"Tellegen power conservation residual {power_err:.3e} W exceeded tolerance",
    )

    total_heat_load_w = sum(row["power_w"] for row in comp_results if row["type"] == "R")
    if settings.max_total_power_w is not None and total_heat_load_w > settings.max_total_power_w:
        warnings.append(
            f"Total dissipated heat load {total_heat_load_w:.4g} W exceeds max_total_power_w = {settings.max_total_power_w:g} W."
        )

    # AC frequency sweep when reactive elements (C or L) exist.
    ac_result = None
    has_reactive = any(c.type in ("C", "L") for c in components)
    ac_map = _ac_excitations(components)
    if has_reactive:
        g_mna = np.zeros((dim, dim), dtype=np.complex128)
        c_mna = np.zeros((dim, dim), dtype=np.complex128)
        b_ac = np.zeros(dim, dtype=np.complex128)

        for c in components:
            ip = node_idx.get(c.n_plus)
            im = node_idx.get(c.n_minus)
            if c.type == "R":
                g = 1.0 / c.value
                if ip is not None:
                    g_mna[ip, ip] += g
                if im is not None:
                    g_mna[im, im] += g
                if ip is not None and im is not None:
                    g_mna[ip, im] -= g
                    g_mna[im, ip] -= g
            elif c.type == "C":
                cap = c.value
                if ip is not None:
                    c_mna[ip, ip] += cap
                if im is not None:
                    c_mna[im, im] += cap
                if ip is not None and im is not None:
                    c_mna[ip, im] -= cap
                    c_mna[im, ip] -= cap
            elif c.type in ("V", "L"):
                k = n_nodes + vl_idx[c.id]
                if ip is not None:
                    g_mna[ip, k] += 1.0
                    g_mna[k, ip] += 1.0
                if im is not None:
                    g_mna[im, k] -= 1.0
                    g_mna[k, im] -= 1.0
                if c.type == "V":
                    b_ac[k] = ac_map[c.id]
                else:
                    c_mna[k, k] -= c.value
            elif c.type == "I":
                mag = ac_map[c.id]
                if ip is not None:
                    b_ac[ip] -= mag
                if im is not None:
                    b_ac[im] += mag

        out_node = _choose_output_node(nodes, components, ac_map, settings.output_node)
        out_idx = node_idx[out_node]
        decades = math.log10(settings.ac_stop_hz / settings.ac_start_hz)
        n_pts = max(2, int(round(decades * settings.points_per_decade)) + 1)
        freqs = np.geomspace(settings.ac_start_hz, settings.ac_stop_hz, n_pts)

        v_ac_mags = [
            abs(ac_map[c.id]) for c in components if c.type == "V" and ac_map[c.id] != 0.0
        ]
        ref_mag = max(v_ac_mags) if v_ac_mags else 1.0

        def eval_gain_db(freq_hz: float) -> tuple[float, float, float]:
            omega = 2.0 * math.pi * freq_hz
            mat = g_mna + 1j * omega * c_mna
            try:
                sol = np.linalg.solve(mat, b_ac)
            except np.linalg.LinAlgError as exc:
                raise ValueError(f"AC MNA matrix singular at {freq_hz:g} Hz") from exc
            v_out = sol[out_idx]
            mag = float(abs(v_out))
            return (
                float(20.0 * math.log10(max(mag / ref_mag, 1e-15))),
                float(math.degrees(np.angle(v_out))),
                mag,
            )

        gain_db: list[float] = []
        phase_deg: list[float] = []
        v_mag_list: list[float] = []
        for freq in freqs:
            g_val, p_val, m_val = eval_gain_db(float(freq))
            gain_db.append(g_val)
            phase_deg.append(p_val)
            v_mag_list.append(m_val)

        peak_db = max(gain_db)
        target_db = peak_db - 3.0
        bw_hz: float | None = None

        def bisect_cutoff(f_lo: float, g_lo: float, f_hi: float) -> float:
            lo_log = math.log10(f_lo)
            hi_log = math.log10(f_hi)
            falling = g_lo >= target_db
            for _ in range(24):
                mid_log = 0.5 * (lo_log + hi_log)
                g_mid, _, _ = eval_gain_db(10.0 ** mid_log)
                if (g_mid >= target_db) == falling:
                    lo_log = mid_log
                else:
                    hi_log = mid_log
            return float(10.0 ** (0.5 * (lo_log + hi_log)))

        if gain_db[0] >= peak_db - 0.5:
            for i in range(len(freqs) - 1):
                g1, g2 = gain_db[i], gain_db[i + 1]
                if g1 >= target_db > g2:
                    bw_hz = bisect_cutoff(float(freqs[i]), g1, float(freqs[i + 1]))
                    break
        else:
            for i in range(len(freqs) - 1):
                g1, g2 = gain_db[i], gain_db[i + 1]
                if (g1 - target_db) * (g2 - target_db) <= 0 and g1 != g2:
                    bw_hz = bisect_cutoff(float(freqs[i]), g1, float(freqs[i + 1]))
                    break

        ac_result = {
            "output_node": out_node,
            "reference_mag": ref_mag,
            "frequencies_hz": [float(f) for f in freqs],
            "gain_db": gain_db,
            "phase_deg": phase_deg,
            "v_out_mag_v": v_mag_list,
            "peak_gain_db": float(peak_db),
            "bandwidth_3db_hz": bw_hz,
        }

    return {
        "nodes": v_node,
        "components": comp_results,
        "ac_excitations": ac_map,
        "settings": {
            "ac_start_hz": settings.ac_start_hz,
            "ac_stop_hz": settings.ac_stop_hz,
            "points_per_decade": settings.points_per_decade,
            "max_total_power_w": settings.max_total_power_w,
        },
        "total_heat_load_w": float(total_heat_load_w),
        "source_power_w": float(-p_sources),
        "power_balance_error_w": float(power_err),
        "max_kcl_residual_a": float(max_kcl),
        "condition_number": cond,
        "ac": ac_result,
        "warnings": warnings,
    }
