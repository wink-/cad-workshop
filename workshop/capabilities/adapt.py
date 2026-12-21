"""Fast, passive capability adapter that maps station reality to workshop modes."""

import re
import sqlite3

WORKFLOW_ORDER = (
    "core_cad",
    "assembly",
    "bim_architecture",
    "simulation",
    "rendering",
    "manufacturing",
    "enclosure_editing",
    "electronics",
    "ai_agent",
)

_STORE_STATES = frozenset({"current", "missing", "stale", "unavailable"})
_PATH_PATTERN = re.compile(
    r"(?:"
    r"[A-Za-z]:[\\/][^\s,;\"')\]}>]*"
    r"|\\\\[^\s,;\"')\]}>]+"
    r"|~[\\/][^\s,;\"')\]}>]*"
    r"|(?<![\w./-])/(?:home|Users|workspace|private|tmp|var|opt|usr|etc|root|mnt|media|Volumes)/[^\s,;\"')\]}>]*"
    r"|(?<![\w./-])/(?:[\w.-]+/){2,}[\w.-]*"
    r")",
    re.IGNORECASE,
)
_SECRET_PATTERN = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE"
    + r" KEY-----"
    + r"|\b(?:gh[pousr]_|github_pat_|sk-proj-|sk-ant-|sk-or-|sk-svcacct-)[\w-]{8,}"
    + r"|\bAIza[0-9A-Za-z_-]{16,}"
    + r"|\bAKIA[A-Z0-9]{16}\b"
)
_EMAIL_PATTERN = re.compile(
    r"\b[a-z0-9.+_%-]+@[a-z0-9.-]+\.[a-z]{2,}\b", re.IGNORECASE
)


def _sanitize_text(value):
    if not isinstance(value, str):
        return ""
    text = re.sub(r"[\r\n\t]+", " ", value).strip()
    if not text:
        return ""
    text = _SECRET_PATTERN.sub("[redacted]", text)
    text = _EMAIL_PATTERN.sub("[redacted]", text)
    text = _PATH_PATTERN.sub("[local-path]", text)
    return re.sub(r" {2,}", " ", text).strip()


def _positive_int(value):
    return value if type(value) is int and value > 0 else None


def _nonneg_int(value):
    return value if type(value) is int and value >= 0 else None


def _collect_snapshot():
    from . import _snapshot

    try:
        snap = _snapshot()
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, sqlite3.Error):
        return (
            {},
            {"store": "unavailable", "reference": False, "runtime": False},
            ["Station inventory could not be read cleanly."],
        )
    if not isinstance(snap, dict):
        return (
            {},
            {"store": "unavailable", "reference": False, "runtime": False},
            ["Station inventory returned an unexpected shape."],
        )
    facts = snap.get("inventory") if isinstance(snap.get("inventory"), dict) else {}
    caps = (
        snap.get("capabilities")
        if isinstance(snap.get("capabilities"), dict)
        else {}
    )
    raw_limits = (
        (snap.get("limitations") or {}).get("items")
        if isinstance(snap.get("limitations"), dict)
        else []
    )
    limits = raw_limits if isinstance(raw_limits, list) else []
    return facts, caps, limits


def _collect_resources(facts):
    from .. import resources

    try:
        live = resources.sample(facts)
    except (OSError, ValueError, RuntimeError, TypeError):
        return {}
    return live if isinstance(live, dict) else {}


def _collect_scad():
    from ..app import scad_runtime

    try:
        info = scad_runtime.status()
    except (OSError, ValueError, RuntimeError, TypeError):
        return {"ready": False, "detail": "Isolated OpenSCAD unavailable."}
    if not isinstance(info, dict):
        return {"ready": False, "detail": "Isolated OpenSCAD unavailable."}
    return {
        "ready": bool(info.get("ready")),
        "detail": _sanitize_text(info.get("detail") or ""),
    }


def _vault_name():
    from ..intelligence import vault

    try:
        return _sanitize_text(vault.name()) or "System credential store"
    except (OSError, ValueError, RuntimeError, TypeError):
        return "System credential store"


