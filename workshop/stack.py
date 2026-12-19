"""Software stack inventory and append-only candidate benchmark ledger."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit

from . import apps, core, freecad, localdb, vet
from .app import scad_runtime
from .capabilities import station
from .parts.catalog import require
from .review.records import regular

DB_NAME = "stack_benchmarks.sqlite3"
SCHEMA_VERSION = 1
TABLES = {
    "journal": (
        "CREATE TABLE journal ("
        "seq INTEGER PRIMARY KEY, "
        "payload TEXT NOT NULL, "
        "prev_digest TEXT NOT NULL, "
        "digest TEXT NOT NULL)"
    )
}
GENESIS = "0" * 64
MAX_JSON_BYTES = 65_536
MAX_REPORT_BYTES = 1_048_576
EVIDENCE_KINDS = ("vet_decision", "benchmark_trial", "synthetic_probe", "manual_review", "lab_campaign")
DECISIONS = ("adopted", "rejected")
ADOPTION_MODES = ("drop_in", "adapter")
ADAPTER_PARITY_FLOOR = 60.0
ADAPTER_SUPERIOR_PARITY = 80.0
ADAPTER_MEMORY_DELTA_ALLOWANCE_MIB = 128.0

SLOTS = (
    {"id": "assembly", "label": "Assemblies", "description": "Native mechanical assemblies, joints, motion studies and interference checks."},
    {"id": "brep_kernel", "label": "B-Rep Kernel", "description": "Parametric solid modeling and OpenCascade geometry kernels."},
    {"id": "mesh_compiler", "label": "Mesh Compiler", "description": "Isolated CSG mesh compilation for prepared parametric edits."},
    {"id": "drafting_2d", "label": "2D Drafting & Docs", "description": "DXF drafting, planar geometry, PDF rendering and image checks."},
    {"id": "bim_ifc", "label": "BIM & IFC", "description": "IFC exchange, architectural modeling and desktop FreeCAD handoff."},
    {"id": "renderer", "label": "Renderer", "description": "Offline visualization and native Cycles/Eevee rendering."},
    {"id": "simulation", "label": "Simulation", "description": "Numerical computing and optional native engineering solvers."},
    {"id": "manufacturing", "label": "Manufacturing", "description": "3MF mesh containers, slicing and print preparation tools."},
    {"id": "ui_and_agents", "label": "UI & Agents", "description": "Local web workspace, runtime telemetry, VCS and agent CLI."},
)
SLOT_IDS = frozenset(item["id"] for item in SLOTS)

_SP = ["workshop-parts", "workshop-fabrication"]
_PL = ["workshop-plans", "workshop-buildings"]
_BM = ["workshop-buildings", "workshop-review"]
_SM = ["workshop-simulation", "workshop-intent"]
_MF = ["workshop-manufacturing", "workshop-parts"]
_UI = ["workshop-start", "workshop-tool-review"]

# (id, name, slot, category, license, purpose, skills)
_META_ROWS = (
    ("solidcraft", "SolidCraft CLI", "assembly", "native_app", "MIT OR Apache-2.0", "Check native assemblies and saved motion studies independently of part exports.", ["workshop-stack-solidcraft"]),
    ("build123d", "build123d", "brep_kernel", "python_dependency", "Apache-2.0", "Parametric B-Rep solid modeling API for parts, cabinetry and enclosures.", _SP),
    ("cadquery-ocp", "CadQuery OCP", "brep_kernel", "python_dependency", "Apache-2.0 / LGPL-2.1", "OpenCascade Python bindings backing B-Rep geometry and STEP export.", _SP),
    ("lib3mf", "lib3mf", "manufacturing", "python_dependency", "BSD-2-Clause", "3MF mesh packaging and validation for print deliverables.", _MF),
    ("ezdxf", "ezdxf", "drafting_2d", "python_dependency", "MIT", "Orthogonal 2D DXF generation and reading for floor plans and templates.", _PL),
    ("ifcopenshell", "IfcOpenShell", "bim_ifc", "python_dependency", "LGPL-3.0-or-later", "IFC4 building information export, reading and validation.", _BM),
    ("numpy", "NumPy", "simulation", "python_dependency", "BSD-3-Clause", "Array math backing geometry checks, meshes and engineering studies.", _SM),
    ("scipy", "SciPy", "simulation", "python_dependency", "BSD-3-Clause", "Numerical optimization and solvers for engineering calculations.", _SM),
    ("opencv-python-headless", "OpenCV (headless)", "drafting_2d", "python_dependency", "Apache-2.0", "Local image calibration and contour extraction for capture workflows.", ["workshop-capture", "workshop-plans"]),
    ("shapely", "Shapely", "drafting_2d", "python_dependency", "BSD-3-Clause", "2D planar boolean operations, nesting and clearance checks.", ["workshop-plans", "workshop-fabrication"]),
    ("reportlab", "ReportLab", "drafting_2d", "python_dependency", "BSD-3-Clause", "Scaled vector PDF drawing sheets and cut-plan documents.", ["workshop-plans", "workshop-delivery"]),
    ("pypdf", "pypdf", "drafting_2d", "python_dependency", "BSD-3-Clause", "PDF inspection, page assembly and scale verification.", ["workshop-plans", "workshop-review"]),
    ("pypdfium2", "pypdfium2", "drafting_2d", "python_dependency", "Apache-2.0 / BSD-3-Clause", "PDF-to-raster rendering for local sheet preview in the workshop UI.", ["workshop-plans", "workshop-review"]),
    ("psutil", "psutil", "ui_and_agents", "python_dependency", "BSD-3-Clause", "Read-only CPU and RAM telemetry for local capacity scheduling.", ["workshop-machine", "workshop-lab"]),
    ("openscad", "OpenSCAD", "mesh_compiler", "sandboxed_runtime", "GPL-2.0-or-later", "Pinned isolated CSG compiler for prepared parametric enclosure edits.", ["workshop-parts", "workshop-tool-review"]),
    ("git", "Git", "ui_and_agents", "native_app", "GPL-2.0-only", "Version control for workshop source and private project history.", ["workshop-start", "workshop-delivery"]),
    ("freecad", "FreeCAD", "bim_ifc", "native_app", "LGPL-2.0-or-later", "Desktop BIM/NativeIFC authoring and bundled FEM solver host.", _BM),
    ("codex", "Codex CLI", "ui_and_agents", "native_app", "Apache-2.0", "Optional local coding agent CLI referenced by workstation profile.", ["workshop-benchmarks", "workshop-start"]),
    ("prusaslicer", "PrusaSlicer", "manufacturing", "native_app", "AGPL-3.0", "Desktop slicer handoff for operator-controlled FDM print settings.", _MF),
    ("librecad", "LibreCAD", "drafting_2d", "native_app", "GPL-2.0-only", "Optional 2D DXF drafting companion for visual review and edits.", ["workshop-plans", "workshop-review"]),
    ("blender", "Blender", "renderer", "native_app", "GPL-3.0-or-later", "Stock offline renderer for Cycles/Eevee studio stills and comparisons.", ["workshop-lab", "workshop-machine"]),
    ("kicad", "KiCad", "drafting_2d", "native_app", "GPL-3.0-or-later", "Optional PCB layout and schematic EDA suite for electronics handoff.", ["workshop-electronics", "workshop-manufacturing"]),
    ("ngspice", "ngspice", "simulation", "optional_solver", "BSD-3-Clause", "Optional SPICE circuit simulator for electronics analysis.", ["workshop-electronics", "workshop-simulation"]),
    ("ccx", "CalculiX (ccx)", "simulation", "optional_solver", "GPL-2.0-or-later", "Optional native FEA solver for structural stress and deflection studies.", _SM),
    ("gmsh", "Gmsh", "simulation", "optional_solver", "GPL-2.0-or-later", "Optional tetrahedral mesher paired with CalculiX structural studies.", _SM),
    ("elmer", "ElmerSolver", "simulation", "optional_solver", "LGPL-2.1", "Optional multiphysics solver for coupled thermal and field studies.", _SM),
    ("energyplus", "EnergyPlus", "simulation", "optional_solver", "BSD-3-Clause-LBNL", "Optional whole-building energy simulation engine.", ["workshop-simulation", "workshop-buildings"]),
    ("pychrono_python", "PyChrono", "simulation", "optional_solver", "BSD-3-Clause", "Optional multibody dynamics interpreter for door and mechanism motion.", _SM),
    ("blockMesh", "OpenFOAM blockMesh", "simulation", "optional_solver", "GPL-3.0-or-later", "Optional OpenFOAM structured hexahedral mesh generator for bore flow.", _SM),
    ("checkMesh", "OpenFOAM checkMesh", "simulation", "optional_solver", "GPL-3.0-or-later", "Optional OpenFOAM mesh quality verifier before CFD solves.", _SM),
    ("icoFoam", "OpenFOAM icoFoam", "simulation", "optional_solver", "GPL-3.0-or-later", "Optional OpenFOAM incompressible laminar flow solver.", _SM),
    ("workshop-web-ui", "CAD Workshop Web UI", "ui_and_agents", "builtin", "MIT", "Localhost authenticated HTML/JS/CSS workspace and 3D preview viewer.", _UI),
)
METADATA = {
    cid: {"name": name, "slot": slot, "category": cat, "license": lic, "purpose": purp, "skills": skills}
    for cid, name, slot, cat, lic, purp, skills in _META_ROWS
}

RECORD_REQUIRED = frozenset({
    "slot", "incumbent_id", "candidate_name", "candidate_version", "candidate_license",
    "source_url", "tested_on", "evidence_kind", "evidence_sha256", "metrics", "policy",
})
RECORD_ALLOWED = RECORD_REQUIRED | {"op", "action", "notes", "adoption_mode"}
METRIC_KEYS = frozenset({
    "tolerance_pass", "max_error_mm", "incumbent_runtime_ms", "candidate_runtime_ms",
    "incumbent_memory_mib", "candidate_memory_mib", "feature_parity_pct",
    "regression_count", "repeat_count",
})
POLICY_KEYS = frozenset(vet.QUESTIONS)
DECIDE_ALLOWED = frozenset({"op", "action", "id", "decision", "rationale", "skill_reviewed"})


def _db_path(home: Path) -> Path:
    return Path(home) / ".cad" / DB_NAME


def _no_duplicate(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate JSON field.")
    return obj


def _decode(raw: bytes | str):
    try:
        return json.loads(raw, object_pairs_hook=_no_duplicate)
    except (UnicodeDecodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON payload.") from exc


def _canonical(data) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _text(value, field: str, limit: int = 180, *, allow_empty: bool = False) -> str:
    require(isinstance(value, str), f"{field} must be text.")
    require(len(value) <= limit, f"{field} exceeds {limit} characters.")
    if not allow_empty:
        require(bool(value.strip()), f"{field} is required.")
    if value:
        ok = (
            all(ch.isprintable() or ch in ("\n", "\t") for ch in value)
            if field == "notes"
            else value.isprintable()
        )
        require(ok, f"{field} contains control characters.")
    return value


def _number(value, field: str, *, positive: bool = False, maximum: float | None = None) -> float:
    require(not isinstance(value, bool) and isinstance(value, (int, float)), f"{field} must be a number.")
    out = float(value)
    require(math.isfinite(out), f"{field} must be finite.")
    require(out > 0.0 if positive else out >= 0.0, f"{field} out of range.")
    if maximum is not None:
        require(out <= maximum, f"{field} must be at most {maximum}.")
    return out


def _whole(value, field: str) -> int:
    require(type(value) is int and 0 <= value <= 1_000_000, f"{field} must be a whole non-negative integer.")
    return value


def _validate_url(value) -> str:
    url_text = _text(value, "source_url", 512)
    parts = urlsplit(url_text)
    require(
        parts.scheme == "https"
        and bool(parts.hostname)
        and not (parts.username or parts.password or parts.query or parts.fragment),
        "Use a public HTTPS source URL without credentials, query or fragment.",
    )
    return url_text


def _validate_date(value) -> str:
    text = _text(value, "tested_on", 10)
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("tested_on must use YYYY-MM-DD.") from exc
    require(parsed.isoformat() == text, "tested_on must use YYYY-MM-DD.")
    require(parsed <= date.today(), "tested_on cannot be in the future.")
    return text


def _suggested_skill(candidate_name: str, slot: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", candidate_name.lower()).strip("-") or slot.replace("_", "-")
    return f"workshop-stack-{slug[:40]}"


def _openscad_bundle_exists() -> bool:
    candidates = (
        Path.home() / ".cache" / "workshop-start" / "openscad-2021.01-amd64" / "runtime",
        Path.home() / ".cache" / "cad-workshop" / "openscad-2021.01-amd64" / "runtime",
    )
    for bundle in candidates:
        try:
            if bundle.is_dir() and not bundle.is_symlink():
                return True
        except OSError:
            continue
    return False


def inventory() -> dict:
    """Build component inventory using filesystem/metadata checks only (zero subprocesses)."""
    pyproject = core.read_toml(apps.ROOT / "pyproject.toml")["project"]
    ws_version = str(pyproject["version"])
    pinned_py = dict(dep.split("==") for dep in pyproject["dependencies"])
    paths = station.programs()

    components = []
    for cid, meta in METADATA.items():
        if cid in pinned_py:
            try:
                actual = metadata.version(cid)
            except metadata.PackageNotFoundError:
                actual = None
            installed, pinned_version = actual is not None, pinned_py[cid]
            detected_version = station.version(actual) if actual else None
        elif cid == "solidcraft":
            from .adapters import solidcraft

            installed = solidcraft.find_assembly_cli() is not None
            pinned_version, detected_version = "system-optional", None
        elif cid == "openscad":
            installed = _openscad_bundle_exists()
            pinned_version = f"{scad_runtime.VERSION} ({scad_runtime.PIN[:12]})"
            detected_version = scad_runtime.VERSION if installed else None
        elif cid == "freecad":
            installed, pinned_version, detected_version = bool(paths.get("freecad")), freecad.FREECAD_VERSION, None
        elif cid == "workshop-web-ui":
            installed, pinned_version, detected_version = True, ws_version, ws_version
        else:
            installed, pinned_version, detected_version = bool(paths.get(cid)), "system-optional", None
        components.append({
            "id": cid, "name": meta["name"], "slot": meta["slot"], "category": meta["category"],
            "license": meta["license"], "purpose": meta["purpose"], "installed": installed,
            "pinned_version": pinned_version, "detected_version": detected_version, "skills": list(meta["skills"]),
        })
    return {"slots": [dict(s) for s in SLOTS], "components": components}


def _validate_record_data(payload: dict) -> dict:
    require(isinstance(payload, dict), "Expected a JSON object.")
    extra = set(payload) - RECORD_ALLOWED
    require(not extra, f"Unexpected field(s): {', '.join(sorted(extra))}.")
    missing = RECORD_REQUIRED - set(payload)
    require(not missing, f"Missing required field(s): {', '.join(sorted(missing))}.")

    slot = payload["slot"]
    require(isinstance(slot, str) and slot in SLOT_IDS, "Select a valid stack slot.")
    incumbent_id = payload["incumbent_id"]
    require(isinstance(incumbent_id, str) and incumbent_id in METADATA, "Unknown incumbent component.")
    require(METADATA[incumbent_id]["slot"] == slot, "incumbent_id does not belong to the selected slot.")
    candidate_name = _text(payload["candidate_name"], "candidate_name", 120)
    candidate_version = _text(payload["candidate_version"], "candidate_version", 80)
    candidate_license = _text(payload["candidate_license"], "candidate_license", 120)
    source_url = _validate_url(payload["source_url"])
    tested_on = _validate_date(payload["tested_on"])
    evidence_kind = payload["evidence_kind"]
    require(isinstance(evidence_kind, str) and evidence_kind in EVIDENCE_KINDS, "Select a valid evidence_kind.")
    evidence_sha256 = payload["evidence_sha256"]
    require(
        isinstance(evidence_sha256, str) and bool(re.fullmatch(r"[0-9a-f]{64}", evidence_sha256)),
        "evidence_sha256 must be a 64-character lowercase hex SHA-256.",
    )
    notes = _text(payload.get("notes", ""), "notes", 1000, allow_empty=True)
    adoption_mode = payload.get("adoption_mode", "drop_in")
    require(
        isinstance(adoption_mode, str) and adoption_mode in ADOPTION_MODES,
        "adoption_mode must be drop_in or adapter.",
    )

    raw_m = payload["metrics"]
    require(isinstance(raw_m, dict) and set(raw_m) == METRIC_KEYS, "metrics must include exact measurement fields.")
    require(type(raw_m["tolerance_pass"]) is bool, "tolerance_pass must be boolean.")
    metrics = {
        "tolerance_pass": raw_m["tolerance_pass"],
        "max_error_mm": _number(raw_m["max_error_mm"], "max_error_mm"),
        "incumbent_runtime_ms": _number(raw_m["incumbent_runtime_ms"], "incumbent_runtime_ms", positive=True),
        "candidate_runtime_ms": _number(raw_m["candidate_runtime_ms"], "candidate_runtime_ms", positive=True),
        "incumbent_memory_mib": _number(raw_m["incumbent_memory_mib"], "incumbent_memory_mib", positive=True),
        "candidate_memory_mib": _number(raw_m["candidate_memory_mib"], "candidate_memory_mib", positive=True),
        "feature_parity_pct": _number(raw_m["feature_parity_pct"], "feature_parity_pct", maximum=100.0),
        "regression_count": _whole(raw_m["regression_count"], "regression_count"),
        "repeat_count": _whole(raw_m["repeat_count"], "repeat_count"),
    }

    raw_p = payload["policy"]
    require(isinstance(raw_p, dict) and set(raw_p) == POLICY_KEYS, "policy must include all 8 vet.QUESTIONS keys.")
    policy = {}
    for key in sorted(POLICY_KEYS):
        val = raw_p[key]
        require(val is None or type(val) is bool, f"policy.{key} must be true, false or null.")
        policy[key] = val

    return {
        "slot": slot, "incumbent_id": incumbent_id, "candidate_name": candidate_name,
        "candidate_version": candidate_version, "candidate_license": candidate_license,
        "source_url": source_url, "tested_on": tested_on, "evidence_kind": evidence_kind,
        "evidence_sha256": evidence_sha256, "metrics": metrics, "policy": policy, "notes": notes,
        "adoption_mode": adoption_mode,
    }


def _evaluate(data: dict, decision: dict | None = None) -> dict:
    adoption_mode = data.get("adoption_mode", "drop_in")
    is_adapter = adoption_mode == "adapter"
    m, p = data["metrics"], data["policy"]
    tested = date.fromisoformat(data["tested_on"])
    expires = tested + timedelta(days=vet.REVIEW_DAYS)
    is_expired = (date.today() - tested).days >= vet.REVIEW_DAYS
    rt_inc, rt_cand = m["incumbent_runtime_ms"], m["candidate_runtime_ms"]
    mem_inc, mem_cand = m["incumbent_memory_mib"], m["candidate_memory_mib"]
    runtime_change_pct = round((rt_cand - rt_inc) / rt_inc * 100.0, 2)
    speedup_x = round(rt_inc / rt_cand, 4)
    memory_change_pct = round((mem_cand - mem_inc) / mem_inc * 100.0, 2)
    mem_delta_mib = round(mem_cand - mem_inc, 2)
    parity_pct = round(m["feature_parity_pct"], 2)
    parity_floor = ADAPTER_PARITY_FLOOR if is_adapter else 90.0
    superior_parity = ADAPTER_SUPERIOR_PARITY if is_adapter else 95.0

    reasons: list[str] = []
    failed_policy = [k for k, v in p.items() if v is False]
    null_policy = [k for k, v in p.items() if v is None]
    blocked = (not m["tolerance_pass"]) or m["regression_count"] > 0 or parity_pct < parity_floor or bool(failed_policy)
    pending = m["repeat_count"] < 2 or bool(null_policy)
    if is_expired:
        reasons.append(f"Trial is >= {vet.REVIEW_DAYS} days old (expired {expires.isoformat()}).")
    if not m["tolerance_pass"]:
        reasons.append("Tolerance check failed.")
    if m["regression_count"] > 0:
        reasons.append(f"{m['regression_count']} regression(s) reported.")
    if parity_pct < parity_floor:
        if is_adapter:
            reasons.append(f"Core capability parity {parity_pct}% is below the {int(parity_floor)}% adapter floor.")
        else:
            reasons.append(f"Feature parity {parity_pct}% is below the 90% floor.")
    if failed_policy:
        reasons.append("Policy check failed: " + ", ".join(failed_policy) + ".")
    if m["repeat_count"] < 2:
        reasons.append(f"Need at least 2 repeated trials (recorded {m['repeat_count']}).")
    if null_policy:
        reasons.append("Policy review pending: " + ", ".join(null_policy) + ".")

    mem_ok = memory_change_pct <= 10.0 or (
        is_adapter and speedup_x >= 2.0 and mem_delta_mib <= ADAPTER_MEMORY_DELTA_ALLOWANCE_MIB
    )
    material_gain = (
        parity_pct >= superior_parity
        and (runtime_change_pct <= -15.0 or memory_change_pct <= -15.0)
        and runtime_change_pct <= 10.0
        and mem_ok
    )
    if is_expired:
        gate_status = "expired"
    elif blocked:
        gate_status = "blocked"
    elif pending:
        gate_status = "pending"
    elif material_gain:
        gate_status = "superior_candidate"
        reasons.append("Passes all checks with material runtime or memory improvement.")
    else:
        gate_status = "comparable"
        reasons.append("Passes all checks with comparable performance to incumbent.")

    skill_reviewed = bool(decision["skill_reviewed"]) if decision else False
    parity_label = (
        f"Core capability parity >= {int(parity_floor)}% (adapter mode)"
        if is_adapter
        else "Feature parity >= 90%"
    )
    checklist = [
        {"id": "tolerance", "label": "Tolerance check passed", "done": m["tolerance_pass"], "required": True},
        {"id": "regressions", "label": "Zero regressions", "done": m["regression_count"] == 0, "required": True},
        {"id": "parity", "label": parity_label, "done": parity_pct >= parity_floor, "required": True},
        {"id": "repeats", "label": "At least 2 repeated trials", "done": m["repeat_count"] >= 2, "required": True},
        {"id": "policy", "label": "All 8 vet policy checks passed", "done": not failed_policy and not null_policy, "required": True},
        {"id": "freshness", "label": f"Tested within {vet.REVIEW_DAYS} days", "done": not is_expired, "required": True},
    ]
    if is_adapter:
        checklist.append(
            {"id": "adapter_handoff", "label": "Neutral exchange adapter & AI skill handoff reviewed", "done": skill_reviewed, "required": True}
        )
    checklist.append(
        {"id": "skill_review", "label": "Companion skill reviewed for adoption", "done": skill_reviewed, "required": True}
    )
    return {
        **data,
        "adoption_mode": adoption_mode,
        "gate_status": gate_status,
        "status": decision["decision"] if decision else gate_status,
        "expires_on": expires.isoformat(),
        "comparison": {
            "runtime_change_pct": runtime_change_pct,
            "speedup_x": speedup_x,
            "memory_change_pct": memory_change_pct,
            "memory_delta_mib": mem_delta_mib,
            "parity_pct": parity_pct,
        },
        "checklist": checklist,
        "reasons": reasons,
        "suggested_skill_id": _suggested_skill(data["candidate_name"], data["slot"]),
        "incumbent_skills": list(METADATA[data["incumbent_id"]]["skills"]),
        "decision_rationale": decision["rationale"] if decision else "",
        "skill_reviewed": skill_reviewed,
        "decided_at": decision["decided_at"] if decision else None,
    }


def _replay(con: sqlite3.Connection) -> tuple[list[dict], dict[str, dict], int, str]:
    rows = con.execute("SELECT seq, payload, prev_digest, digest FROM journal ORDER BY seq").fetchall()
    expected_prev, order, raw_records, decisions = GENESIS, [], {}, {}
    for idx, row in enumerate(rows, start=1):
        seq, payload_str, prev_digest, digest = row[0], row[1], row[2], row[3]
        require(seq == idx, "Journal sequence gap detected.")
        require(prev_digest == expected_prev, "Journal hash chain mismatch.")
        require(digest == _sha256_text(f"{prev_digest}\n{payload_str}"), "Journal record digest mismatch.")
        event = _decode(payload_str)
        require(isinstance(event, dict), "Corrupted journal event.")
        kind, rid = event.get("kind"), event.get("id")
        if kind == "record":
            require(isinstance(rid, str) and rid not in raw_records, "Duplicate record id.")
            raw_records[rid] = {"id": rid, "digest": digest, "recorded_at": event["time"], "data": _validate_record_data(event["data"])}
            order.append(rid)
        elif kind == "decide":
            require(isinstance(rid, str) and rid in raw_records, "Decision references unknown record.")
            dec_val = event.get("decision")
            require(isinstance(dec_val, str) and dec_val in DECISIONS, "Corrupted decision value.")
            rat_val = _text(event.get("rationale"), "rationale", 1000).strip()
            require(bool(rat_val), "Corrupted decision rationale.")
            sr_val = event.get("skill_reviewed")
            require(type(sr_val) is bool, "Corrupted skill_reviewed flag.")
            t_val = event.get("time")
            require(isinstance(t_val, str) and bool(t_val.strip()), "Corrupted decision timestamp.")
            decisions[rid] = {"decision": dec_val, "rationale": rat_val, "skill_reviewed": sr_val, "decided_at": t_val}
        else:
            raise ValueError("Unknown journal event kind.")
        expected_prev = digest
    records = [
        {"id": rid, "digest": raw_records[rid]["digest"], "recorded_at": raw_records[rid]["recorded_at"], **_evaluate(raw_records[rid]["data"], decisions.get(rid))}
        for rid in order
    ]
    return records, {r["id"]: r for r in records}, len(rows), expected_prev


def _append(db: Path, build_event) -> dict:
    db.parent.mkdir(parents=True, exist_ok=True)
    try:
        with localdb.connect(db, TABLES, SCHEMA_VERSION, write=True) as con:
            _, by_id, _, prev_digest = _replay(con)
            event = build_event(by_id)
            payload_str = _canonical(event)
            digest = _sha256_text(f"{prev_digest}\n{payload_str}")
            con.execute(
                "INSERT INTO journal(payload, prev_digest, digest) VALUES (?, ?, ?)",
                (payload_str, prev_digest, digest),
            )
            _, updated, _, _ = _replay(con)
            return updated[event["id"]]
    except sqlite3.Error as exc:
        raise ValueError("Stack benchmark ledger integrity check failed.") from exc


def list_records(home: Path, slot: str | None = None) -> list[dict]:
    if slot is not None:
        require(isinstance(slot, str) and slot in SLOT_IDS, "Select a valid stack slot.")
    try:
        with localdb.connect(_db_path(home), TABLES, SCHEMA_VERSION, write=False) as con:
            if con is None:
                return []
            records, _, _, _ = _replay(con)
    except sqlite3.Error as exc:
        raise ValueError("Stack benchmark ledger integrity check failed.") from exc
    return [r for r in records if r["slot"] == slot] if slot is not None else records


def verify(home: Path) -> dict:
    try:
        with localdb.connect(_db_path(home), TABLES, SCHEMA_VERSION, write=False) as con:
            if con is None:
                return {"ok": True, "checked": 0, "issues": []}
            if [r[0] for r in con.execute("PRAGMA integrity_check").fetchall()] != ["ok"]:
                return {"ok": False, "checked": 0, "issues": ["SQLite integrity check failed for stack benchmark ledger."]}
            _, _, count, _ = _replay(con)
            return {"ok": True, "checked": count, "issues": []}
    except (sqlite3.Error, ValueError, OSError, UnicodeDecodeError, KeyError) as exc:
        msg = str(exc) if isinstance(exc, ValueError) else "Stack benchmark ledger is corrupted or unreadable."
        return {"ok": False, "checked": 0, "issues": [msg]}


def _parse_target(expected) -> float | None:
    if not isinstance(expected, bool) and isinstance(expected, (int, float)):
        val = float(expected)
        return val if math.isfinite(val) else None
    if isinstance(expected, str):
        head = expected.split("±", 1)[0].strip()
        if re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", head):
            val = float(head)
            return val if math.isfinite(val) else None
    return None


def from_vet(
    data: dict,
    *,
    slot: str,
    incumbent_id: str,
    incumbent_runtime_ms: float,
    candidate_runtime_ms: float,
    incumbent_memory_mib: float,
    candidate_memory_mib: float,
    feature_parity_pct: float | None = None,
    notes: str = "",
    adoption_mode: str = "drop_in",
) -> dict:
    """Adapt a cad vet check decision.json dict into a validated stack record payload."""
    require(isinstance(data, dict), "Expected a vet decision JSON object.")
    candidate = data.get("candidate")
    require(isinstance(candidate, dict), "Vet decision missing candidate object.")
    for key in ("name", "version", "license", "source", "issued", "review", "artifact_sha256", "track"):
        require(key in candidate, f"Vet candidate missing required field: {key}.")
    require(isinstance(candidate["review"], dict), "Vet candidate review must be an object.")
    require(
        isinstance(candidate["artifact_sha256"], str)
        and bool(re.fullmatch(r"[0-9a-f]{64}", candidate["artifact_sha256"])),
        "Vet candidate artifact_sha256 must be a 64-character lowercase hex SHA-256.",
    )
    require(
        isinstance(candidate["track"], str) and candidate["track"] in vet.TRACKS,
        "Vet candidate track is unsupported.",
    )
    blocked = data.get("blocked")
    pending = data.get("pending")
    require(isinstance(blocked, list) and isinstance(pending, list), "Vet decision requires blocked and pending lists.")
    trials = data.get("trials")
    require(isinstance(trials, list) and len(trials) > 0, "Vet decision requires a non-empty trials list.")

    max_error_mm = 0.0
    regressed = 0
    failed_checks = 0
    passed_checks = 0
    total_checks = 0
    for trial in trials:
        require(isinstance(trial, dict), "Each vet trial must be an object.")
        changes = trial.get("changes")
        if isinstance(changes, dict):
            for val in changes.values():
                if isinstance(val, dict) and val.get("regressed"):
                    regressed += 1
        checks = trial.get("checks")
        if isinstance(checks, list) and checks:
            trial_failed = 0
            for row in checks:
                require(isinstance(row, dict), "Each vet check row must be an object.")
                total_checks += 1
                if row.get("passed") is True:
                    passed_checks += 1
                else:
                    trial_failed += 1
                field = row.get("field")
                if isinstance(field, str) and field.endswith("_mm"):
                    obs = row.get("observed")
                    target = _parse_target(row.get("expected"))
                    if (
                        target is not None
                        and not isinstance(obs, bool)
                        and isinstance(obs, (int, float))
                        and math.isfinite(obs)
                    ):
                        max_error_mm = max(max_error_mm, abs(float(obs) - target))
            failed_checks += trial_failed
        elif trial.get("ok") is not True:
            failed_checks += 1

    max_error_mm = round(max_error_mm, 8)
    tolerance_pass = all(t.get("ok") is True for t in trials) and failed_checks == 0
    regression_count = regressed + failed_checks
    if feature_parity_pct is None:
        parity = (
            round(passed_checks / total_checks * 100.0, 2)
            if total_checks > 0
            else (100.0 if tolerance_pass else 0.0)
        )
    else:
        parity = feature_parity_pct

    summary_note = notes if notes else (
        f"Imported from vet {candidate['track']} decision "
        f"({len(trials)} trial(s), blocked={len(blocked)}, pending={len(pending)})."
    )
    payload = {
        "slot": slot,
        "incumbent_id": incumbent_id,
        "candidate_name": candidate["name"],
        "candidate_version": candidate["version"],
        "candidate_license": candidate["license"],
        "source_url": candidate["source"],
        "tested_on": candidate["issued"],
        "evidence_kind": "vet_decision",
        "evidence_sha256": _sha256_text(_canonical(data)),
        "notes": summary_note,
        "adoption_mode": adoption_mode,
        "metrics": {
            "tolerance_pass": tolerance_pass,
            "max_error_mm": max_error_mm,
            "incumbent_runtime_ms": incumbent_runtime_ms,
            "candidate_runtime_ms": candidate_runtime_ms,
            "incumbent_memory_mib": incumbent_memory_mib,
            "candidate_memory_mib": candidate_memory_mib,
            "feature_parity_pct": parity,
            "regression_count": regression_count,
            "repeat_count": len(trials),
        },
        "policy": dict(candidate["review"]),
    }
    return _validate_record_data(payload)


def from_lab(
    data: dict,
    *,
    slot: str = "renderer",
    incumbent_id: str = "blender",
    feature_parity_pct: float | None = None,
    notes: str = "",
    adoption_mode: str = "drop_in",
) -> dict:
    """Adapt a cad lab score.assess() report dict into a validated stack record payload."""
    require(isinstance(data, dict), "Expected a lab report JSON object.")
    candidate = data.get("candidate")
    require(isinstance(candidate, dict), "Lab report missing candidate object.")
    for key in ("name", "version", "license", "source", "issued", "review"):
        require(key in candidate, f"Lab candidate missing required field: {key}.")
    require(isinstance(candidate["review"], dict), "Lab candidate review must be an object.")

    summary = data.get("summary")
    require(isinstance(summary, dict), "Lab report missing summary object.")
    rt_key = "iteration" if isinstance(summary.get("iteration"), dict) else "preview"
    rt_metric = summary.get(rt_key)
    rss_metric = summary.get("rss_mib")
    require(
        isinstance(rt_metric, dict) and isinstance(rss_metric, dict),
        "Lab summary requires iteration or preview and rss_mib metrics.",
    )
    require(
        "blender" in rt_metric and "blender" in rss_metric,
        "Lab summary missing blender baseline metrics.",
    )
    cand_keys = [k for k in rt_metric if k not in ("blender", "paired_change_pct")]
    require(len(cand_keys) == 1, "Lab summary must contain exactly one candidate engine key.")
    cand_key = cand_keys[0]
    require(cand_key in rss_metric, f"Lab summary rss_mib missing candidate key: {cand_key}.")

    requested_pairs = data.get("requested_pairs")
    passed_pairs = data.get("passed_pairs")
    require(
        type(requested_pairs) is int and requested_pairs >= 0,
        "Lab report requested_pairs must be a non-negative integer.",
    )
    require(
        type(passed_pairs) is int and 0 <= passed_pairs <= requested_pairs,
        "Lab report passed_pairs out of range.",
    )
    pairs = data.get("pairs")
    require(isinstance(pairs, list), "Lab report pairs must be a list.")
    require("manifest_sha256" in data, "Lab report missing manifest_sha256.")

    max_error_mm = 0.0
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        for arm_val in pair.values():
            if not isinstance(arm_val, dict):
                continue
            geom = arm_val.get("geometry")
            if not isinstance(geom, dict):
                continue
            err = geom.get("max_error_mm")
            if not isinstance(err, bool) and isinstance(err, (int, float)) and math.isfinite(err) and err >= 0.0:
                max_error_mm = max(max_error_mm, float(err))
    max_error_mm = round(max_error_mm, 8)

    tolerance_pass = bool(requested_pairs > 0 and passed_pairs == requested_pairs and not data.get("blocked"))
    regression_count = max(0, requested_pairs - passed_pairs)
    parity = (
        feature_parity_pct
        if feature_parity_pct is not None
        else (round(passed_pairs / requested_pairs * 100.0, 2) if requested_pairs > 0 else 0.0)
    )
    summary_note = notes if notes else (
        f"Imported from lab campaign ({cand_key} vs blender, "
        f"{passed_pairs}/{requested_pairs} pairs passed, metric={rt_key})."
    )
    payload = {
        "slot": slot,
        "incumbent_id": incumbent_id,
        "candidate_name": candidate["name"],
        "candidate_version": candidate["version"],
        "candidate_license": candidate["license"],
        "source_url": candidate["source"],
        "tested_on": candidate["issued"],
        "evidence_kind": "lab_campaign",
        "evidence_sha256": data["manifest_sha256"],
        "notes": summary_note,
        "adoption_mode": adoption_mode,
        "metrics": {
            "tolerance_pass": tolerance_pass,
            "max_error_mm": max_error_mm,
            "incumbent_runtime_ms": rt_metric["blender"],
            "candidate_runtime_ms": rt_metric[cand_key],
            "incumbent_memory_mib": rss_metric["blender"],
            "candidate_memory_mib": rss_metric[cand_key],
            "feature_parity_pct": parity,
            "regression_count": regression_count,
            "repeat_count": requested_pairs,
        },
        "policy": dict(candidate["review"]),
    }
    return _validate_record_data(payload)


def record_candidate(home: Path, payload: dict) -> dict:
    data = _validate_record_data(payload)
    now = datetime.now(UTC).isoformat()

    def build(by_id):
        seed = _sha256_text(_canonical({"seq": len(by_id) + 1, "time": now, "data": data}))
        return {"kind": "record", "id": f"sb-{seed[:12]}", "time": now, "data": data}

    return _append(_db_path(home), build)


def decide_candidate(home: Path, payload: dict) -> dict:
    require(isinstance(payload, dict), "Expected a JSON object.")
    extra = set(payload) - DECIDE_ALLOWED
    require(not extra, f"Unexpected field(s): {', '.join(sorted(extra))}.")
    rid = _text(payload.get("id"), "id", 80)
    decision = payload.get("decision")
    require(isinstance(decision, str) and decision in DECISIONS, "decision must be adopted or rejected.")
    rationale = _text(payload.get("rationale"), "rationale", 1000).strip()
    require(bool(rationale), "rationale is required.")
    skill_reviewed = payload.get("skill_reviewed")
    require(type(skill_reviewed) is bool, "skill_reviewed must be boolean.")
    now = datetime.now(UTC).isoformat()

    def build(by_id):
        require(rid in by_id, "Unknown benchmark record id.")
        current = by_id[rid]
        require(current["status"] not in DECISIONS, f"Candidate already finalized as {current['status']}.")
        if decision == "adopted":
            require(
                current["status"] in ("superior_candidate", "comparable"),
                f"Cannot adopt candidate with status {current['status']}.",
            )
            require(skill_reviewed, "skill_reviewed must be true before adopting.")
        return {"kind": "decide", "id": rid, "decision": decision, "rationale": rationale, "skill_reviewed": skill_reviewed, "time": now}

    return _append(_db_path(home), build)


def compare_slot(home: Path, slot: str) -> dict:
    require(isinstance(slot, str) and slot in SLOT_IDS, "Select a valid stack slot.")
    inv = inventory()
    incumbents = [c for c in inv["components"] if c["slot"] == slot]
    candidates = list_records(home, slot=slot)
    return {
        "slot": slot,
        "slot_info": next(s for s in inv["slots"] if s["id"] == slot),
        "incumbents": incumbents,
        "candidates": candidates,
        "summary": {
            "incumbent_count": len(incumbents),
            "candidate_count": len(candidates),
            "superior_count": sum(1 for r in candidates if r["status"] == "superior_candidate"),
            "adopted_count": sum(1 for r in candidates if r["status"] == "adopted"),
        },
    }


def overview(home: Path) -> dict:
    from . import adapters, rollout

    inv = inventory()
    ver = verify(home)
    records = list_records(home) if ver["ok"] else []
    counts: dict[str, int] = {}
    for rec in records:
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
    installed = sum(1 for c in inv["components"] if c["installed"])
    return {
        **inv,
        "records": records,
        "rollouts": rollout.status_all(home, slot_defaults=adapters.SLOT_INCUMBENTS),
        "adapters": adapters.list_adapters(),
        "summary": {
            "total_components": len(inv["components"]),
            "installed_components": installed,
            "missing_components": len(inv["components"]) - installed,
            "total_records": len(records),
            "status_counts": counts,
            "integrity_ok": ver["ok"],
            "integrity_issues": ver["issues"],
        },
    }


_UNSET = object()


def _rollout_status(home: Path, slot: object = _UNSET, *, probe: bool = False) -> dict:
    from . import adapters, rollout

    if slot is not _UNSET:
        require(
            isinstance(slot, str) and slot in adapters.SLOT_INCUMBENTS,
            "Select a valid rollout slot.",
        )
        incumbent_id = adapters.SLOT_INCUMBENTS[slot]
        return {
            "rollouts": {slot: rollout.get_slot(home, slot, incumbent_id)},
            "adapters": adapters.list_adapters(slot, probe=probe),
        }
    return {
        "rollouts": rollout.status_all(home, slot_defaults=adapters.SLOT_INCUMBENTS),
        "adapters": adapters.list_adapters(probe=probe),
    }


def _rollout_set(
    home: Path,
    *,
    slot: object,
    backend_id: object,
    stage: object,
    rationale: object = "",
    force: object = False,
) -> dict:
    from . import adapters, rollout

    require(
        isinstance(slot, str) and slot in adapters.SLOT_INCUMBENTS,
        "Select a valid rollout slot.",
    )
    require(isinstance(backend_id, str), "backend_id must be a string.")
    adapters.get_adapter(slot, backend_id)
    return rollout.set_stage(
        home,
        slot=slot,
        incumbent_id=adapters.SLOT_INCUMBENTS[slot],
        backend_id=backend_id,
        stage=stage,
        rationale=rationale,
        force=force,
    )


def _rollout_rollback(
    home: Path,
    *,
    slot: object,
    rationale: object = "Rolled back to incumbent",
) -> dict:
    from . import adapters, rollout

    require(
        isinstance(slot, str) and slot in adapters.SLOT_INCUMBENTS,
        "Select a valid rollout slot.",
    )
    return rollout.rollback(
        home,
        slot=slot,
        incumbent_id=adapters.SLOT_INCUMBENTS[slot],
        rationale=rationale,
    )


def _rollout_prove(home: Path, slot: str, backend_id: str) -> dict:
    import time
    from tempfile import TemporaryDirectory

    from . import adapters, rollout
    from .adapters.solidcraft import sanitize_error
    from .parts import catalog, design

    require(
        isinstance(slot, str) and slot in adapters.SLOT_INCUMBENTS,
        "Select a valid rollout slot.",
    )
    require(isinstance(backend_id, str), "backend_id must be a string.")
    candidate = adapters.get_adapter(slot, backend_id)
    require(candidate["role"] == "candidate", "A proof requires a candidate backend.")
    require(
        slot in ("brep_kernel", "mesh_compiler"),
        f"Synthetic parity proofs are not supported for slot '{slot}'.",
    )
    incumbent_id = adapters.SLOT_INCUMBENTS[slot]
    current = rollout.get_slot(home, slot, incumbent_id)
    proof_stage = current["stage"] if current["stage"] != "incumbent" else "shadow"

    def _clean_err(text: str) -> str:
        cleaned = sanitize_error(text)
        return "".join(ch for ch in cleaned if ch.isprintable()).strip()[:400]

    if slot == "mesh_compiler":
        proof = adapters.prove_mesh_compiler(backend_id)
        err = _clean_err(str(proof.get("error", "")))
        passed = bool(proof.get("passed"))
        max_bbox_delta_mm = proof.get("max_bbox_delta_mm")
        volume_delta_pct = proof.get("volume_delta_pct")
        inc_ms = proof.get("incumbent_ms")
        cand_ms = proof.get("candidate_ms")
        case_name = str(proof.get("case_name") or "synthetic_plate_m4")
        updated = rollout.record_proof(
            home,
            slot=slot,
            incumbent_id=incumbent_id,
            backend_id=backend_id,
            stage=proof_stage,
            passed=passed,
            fallback_used=False,
            max_bbox_delta_mm=max_bbox_delta_mm,
            volume_delta_pct=volume_delta_pct,
            incumbent_ms=inc_ms,
            candidate_ms=cand_ms,
            case_name=case_name,
            error=err,
        )
        return {
            "slot": slot,
            "incumbent_id": incumbent_id,
            "backend_id": backend_id,
            "case_name": case_name,
            "incumbent_ms": inc_ms,
            "candidate_ms": cand_ms,
            "passed": passed,
            "max_bbox_delta_mm": max_bbox_delta_mm,
            "volume_delta_pct": volume_delta_pct,
            "comparison_basis": proof.get("comparison_basis"),
            "error": err,
            "rollout": updated,
        }

    case_name = "synthetic_plate_m4"

    printer = catalog.profile(catalog.DEFAULT_PROFILE)
    hw = catalog.lookup("M4")
    plate_data = {
        "name": case_name,
        "kind": "part",
        "units": "mm",
        "part": "plate",
        "hardware": hw.id,
        "fit": "normal",
        "bore_tolerance_mm": 0.1,
        "dimensions": design.defaults(hw)["plate"],
    }
    nominal = design.layout(plate_data, printer)
    printed = nominal.printable(printer)

    def _ms(start: float, res: object) -> float:
        if isinstance(res, dict):
            val = res.get("elapsed_ms")
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0:
                return round(float(val), 3)
        return round(max(0.0, (time.perf_counter() - start) * 1000.0), 3)

    with TemporaryDirectory() as tmp:
        inc_dir = Path(tmp) / "incumbent"
        cand_dir = Path(tmp) / "candidate"
        inc_dir.mkdir()
        cand_dir.mkdir()

        i0 = time.perf_counter()
        inc_res = adapters.export_part_with_adapter(incumbent_id, inc_dir, nominal, printed)
        inc_ms = _ms(i0, inc_res)

        cand_ms: float | None = None
        try:
            c0 = time.perf_counter()
            cand_res = adapters.export_part_with_adapter(backend_id, cand_dir, nominal, printed)
            cand_ms = _ms(c0, cand_res)
            cmp_res = adapters.compare_part_outputs(inc_dir, cand_dir, nominal, printed)
            passed = bool(cmp_res.get("passed"))
            max_bbox_delta_mm = cmp_res.get("max_bbox_delta_mm")
            volume_delta_pct = cmp_res.get("volume_delta_pct")
            err = _clean_err(str(cmp_res.get("error", "")))
            comparison = {
                **cmp_res,
                "error": err,
            }
        except Exception as exc:
            passed = False
            max_bbox_delta_mm = None
            volume_delta_pct = None
            err = _clean_err(str(exc)) or exc.__class__.__name__
            comparison = {
                "passed": False,
                "max_bbox_delta_mm": None,
                "volume_delta_pct": None,
                "error": err,
            }

    updated = rollout.record_proof(
        home,
        slot=slot,
        incumbent_id=incumbent_id,
        backend_id=backend_id,
        stage=proof_stage,
        passed=passed,
        fallback_used=False,
        max_bbox_delta_mm=max_bbox_delta_mm,
        volume_delta_pct=volume_delta_pct,
        incumbent_ms=inc_ms,
        candidate_ms=cand_ms,
        case_name=case_name,
        error=err,
    )
    return {
        "slot": slot,
        "incumbent_id": incumbent_id,
        "backend_id": backend_id,
        "case_name": case_name,
        "incumbent_ms": inc_ms,
        "candidate_ms": cand_ms,
        "passed": passed,
        "max_bbox_delta_mm": max_bbox_delta_mm,
        "volume_delta_pct": volume_delta_pct,
        "comparison_basis": "incumbent_vs_candidate",
        "error": err,
        "comparison": comparison,
        "rollout": updated,
    }


def dispatch(home: Path, q: dict, *, demo: bool = False) -> dict:
    _ = demo
    action = q.get("action")
    if action == "overview":
        require(q.keys() == {"op", "action"}, "overview accepts no extra options.")
        return overview(home)
    if action == "record":
        return record_candidate(home, q)
    if action == "list":
        require(q.keys() <= {"op", "action", "slot"}, "Unexpected list options.")
        return {"records": list_records(home, q.get("slot"))}
    if action == "compare":
        require(q.keys() == {"op", "action", "slot"}, "Supply a slot to compare.")
        return compare_slot(home, q["slot"])
    if action == "verify":
        require(q.keys() == {"op", "action"}, "verify accepts no extra options.")
        return verify(home)
    if action == "decide":
        return decide_candidate(home, q)
    if action == "rollout_status":
        require(
            q.keys() == {"op", "action"} or q.keys() == {"op", "action", "slot"},
            "Unexpected rollout_status options.",
        )
        return _rollout_status(home, q["slot"] if "slot" in q else _UNSET)
    if action == "rollout_prove":
        # The Studio can only request the same fixed local fixture and
        # registered engines as the CLI. No scripts, paths or stage changes.
        require(
            q.keys() == {"op", "action", "slot", "backend_id"},
            "Select a slot and candidate for the synthetic proof.",
        )
        return _rollout_prove(home, q["slot"], q["backend_id"])
    if action == "rollout_set":
        require(
            q.keys() <= {"op", "action", "slot", "backend_id", "stage", "rationale", "force"},
            "Unexpected rollout_set options.",
        )
        return _rollout_set(
            home,
            slot=q.get("slot"),
            backend_id=q.get("backend_id"),
            stage=q.get("stage"),
            rationale=q.get("rationale", ""),
            force=q.get("force", False),
        )
    if action == "rollout_rollback":
        require(
            q.keys() <= {"op", "action", "slot", "rationale"},
            "Unexpected rollout_rollback options.",
        )
        rationale = q["rationale"] if "rationale" in q else "Rolled back to incumbent"
        return _rollout_rollback(home, slot=q.get("slot"), rationale=rationale)
    raise ValueError("Choose a valid stack-benchmarks action.")


def register(sub) -> None:
    p = sub.add_parser("stack", help="inspect stack inventory and candidate benchmarks")
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("inventory", help="show installed stack components").add_argument("--json", action="store_true")
    rec = actions.add_parser("record", help="record a candidate benchmark from JSON")
    rec.add_argument("file", help="path to JSON payload")
    mode = rec.add_mutually_exclusive_group()
    mode.add_argument("--from-vet", action="store_true", help="import a cad vet check decision.json report")
    mode.add_argument("--from-lab", action="store_true", help="import a cad lab score.assess() decision.json report")
    rec.add_argument("--slot", choices=sorted(SLOT_IDS), help="target stack slot (required for --from-vet)")
    rec.add_argument("--incumbent", help="incumbent component id (required for --from-vet)")
    rec.add_argument("--incumbent-ms", type=float, help="incumbent runtime in milliseconds (required for --from-vet)")
    rec.add_argument("--candidate-ms", type=float, help="candidate runtime in milliseconds (required for --from-vet)")
    rec.add_argument("--incumbent-mib", type=float, help="incumbent peak memory in MiB (required for --from-vet)")
    rec.add_argument("--candidate-mib", type=float, help="candidate peak memory in MiB (required for --from-vet)")
    rec.add_argument("--parity", type=float, help="optional feature parity percentage override")
    rec.add_argument("--notes", help="optional notes override")
    rec.add_argument("--mode", choices=ADOPTION_MODES, help="adoption gate mode (drop_in or adapter)")
    rec.add_argument("--json", action="store_true")
    lst = actions.add_parser("list", help="list recorded candidate benchmarks")
    lst.add_argument("--slot", choices=sorted(SLOT_IDS))
    lst.add_argument("--json", action="store_true")
    cmp_p = actions.add_parser("compare", help="compare incumbent vs candidates in a slot")
    cmp_p.add_argument("slot", choices=sorted(SLOT_IDS))
    cmp_p.add_argument("--json", action="store_true")
    actions.add_parser("verify", help="verify ledger integrity hash chain").add_argument("--json", action="store_true")
    dec = actions.add_parser("decide", help="record an adopt or reject decision")
    dec.add_argument("id")
    dec.add_argument("--decision", required=True, choices=DECISIONS)
    dec.add_argument("--rationale", required=True)
    dec.add_argument("--skill-reviewed", action="store_true")
    dec.add_argument("--json", action="store_true")
    ro = actions.add_parser("rollout", help="inspect and control staged dual-engine rollouts")
    ro_actions = ro.add_subparsers(dest="rollout_action", required=True)
    ro_status = ro_actions.add_parser("status", help="show rollout state and registered adapters")
    ro_status.add_argument("--slot", help="filter to a single rollout slot")
    ro_status.add_argument(
        "--probe",
        action="store_true",
        help="check candidate CLI versions and verify OpenSCAD inside WSL when needed",
    )
    ro_status.add_argument("--json", action="store_true")
    ro_set = ro_actions.add_parser("set", help="set rollout stage for a slot")
    ro_set.add_argument("slot", help="rollout slot id")
    ro_set.add_argument("--backend", required=True, help="registered adapter backend id")
    ro_set.add_argument("--stage", required=True, choices=("incumbent", "shadow", "canary", "promoted"))
    ro_set.add_argument("--rationale", default="", help="reason for this stage transition")
    ro_set.add_argument("--force", action="store_true", help="bypass proof count guardrails")
    ro_set.add_argument("--json", action="store_true")
    ro_rb = ro_actions.add_parser("rollback", help="roll a slot back to its incumbent")
    ro_rb.add_argument("slot", help="rollout slot id")
    ro_rb.add_argument("--rationale", default="Rolled back to incumbent", help="reason for rollback")
    ro_rb.add_argument("--json", action="store_true")
    ro_prove = ro_actions.add_parser("prove", help="run a disposable synthetic parity proof")
    ro_prove.add_argument("slot", help="rollout slot id")
    ro_prove.add_argument("--backend", required=True, help="registered adapter backend id")
    ro_prove.add_argument("--json", action="store_true")


def run(args) -> int:
    home = core.data_root()
    if args.action == "inventory":
        out = overview(home)
    elif args.action == "record":
        path = regular(Path(args.file))
        if args.from_vet:
            required_flags = (
                ("--slot", args.slot),
                ("--incumbent", args.incumbent),
                ("--incumbent-ms", args.incumbent_ms),
                ("--candidate-ms", args.candidate_ms),
                ("--incumbent-mib", args.incumbent_mib),
                ("--candidate-mib", args.candidate_mib),
            )
            missing = [flag for flag, val in required_flags if val is None]
            require(not missing, f"Missing required flag(s) for --from-vet: {', '.join(missing)}.")
            require(path.stat().st_size <= MAX_REPORT_BYTES, "Report JSON file exceeds 1 MiB.")
            raw_data = _decode(path.read_bytes())
            require(isinstance(raw_data, dict), "Expected a JSON object.")
            payload = from_vet(
                raw_data,
                slot=args.slot,
                incumbent_id=args.incumbent,
                incumbent_runtime_ms=args.incumbent_ms,
                candidate_runtime_ms=args.candidate_ms,
                incumbent_memory_mib=args.incumbent_mib,
                candidate_memory_mib=args.candidate_mib,
                feature_parity_pct=args.parity,
                notes=args.notes or "",
                adoption_mode=args.mode or "drop_in",
            )
        elif args.from_lab:
            lab_disallowed = [
                flag for flag, val in (
                    ("--incumbent-ms", args.incumbent_ms),
                    ("--candidate-ms", args.candidate_ms),
                    ("--incumbent-mib", args.incumbent_mib),
                    ("--candidate-mib", args.candidate_mib),
                )
                if val is not None
            ]
            require(not lab_disallowed, f"Unexpected flag(s) for --from-lab: {', '.join(lab_disallowed)}.")
            require(path.stat().st_size <= MAX_REPORT_BYTES, "Report JSON file exceeds 1 MiB.")
            raw_data = _decode(path.read_bytes())
            require(isinstance(raw_data, dict), "Expected a JSON object.")
            payload = from_lab(
                raw_data,
                slot=args.slot or "renderer",
                incumbent_id=args.incumbent or "blender",
                feature_parity_pct=args.parity,
                notes=args.notes or "",
                adoption_mode=args.mode or "drop_in",
            )
        else:
            direct_disallowed = [
                flag for flag, val in (
                    ("--slot", args.slot),
                    ("--incumbent", args.incumbent),
                    ("--incumbent-ms", args.incumbent_ms),
                    ("--candidate-ms", args.candidate_ms),
                    ("--incumbent-mib", args.incumbent_mib),
                    ("--candidate-mib", args.candidate_mib),
                    ("--parity", args.parity),
                    ("--notes", args.notes),
                )
                if val is not None
            ]
            require(
                not direct_disallowed,
                f"Flag(s) require --from-vet or --from-lab: {', '.join(direct_disallowed)}.",
            )
            require(path.stat().st_size <= MAX_JSON_BYTES, "Benchmark JSON file exceeds 64 KiB.")
            payload = _decode(path.read_bytes())
            require(isinstance(payload, dict), "Expected a JSON object.")
            if args.mode is not None:
                payload = {**payload, "adoption_mode": args.mode}
        out = record_candidate(home, payload)
    elif args.action == "list":
        out = {"records": list_records(home, args.slot)}
    elif args.action == "compare":
        out = compare_slot(home, args.slot)
    elif args.action == "verify":
        out = verify(home)
    elif args.action == "decide":
        out = decide_candidate(
            home,
            {"id": args.id, "decision": args.decision, "rationale": args.rationale, "skill_reviewed": bool(args.skill_reviewed)},
        )
    elif args.action == "rollout":
        if args.rollout_action == "status":
            out = _rollout_status(
                home,
                args.slot if args.slot is not None else _UNSET,
                probe=bool(getattr(args, "probe", False)),
            )
        elif args.rollout_action == "set":
            out = _rollout_set(
                home,
                slot=args.slot,
                backend_id=args.backend,
                stage=args.stage,
                rationale=args.rationale,
                force=bool(args.force),
            )
        elif args.rollout_action == "rollback":
            out = _rollout_rollback(home, slot=args.slot, rationale=args.rationale)
        elif args.rollout_action == "prove":
            out = _rollout_prove(home, args.slot, args.backend)
            print(json.dumps(out, indent=2, allow_nan=False))
            return 0 if out["passed"] else 1
        else:
            raise ValueError("Unknown stack rollout action.")
    else:
        raise ValueError("Unknown stack action.")
    print(json.dumps(out, indent=2, allow_nan=False))
    return 0