def _collect_ai_keys(*, demo=False):
    store_name = _vault_name()
    if demo:
        return {
            "store_name": store_name,
            "store_available": False,
            "saved_providers": [],
        }
    from ..intelligence import keys, vault

    try:
        listing = keys.manage("list")
    except (vault.Unavailable, OSError, ValueError, RuntimeError, TypeError):
        return {
            "store_name": store_name,
            "store_available": False,
            "saved_providers": [],
        }
    if not isinstance(listing, dict):
        return {
            "store_name": store_name,
            "store_available": False,
            "saved_providers": [],
        }
    reported_store = _sanitize_text(listing.get("store") or "") or store_name
    providers = []
    for entry in listing.get("providers") or ():
        if not isinstance(entry, dict) or not entry.get("saved"):
            continue
        provider = entry.get("provider")
        if isinstance(provider, str) and re.fullmatch(r"[a-z0-9_-]{1,32}", provider):
            providers.append(provider)
    return {
        "store_name": reported_store,
        "store_available": True,
        "saved_providers": providers,
    }


def _summary_text(station_info):
    os_name = station_info["os"]
    os_label = "macOS" if os_name == "Darwin" else os_name
    platform_parts = [part for part in (os_label, station_info["arch"]) if part]
    parts = [" ".join(platform_parts) if platform_parts else "Unknown station"]
    cores = station_info["cpu_cores"]
    logical = station_info["logical_cores"]
    if cores is not None:
        parts.append(f"{cores} core" + ("" if cores == 1 else "s"))
    elif logical is not None:
        parts.append(f"{logical} logical core" + ("" if logical == 1 else "s"))
    ram_mib = station_info["ram_total_mib"]
    if ram_mib is not None:
        parts.append(f"{ram_mib / 1024:.1f} GiB RAM")
    if station_info["reference_ok"] and station_info["runtime_ok"]:
        parts.append("Core CAD ready")
    else:
        parts.append("Core CAD check needed")
    return " · ".join(parts)


def profile(*, demo=False):
    """Collect passive station capabilities and adapt all workshop workflows."""
    from .. import freecad
    from . import station

    facts, caps, raw_limits = _collect_snapshot()
    live = _collect_resources(facts)
    scad_info = _collect_scad()
    key_info = _collect_ai_keys(demo=bool(demo))

    cpu = facts.get("cpu") if isinstance(facts.get("cpu"), dict) else {}
    os_name = _sanitize_text(facts.get("os") or "") or None
    arch = _sanitize_text(facts.get("architecture") or "") or None
    cpu_cores = _positive_int(cpu.get("physical_cores"))
    logical_cores = _positive_int(cpu.get("logical_cores"))
    ram_total_mib = _positive_int(facts.get("ram_total_mib"))
    if ram_total_mib is None:
        ram_total_mib = _positive_int(live.get("ram_total_mib"))
    ram_available_mib = _nonneg_int(live.get("ram_available_mib"))

    gpus = []
    for card in facts.get("gpus") or ():
        if not isinstance(card, dict):
            continue
        model = _sanitize_text(card.get("model") or "")
        if not model:
            continue
        gpus.append({"model": model, "vram_mib": _positive_int(card.get("vram_mib"))})

    raw_store = caps.get("store")
    store_state = raw_store if raw_store in _STORE_STATES else "missing"
    reference_ok = caps.get("reference") is True
    runtime_ok = caps.get("runtime") is True

    station_info = {
        "os": os_name,
        "arch": arch,
        "cpu_cores": cpu_cores,
        "logical_cores": logical_cores,
        "ram_total_mib": ram_total_mib,
        "ram_available_mib": ram_available_mib,
        "gpus": gpus,
        "store_state": store_state,
        "reference_ok": reference_ok,
        "runtime_ok": runtime_ok,
    }

    software = (
        facts.get("software") if isinstance(facts.get("software"), dict) else {}
    )

    def tool_entry(name):
        entry = software.get(name)
        return entry if isinstance(entry, dict) else {}

    def installed(name):
        return bool(tool_entry(name).get("installed"))

    fc = tool_entry("freecad")
    fc_installed = bool(fc.get("installed"))
    fc_version = station.version(fc.get("version"))
    freecad_pin_ok = fc_installed and (
        fc.get("matches_pin") is True or freecad.accepts(fc_version)
    )

    blender_installed = installed("blender")
    prusaslicer_installed = installed("prusaslicer")
    librecad_installed = installed("librecad")
    codex_installed = installed("codex")
    ollama_installed = installed("ollama")
    git_installed = installed("git")

    local_models = (
        facts.get("local_models")
        if isinstance(facts.get("local_models"), dict)
        else {}
    )
    manifests = _nonneg_int(local_models.get("manifests")) or 0
    largest_weights_mib = _positive_int(local_models.get("largest_weights_mib"))

    ai_info = {
        "demo": bool(demo),
        "store_name": key_info["store_name"],
        "store_available": key_info["store_available"],
        "saved_providers": list(key_info["saved_providers"]),
        "ollama_installed": ollama_installed,
        "ollama_models": manifests,
        "codex_installed": codex_installed,
    }

    workflows = []

    # 1. core_cad
    core_ready = reference_ok and runtime_ok
    if core_ready:
        core_summary = (
            "Verified locked Python environment and CAD reference round trip across "
            "STEP, STL, 3MF, DXF, IFC, PDF, and SVG."
        )
    elif store_state == "unavailable":
        core_summary = (
            "Local capability store is unreadable; preserve it and verify the environment."
        )
    elif store_state in ("missing", "stale"):
        core_summary = (
            "Station check is missing or stale; run doctor to verify the Python runtime and CAD reference."
        )
    else:
        core_summary = (
            "Python runtime or CAD reference round trip is unverified; run doctor to inspect."
        )
    workflows.append(
        {
            "id": "core_cad",
            "title": "Core CAD",
            "status": "ready" if core_ready else "check",
            "mode": "Built-in Python CAD",
            "summary": core_summary,
            "command": "./cad doctor",
            "optional_install": None,
        }
    )

    # Native assemblies have independent discovery and never change the part engine.
    from ..adapters.solidcraft import find_assembly_cli

    detected = find_assembly_cli() is not None
    workflows.append(
        {
            "id": "assembly",
            "title": "Assemblies",
            "status": "check" if detected else "adapted",
            "mode": "SolidCraft CLI detected" if detected else "Component layouts",
            "summary": (
                "Test native joints and motion with the lever and stop example. Part builds use the separate B-Rep engine."
                if detected else
                "Use build123d for component layouts. Native motion studies require the optional SolidCraft CLI."
            ),
            "command": "./cad example assembly" if detected else "./cad components",
            "optional_install": None,
        }
    )

    # 2. bim_architecture
    if freecad_pin_ok:
        bim_summary = (
            f"FreeCAD {fc_version or freecad.FREECAD_VERSION} NativeIFC verified alongside "
            "core DXF, PDF, STEP, and IFC4 exports."
        )
        if librecad_installed:
            bim_summary += " LibreCAD also detected for 2D DXF inspection."
        workflows.append(
            {
                "id": "bim_architecture",
                "title": "BIM & Architecture",
                "status": "ready",
                "mode": "Core + FreeCAD 26.3 NativeIFC",
                "summary": bim_summary,
                "command": "./cad bim-check",
                "optional_install": None,
            }
        )
    else:
        if fc_installed and fc_version:
            bim_summary = (
                f"Core 2D/3D DXF, PDF, and IFC4 outputs work offline; found FreeCAD {fc_version} "
                f"instead of pinned {freecad.FREECAD_VERSION}."
            )
            bim_command = "./cad doctor --profile bim --refresh-machine"
        elif fc_installed:
            bim_summary = (
                "Core 2D/3D DXF, PDF, and IFC4 outputs work offline; FreeCAD detected "
                f"but its {freecad.FREECAD_VERSION} pin is unverified."
            )
            bim_command = "./cad doctor --profile bim --refresh-machine"
        else:
            bim_summary = (
                "Core 2D/3D DXF, PDF, and IFC4 outputs work offline without FreeCAD desktop."
            )
            bim_command = "./cad example architecture"
        if librecad_installed:
            bim_summary += " LibreCAD detected for 2D DXF inspection."
        workflows.append(
            {
                "id": "bim_architecture",
                "title": "BIM & Architecture",
                "status": "adapted",
                "mode": "Core DXF / PDF / IFC4",
                "summary": bim_summary,
                "command": bim_command,
                "optional_install": "./cad apps bim --install",
            }
        )

    # 3. simulation
    tested_studies = [
        _sanitize_text(s)
        for s in (caps.get("tested_studies") or ())
        if isinstance(s, str) and _sanitize_text(s)
    ]
    native_studies = [s for s in tested_studies if s.endswith("/native")]
    ccx_ok = installed("ccx")
    gmsh_ok = installed("gmsh")
    bim_tools_ok = freecad_pin_ok or (ccx_ok and gmsh_ok)
    extra_solvers = [
        name
        for name in ("elmer", "energyplus", "pychrono_python", "icoFoam")
        if installed(name)
    ]
    sim_ready = bool(tested_studies) or bim_tools_ok or bool(extra_solvers)
    if sim_ready:
        sim_mode = (
            "Core + native simulation solvers"
            if (native_studies or bim_tools_ok or extra_solvers)
            else "Core analytical screening (verified)"
        )
        details = []
        if tested_studies:
            details.append(f"{len(tested_studies)} verified study example(s)")
        if bim_tools_ok:
            details.append("FreeCAD 26.3 FEM tools available")
        if extra_solvers:
            details.append("solvers: " + ", ".join(extra_solvers))
        workflows.append(
            {
                "id": "simulation",
                "title": "Simulation",
                "status": "ready",
                "mode": sim_mode,
                "summary": "Simulation ready ("
                + "; ".join(details)
                + "). Digital studies require engineering review.",
                "command": "./cad example simulation",
                "optional_install": None if bim_tools_ok else "./cad apps bim --install",
            }
        )
    else:
        workflows.append(
            {
                "id": "simulation",
                "title": "Simulation",
                "status": "adapted",
                "mode": "Core analytical screening",
                "summary": "Core analytical screening studies (including 3D solid_thermal and circuit MNA) run offline without external FEM, CFD, or SPICE solvers.",
                "command": "./cad example simulation",
                "optional_install": "./cad apps bim --install",
            }
        )

    # 4. rendering
    probe_current = caps["current"] if "current" in caps else True
    verified_cycles = [
        _sanitize_text(b)
        for b in (caps.get("verified") or ())
        if isinstance(b, str) and _sanitize_text(b)
    ]
    vulkan_verified = bool(caps.get("vulkan_verified"))
    render_failures = [
        _sanitize_text(b)
        for b in (caps.get("render_failures") or ())
        if isinstance(b, str) and _sanitize_text(b)
    ]
    if blender_installed and probe_current and (verified_cycles or vulkan_verified):
        selected = (
            _sanitize_text(caps.get("selected"))
            if isinstance(caps.get("selected"), str)
            else ""
        )
        pref_mode = caps.get("mode") if isinstance(caps.get("mode"), str) else "CPU"
        if verified_cycles:
            active_backend = (
                "CPU"
                if pref_mode == "CPU"
                else (selected or verified_cycles[0])
            )
            render_mode = (
                f"Stock Blender Cycles ({active_backend}) + EEVEE Vulkan"
                if vulkan_verified
                else f"Stock Blender Cycles ({active_backend})"
            )
        else:
            render_mode = "Stock Blender EEVEE Vulkan preview"
        summary_parts = []
        if verified_cycles:
            summary_parts.append("Verified Cycles: " + ", ".join(verified_cycles))
        if vulkan_verified:
            summary_parts.append("EEVEE Vulkan preview verified")
        if render_failures:
            summary_parts.append(
                "Recheck failed backend(s): " + ", ".join(render_failures)
            )
        workflows.append(
            {
                "id": "rendering",
                "title": "Rendering",
                "status": "ready",
                "mode": render_mode,
                "summary": ". ".join(summary_parts) + ".",
                "command": (
                    "./cad hardware-probe --save"
                    if render_failures
                    else "./cad hardware-info"
                ),
                "optional_install": None,
            }
        )
    elif blender_installed:
        render_summary = (
            "Blender detected, but the last saved hardware probe did not finish."
            if caps.get("probe_incomplete")
            else "Blender detected without a current verified Cycles or EEVEE Vulkan probe for this station."
        )
        workflows.append(
            {
                "id": "rendering",
                "title": "Rendering",
                "status": "check",
                "mode": "Built-in Three.js Studio render (Blender unverified)",
                "summary": render_summary,
                "command": "./cad hardware-probe --save",
                "optional_install": None,
            }
        )
    else:
        workflows.append(
            {
                "id": "rendering",
                "title": "Rendering",
                "status": "ready",
                "mode": "Built-in Three.js Studio render & WebGL preview",
                "summary": "Built-in offline Three.js PBR Studio render (1920×1080 PNG, motion WebM) and WebGL technical preview work without Blender; optional Blender Cycles plugin remains available for path-traced hero renders.",
                "command": "./cad app",
                "optional_install": "./cad apps render --install",
            }
        )

    # 5. manufacturing
    if prusaslicer_installed:
        workflows.append(
            {
                "id": "manufacturing",
                "title": "Manufacturing",
                "status": "ready",
                "mode": "Verified STEP / 3MF / DXF / ZIP + PrusaSlicer",
                "summary": "Verified STEP, 3MF, DXF, and manufacturing packages plus PrusaSlicer detected; verify machine, material, and allowances manually.",
                "command": "./cad print-profiles",
                "optional_install": None,
            }
        )
    else:
        workflows.append(
            {
                "id": "manufacturing",
                "title": "Manufacturing",
                "status": "adapted",
                "mode": "Verified STEP / 3MF / DXF / ZIP packages",
                "summary": "Offline STEP, 3MF, DXF, and manufacturing ZIP packages work without PrusaSlicer; slice on a printer station.",
                "command": "./cad example manufacturing",
                "optional_install": "./cad apps print --install",
            }
        )

    # 6. enclosure_editing
    if scad_info["ready"]:
        workflows.append(
            {
                "id": "enclosure_editing",
                "title": "Enclosure Editing",
                "status": "ready",
                "mode": "Isolated OpenSCAD 2021.01 compiler",
                "summary": scad_info["detail"]
                or "Isolated OpenSCAD compiler ready for prepared parametric enclosure edits.",
                "command": "./cad app",
                "optional_install": None,
            }
        )
    else:
        workflows.append(
            {
                "id": "enclosure_editing",
                "title": "Enclosure Editing",
                "status": "adapted",
                "mode": "Mesh inspection & STL assemblies",
                "summary": "Mesh inspection, STL assembly checks, and built-in parametric enclosures work without the isolated OpenSCAD runtime.",
                "command": "./cad app",
                "optional_install": None,
            }
        )

    # 7. electronics
    kicad_installed = installed("kicad")
    ngspice_installed = installed("ngspice")
    if kicad_installed and ngspice_installed:
        workflows.append(
            {
                "id": "electronics",
                "title": "Electronics & PCB",
                "status": "ready",
                "mode": "Core + KiCad CLI & ngspice",
                "summary": (
                    "KiCad CLI and ngspice detected alongside core .kicad_pcb parsing, "
                    "enclosure generation, IPC-2221 trace sizing, and MNA circuit simulation."
                ),
                "command": "./cad example electronics",
                "optional_install": None,
            }
        )
    else:
        elec_summary = (
            "KiCad CLI detected (missing ngspice) — offline .kicad_pcb parsing, IPC-2221 sizing, and MNA screening still run offline."
            if kicad_installed
            else (
                "ngspice detected (missing KiCad CLI) — offline .kicad_pcb parsing, IPC-2221 sizing, and MNA screening still run offline."
                if ngspice_installed
                else "Offline .kicad_pcb parser, custom enclosures, IPC-2221 trace sizing, and MNA circuit screening work without desktop tools."
            )
        )
        workflows.append(
            {
                "id": "electronics",
                "title": "Electronics & PCB",
                "status": "adapted",
                "mode": "Core KiCad PCB, IPC-2221 & MNA circuit",
                "summary": elec_summary,
                "command": "./cad example electronics",
                "optional_install": "./cad apps electronics --install",
            }
        )

    # 8. ai_agent
    saved_providers = ai_info["saved_providers"]
    ollama_ready = ollama_installed and manifests > 0
    ai_ready = bool(saved_providers) or ollama_ready

    vram_values = [g["vram_mib"] for g in gpus if g["vram_mib"] is not None]
    max_vram_mib = max(vram_values, default=None)
    if max_vram_mib is not None:
        if max_vram_mib >= 8192:
            hw_advice = f"GPU has {max_vram_mib} MiB VRAM for local Ollama models."
        elif max_vram_mib >= 4096:
            hw_advice = f"GPU has {max_vram_mib} MiB VRAM, suited to compact local models; larger weights spill to RAM."
        else:
            hw_advice = f"GPU VRAM ({max_vram_mib} MiB) is tight; prefer compact local models or CPU RAM."
        if largest_weights_mib is not None and largest_weights_mib > max_vram_mib:
            hw_advice += f" Largest local manifest ({largest_weights_mib} MiB) exceeds VRAM and will spill to RAM."
    elif gpus:
        if os_name == "Darwin" and ram_total_mib is not None:
            hw_advice = f"Unified memory station ({ram_total_mib / 1024:.1f} GiB RAM); keep local models within memory headroom."
        else:
            hw_advice = "GPU VRAM is unreported; size local models conservatively for CPU/RAM."
    else:
        hw_advice = "CPU-only station (no discrete GPU); prefer compact local models if RAM allows, saved API keys, or Offline commands."

    mode_parts = []
    if saved_providers:
        mode_parts.append("Saved API keys")
    if ollama_ready:
        mode_parts.append("Local Ollama")
    mode_parts.append("Offline commands")

    ai_summary_bits = []
    if demo:
        ai_summary_bits.append("Demo session skips saved API keys.")
    elif saved_providers:
        ai_summary_bits.append("Saved API keys: " + ", ".join(saved_providers) + ".")
    elif not ai_info["store_available"]:
        ai_summary_bits.append(
            f"{ai_info['store_name']} is unavailable for cloud API keys."
        )
    else:
        ai_summary_bits.append("No cloud API keys saved.")

    if ollama_installed:
        manifest_note = f"{manifests} local manifest" + ("" if manifests == 1 else "s")
        if largest_weights_mib is not None:
            manifest_note += f", largest {largest_weights_mib} MiB"
        ai_summary_bits.append(f"Ollama detected ({manifest_note}).")
    else:
        ai_summary_bits.append("Ollama not detected.")

    ai_summary_bits.append(hw_advice)
    if codex_installed:
        ai_summary_bits.append("Codex CLI detected.")
    ai_summary_bits.append("Offline commands are always ready.")

    workflows.append(
        {
            "id": "ai_agent",
            "title": "AI Agent",
            "status": "ready" if ai_ready else "adapted",
            "mode": " + ".join(mode_parts),
            "summary": " ".join(ai_summary_bits),
            "command": (
                "./cad app --demo"
                if demo
                else ("./cad app" if ai_ready else "./cad ai keys list")
            ),
            "optional_install": None,
        }
    )

    limits = []
    seen_limits = set()

    def add_limit(text):
        cleaned = _sanitize_text(text)
        if cleaned and cleaned not in seen_limits:
            seen_limits.add(cleaned)
            limits.append(cleaned)

    for item in raw_limits:
        if isinstance(item, str):
            add_limit(item)
    if not freecad_pin_ok:
        add_limit(
            f"FreeCAD {freecad.FREECAD_VERSION} pin not active; NativeIFC handoff disabled while core DXF/PDF/IFC4 runs offline."
        )
    if not scad_info["ready"]:
        add_limit(
            "Isolated OpenSCAD runtime unavailable; enclosure editing runs in mesh inspection and STL assembly mode."
        )
    if demo:
        add_limit("Demo mode skips the local credential store and personal projects.")
    elif not ai_info["store_available"]:
        add_limit(
            f"{ai_info['store_name']} is unavailable; cloud API keys cannot be read."
        )
    if not git_installed:
        add_limit("Git was not detected on PATH.")

    return {
        "station": station_info,
        "summary_text": _summary_text(station_info),
        "workflows": workflows,
        "ai": ai_info,
        "limits": limits,
    }


def format_status(data, workspace_info, project_count, skill_count):
    """Format a clean, scannable CLI summary for `./cad status`."""
    payload = data if isinstance(data, dict) else {}
    station_info = (
        payload.get("station") if isinstance(payload.get("station"), dict) else {}
    )
    ai_info = payload.get("ai") if isinstance(payload.get("ai"), dict) else {}
    workflows = (
        payload.get("workflows") if isinstance(payload.get("workflows"), list) else []
    )
    limits = payload.get("limits") if isinstance(payload.get("limits"), list) else []

    summary_text = (
        _sanitize_text(payload.get("summary_text") or "")
        or "Station summary unavailable"
    )
    ws_mode = "unknown"
    if isinstance(workspace_info, dict):
        ws_mode = _sanitize_text(workspace_info.get("mode") or "") or "local"
    elif isinstance(workspace_info, str) and workspace_info.strip():
        ws_mode = _sanitize_text(workspace_info)
    projects_n = (
        project_count if type(project_count) is int and project_count >= 0 else 0
    )
    skills_n = skill_count if type(skill_count) is int and skill_count >= 0 else 0

    gpus = station_info.get("gpus") if isinstance(station_info.get("gpus"), list) else []
    gpu_labels = []
    for gpu in gpus:
        if not isinstance(gpu, dict):
            continue
        model = _sanitize_text(gpu.get("model") or "")
        if not model:
            continue
        vram = _positive_int(gpu.get("vram_mib"))
        gpu_labels.append(f"{model} ({vram} MiB VRAM)" if vram else model)
    gpu_text = ", ".join(gpu_labels) if gpu_labels else "None detected (CPU-only)"

    ram_total = _positive_int(station_info.get("ram_total_mib"))
    ram_avail = _nonneg_int(station_info.get("ram_available_mib"))
    if ram_avail is not None and ram_total is not None:
        ram_text = (
            f"{ram_avail / 1024:.1f} GiB free / {ram_total / 1024:.1f} GiB total"
        )
    elif ram_total is not None:
        ram_text = f"{ram_total / 1024:.1f} GiB total"
    else:
        ram_text = "Unknown"

    store_state = _sanitize_text(station_info.get("store_state") or "missing")
    ref_flag = "ok" if station_info.get("reference_ok") else "unverified"
    rt_flag = "ok" if station_info.get("runtime_ok") else "unverified"

    lines = [
        "CAD Workshop Status",
        f"  Station   : {summary_text}",
        f"  Workspace : {ws_mode} · {projects_n} project"
        + ("" if projects_n == 1 else "s")
        + f" · {skills_n} skill"
        + ("" if skills_n == 1 else "s"),
        f"  Memory    : {ram_text}",
        f"  Graphics  : {gpu_text}",
        f"  Checks    : store={store_state}, reference={ref_flag}, runtime={rt_flag}",
        "",
        "Workflows:",
    ]

    badges = {
        "ready": "READY",
        "adapted": "ADAPTED",
        "optional": "OPTIONAL",
        "check": "CHECK",
    }
    for wf in workflows:
        if not isinstance(wf, dict):
            continue
        status = badges.get(
            wf.get("status"), str(wf.get("status") or "CHECK").upper()
        )
        title = _sanitize_text(wf.get("title") or wf.get("id") or "Workflow")
        mode = _sanitize_text(wf.get("mode") or "")
        summary = _sanitize_text(wf.get("summary") or "")
        command = _sanitize_text(wf.get("command") or "")
        install = _sanitize_text(wf.get("optional_install") or "")
        header = f"  [{status:<8}] {title}" + (f" — {mode}" if mode else "")
        lines.append(header)
        if summary:
            lines.append(f"             {summary}")
        actions = []
        if command:
            actions.append(f"Run: {command}")
        if install:
            actions.append(f"Install: {install}")
        if actions:
            lines.append("             " + " | ".join(actions))

    lines.extend(["", "AI & Credentials:"])
    store_name = _sanitize_text(ai_info.get("store_name") or "System credential store")
    saved = [
        _sanitize_text(p)
        for p in (ai_info.get("saved_providers") or ())
        if isinstance(p, str) and _sanitize_text(p)
    ]
    if ai_info.get("demo"):
        cred_line = "skipped in demo mode"
    elif ai_info.get("store_available"):
        cred_line = f"{store_name} (saved: {', '.join(saved) if saved else 'none'})"
    else:
        cred_line = f"{store_name} (unavailable)"
    ollama_n = _nonneg_int(ai_info.get("ollama_models")) or 0
    ollama_line = (
        f"detected ({ollama_n} local manifest" + ("" if ollama_n == 1 else "s") + ")"
        if ai_info.get("ollama_installed")
        else "not detected"
    )
    codex_line = "detected" if ai_info.get("codex_installed") else "not detected"
    lines.append(f"  Keys    : {cred_line}")
    lines.append(f"  Ollama  : {ollama_line}")
    lines.append(f"  Codex   : {codex_line}")
    lines.append("  Offline : always ready")

    if limits:
        lines.extend(["", "Limits:"])
        for item in limits:
            if isinstance(item, str) and item.strip():
                cleaned = _sanitize_text(item)
                if cleaned:
                    lines.append(f"  - {cleaned}")

    lines.extend(
        [
            "",
            "Next: ./cad start (web studio) · ./cad status --json (machine profile)",
        ]
    )
    return "\n".join(lines)
