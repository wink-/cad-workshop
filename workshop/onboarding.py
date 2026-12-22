"""Hardware- and goal-aware station onboarding planner and applier (`cad setup`)."""

from __future__ import annotations

import csv
import json
import os
import platform
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path
from contextlib import redirect_stdout
from dataclasses import dataclass
from typing import Callable

from . import apps, capabilities, core, freecad, machine, resources, workspace
from .capabilities.adapt import _sanitize_text

DEFAULT_BRANCH = "main"
DEFAULT_COUNTDOWN_SECONDS = 30

GOALS = (
    "parts",
    "wood",
    "print",
    "bim",
    "architecture",
    "simulation",
    "electronics",
    "draft",
    "all",
)

# Deliberately excludes `workstation` (Codex CLI) and `render` (Blender) from
# default auto-recommendations. Built-in offline Three.js Studio render covers
# previews, 1920×1080 stills, and motion WebM without desktop installs; explicit
# `--profile workstation` and `--profile render` still work.
RECOMMENDABLE_PROFILES = ("bim", "print", "draft", "electronics")


@dataclass(frozen=True)
class ProfileSpec:
    name: str
    title: str
    download_mib: int
    min_free_disk_mib: int
    needs_pkg_manager: bool
    needs_gui: bool
    goal_triggers: tuple[str, ...]
    post_checks: tuple[str, ...]


PROFILE_SPECS: dict[str, ProfileSpec] = {
    "bim": ProfileSpec(
        name="bim",
        title="FreeCAD 26.3 (BIM & Native FEA)",
        download_mib=450,
        min_free_disk_mib=4096,
        needs_pkg_manager=False,
        needs_gui=False,
        goal_triggers=("bim", "architecture", "simulation", "all"),
        post_checks=("./cad bim-check",),
    ),
    "render": ProfileSpec(
        name="render",
        title="Blender (Optional Path-Traced Cycles Plugin)",
        download_mib=400,
        min_free_disk_mib=6144,
        needs_pkg_manager=True,
        needs_gui=True,
        goal_triggers=(),
        post_checks=("./cad hardware-probe --save",),
    ),
    "print": ProfileSpec(
        name="print",
        title="PrusaSlicer (3D Printing)",
        download_mib=150,
        min_free_disk_mib=2048,
        needs_pkg_manager=True,
        needs_gui=True,
        goal_triggers=("print", "parts", "all"),
        post_checks=(),
    ),
    "draft": ProfileSpec(
        name="draft",
        title="LibreCAD (2D DXF Drafting)",
        download_mib=60,
        min_free_disk_mib=1024,
        needs_pkg_manager=True,
        needs_gui=True,
        goal_triggers=("draft", "all"),
        post_checks=(),
    ),
    "electronics": ProfileSpec(
        name="electronics",
        title="KiCad & ngspice (PCB & Circuit Cross-Checks)",
        download_mib=1400,
        min_free_disk_mib=6144,
        needs_pkg_manager=True,
        needs_gui=True,
        goal_triggers=("electronics", "all"),
        post_checks=(),
    ),
}


def _normalize_platform(system: str, machine_arch: str) -> str:
    arch = machine_arch.strip()
    low = arch.lower()
    if system == "Windows":
        if low in ("amd64", "x86_64"):
            norm_arch = "AMD64"
        elif low in ("arm64", "aarch64"):
            norm_arch = "ARM64"
        else:
            norm_arch = arch
    elif system == "Darwin":
        if low in ("arm64", "aarch64"):
            norm_arch = "arm64"
        elif low in ("x86_64", "amd64"):
            norm_arch = "x86_64"
        else:
            norm_arch = arch
    else:
        if low in ("x86_64", "amd64"):
            norm_arch = "x86_64"
        elif low in ("arm64", "aarch64"):
            norm_arch = "aarch64"
        else:
            norm_arch = arch
    return f"{system}-{norm_arch}"


def supported_platform(
    system: str | None = None,
    machine_arch: str | None = None,
) -> dict:
    """Check whether the host OS/architecture is in setup/uv.csv."""
    os_name = system if system is not None else platform.system()
    arch = machine_arch if machine_arch is not None else platform.machine()
    key = _normalize_platform(os_name, arch)
    with (apps.ROOT / "setup/uv.csv").open(encoding="utf8", newline="") as handle:
        supported = sorted({row["platform"] for row in csv.DictReader(handle) if row.get("platform")})
    return {
        "platform": key,
        "supported": key in supported,
        "supported_platforms": supported,
    }


def detect_package_managers(system: str | None = None) -> dict:
    """Detect available system package managers without running them."""
    os_name = system if system is not None else platform.system()
    has = {
        "winget": bool(shutil.which("winget")),
        "brew": bool(shutil.which("brew")),
        "apt_get": bool(shutil.which("apt-get")),
        "dnf": bool(shutil.which("dnf")),
        "pacman": bool(shutil.which("pacman")),
        "sudo": bool(shutil.which("sudo")),
        "npm": bool(shutil.which("npm")),
    }
    if os_name == "Windows":
        ready = has["winget"]
        primary = "winget" if ready else None
    elif os_name == "Darwin":
        ready = has["brew"]
        primary = "brew" if ready else None
    elif os_name == "Linux":
        if has["apt_get"] and has["sudo"]:
            primary = "apt-get"
        elif has["pacman"] and has["sudo"]:
            primary = "pacman"
        else:
            primary = None
        ready = primary is not None
    else:
        ready = False
        primary = None
    return {**has, "ready": ready, "primary": primary}


def is_headless(system: str | None = None, env: dict | None = None) -> bool:
    """Return True when running on Linux without DISPLAY or WAYLAND_DISPLAY."""
    os_name = system if system is not None else platform.system()
    if os_name != "Linux":
        return False
    environ = env if env is not None else os.environ
    display = str(environ.get("DISPLAY") or "").strip()
    wayland = str(environ.get("WAYLAND_DISPLAY") or "").strip()
    return not (display or wayland)


def agent_wiring(home=None) -> dict[str, bool]:
    """Best-effort boolean detection of cad-workshop plugin wiring per client.

    Reads only client config files and returns booleans; never reports paths
    or file contents.
    """
    base = Path.home() if home is None else Path(home)
    wiring: dict[str, bool] = {"antigravity": False, "claude_code": False, "codex": False}

    settings = _read_json_file(base / ".claude" / "settings.json")
    enabled = settings.get("enabledPlugins") if isinstance(settings, dict) else None
    wiring["claude_code"] = isinstance(enabled, dict) and any(
        str(key).split("@", 1)[0] == "cad-workshop" for key in enabled
    )

    codex_plugins = base / ".codex" / "plugins"
    if codex_plugins.is_dir():
        markers = [
            codex_plugins / "cad-workshop",
            *codex_plugins.glob("*/cad-workshop"),
            *codex_plugins.glob("*/*/cad-workshop"),
        ]
        wiring["codex"] = any(marker.exists() for marker in markers)

    agy_config = base / ".gemini" / "config"
    agy_manifest = _read_json_file(agy_config / "plugins.json")
    entries = agy_manifest.get("entries") if isinstance(agy_manifest, dict) else None
    if isinstance(entries, list):
        try:
            wiring["antigravity"] = "cad-workshop" in json.dumps(entries)
        except (TypeError, ValueError):
            wiring["antigravity"] = False
    if not wiring["antigravity"] and (agy_config / "plugins" / "cad-workshop").is_dir():
        wiring["antigravity"] = True
    return wiring


def _read_json_file(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def detect_agent_clients(system: str | None = None, wiring: dict | None = None) -> list[dict]:
    """Detect installed agent CLIs (booleans only, never paths) and plugin commands."""
    os_name = system if system is not None else platform.system()
    mcp_cmd = ".\\cad.cmd mcp --studio --config" if os_name == "Windows" else "./cad mcp --studio --config"
    connected = wiring if wiring is not None else agent_wiring()
    claude_cmd = (
        "claude plugin marketplace add https://github.com/wink-/cad-workshop.git "
        "&& claude plugin install cad-workshop@cad-workshop -y"
    )
    return [
        {
            "client": "antigravity",
            "detected": bool(shutil.which("agy")),
            "connected": bool(connected.get("antigravity")),
            "command": "register checkout in ~/.gemini/config/plugins.json (see docs/plugins.md)",
        },
        {
            "client": "claude_code",
            "detected": bool(shutil.which("claude")),
            "connected": bool(connected.get("claude_code")),
            "command": claude_cmd,
        },
        {
            "client": "codex",
            "detected": bool(shutil.which("codex")),
            "connected": bool(connected.get("codex")),
            "command": "codex plugin marketplace add .",
        },
        {
            "client": "mcp_studio",
            "detected": True,
            "connected": True,
            "command": mcp_cmd,
        },
    ]


def _preview_install_command(app_name: str, system: str, manager: str | None = None) -> str:
    if app_name == "freecad":
        try:
            asset = freecad.package(apps.APPS["freecad"]["packages"])
            return f"Install {asset[0]} (SHA-256 verified user-local archive)"
        except (OSError, ValueError, KeyError):
            return f"Install FreeCAD {freecad.FREECAD_VERSION} (SHA-256 verified user-local archive)"
    try:
        cmd = apps.command_for(apps.APPS[app_name], system, manager=manager)
    except (KeyError, ValueError):
        return f"Install {app_name}"
    sanitized_parts = []
    for part in cmd:
        if part.startswith("/") and ".local" in part:
            sanitized_parts.append("~/.local")
        else:
            sanitized_parts.append(_sanitize_text(part) or part)
    return subprocess.list2cmdline(sanitized_parts)


def _app_installed(app_name: str) -> bool:
    found = apps.locate(app_name)
    if not found:
        return False
    if app_name == "freecad":
        try:
            freecad.require(found)
        except ValueError:
            return False
    return True


def _sanitize_profile_entry(entry: dict) -> dict:
    return {
        "profile": entry["profile"],
        "title": _sanitize_text(entry["title"]),
        "status": entry["status"],
        "reason": _sanitize_text(entry["reason"]),
        "apps": list(entry["apps"]),
        "missing_apps": list(entry["missing_apps"]),
        "install_commands": [_sanitize_text(c) for c in entry["install_commands"]],
        "estimated_download_mib": entry["estimated_download_mib"],
        "post_checks": list(entry["post_checks"]),
    }


def _evaluate_profile(
    profile_name: str,
    *,
    goals: set[str],
    profiles_override: set[str] | None,
    system: str,
    arch: str,
    ram_total_mib: int | None,
    disk_free_mib: int | None,
    headless: bool,
    pkg_managers: dict,
    gpus: list[dict],
) -> dict:
    spec = PROFILE_SPECS.get(profile_name)
    profile_apps = list(apps.PROFILES[profile_name])
    title = spec.title if spec else f"{profile_name} ({', '.join(profile_apps)})"
    download_mib = spec.download_mib if spec else 0
    min_free_disk_mib = spec.min_free_disk_mib if spec else 1024
    needs_pkg_manager = spec.needs_pkg_manager if spec else True
    needs_gui = spec.needs_gui if spec else False
    goal_triggers = spec.goal_triggers if spec else ()
    post_checks = list(spec.post_checks) if spec else []

    missing_apps = [app for app in profile_apps if not _app_installed(app)]
    install_commands = [
        _preview_install_command(app, system, manager=pkg_managers.get("primary"))
        for app in missing_apps
    ]

    if not missing_apps:
        return _sanitize_profile_entry(
            {
                "profile": profile_name,
                "title": title,
                "status": "installed",
                "reason": "Already installed and detected.",
                "apps": profile_apps,
                "missing_apps": [],
                "install_commands": [],
                "estimated_download_mib": 0,
                "post_checks": post_checks,
            }
        )

    non_freecad_missing = [app for app in missing_apps if app != "freecad"]
    requires_pm = needs_pkg_manager and bool(non_freecad_missing)

    if disk_free_mib is not None and disk_free_mib < min_free_disk_mib:
        return _sanitize_profile_entry(
            {
                "profile": profile_name,
                "title": title,
                "status": "skip",
                "reason": (
                    f"Low free disk space ({disk_free_mib} MiB free; "
                    f"needs at least {min_free_disk_mib} MiB)."
                ),
                "apps": profile_apps,
                "missing_apps": missing_apps,
                "install_commands": install_commands,
                "estimated_download_mib": download_mib,
                "post_checks": post_checks,
            }
        )

    if needs_gui and headless:
        return _sanitize_profile_entry(
            {
                "profile": profile_name,
                "title": title,
                "status": "skip",
                "reason": "Headless environment detected; core CLI and WebGL preview work without desktop GUI apps.",
                "apps": profile_apps,
                "missing_apps": missing_apps,
                "install_commands": install_commands,
                "estimated_download_mib": download_mib,
                "post_checks": post_checks,
            }
        )

    if requires_pm and not pkg_managers["ready"]:
        return _sanitize_profile_entry(
            {
                "profile": profile_name,
                "title": title,
                "status": "skip",
                "reason": (
                    "Required system package manager is unavailable on this OS "
                    "(need winget on Windows, brew on macOS, or sudo + apt-get/pacman on Linux)."
                ),
                "apps": profile_apps,
                "missing_apps": missing_apps,
                "install_commands": install_commands,
                "estimated_download_mib": download_mib,
                "post_checks": post_checks,
            }
        )

    if profiles_override is not None:
        if profile_name in profiles_override:
            return _sanitize_profile_entry(
                {
                    "profile": profile_name,
                    "title": title,
                    "status": "recommended",
                    "reason": "Explicitly selected via --profile.",
                    "apps": profile_apps,
                    "missing_apps": missing_apps,
                    "install_commands": install_commands,
                    "estimated_download_mib": download_mib,
                    "post_checks": post_checks,
                }
            )
        return _sanitize_profile_entry(
            {
                "profile": profile_name,
                "title": title,
                "status": "optional",
                "reason": "Not requested in --profile selection.",
                "apps": profile_apps,
                "missing_apps": missing_apps,
                "install_commands": install_commands,
                "estimated_download_mib": download_mib,
                "post_checks": post_checks,
            }
        )

    matched_goals = sorted(goals.intersection(goal_triggers))
    if profile_name == "bim":
        if matched_goals:
            status = "recommended"
            reason = f"Requested by goal ({', '.join(matched_goals)}); checksum-verified user-local FreeCAD install."
        elif ram_total_mib is None or ram_total_mib >= 4096:
            status = "recommended"
            reason = "Checksum-verified user-local FreeCAD 26.3 for BIM round trips and native CalculiX FEA."
        else:
            status = "optional"
            reason = f"Modest RAM ({ram_total_mib} MiB); core DXF/PDF/IFC4 runs without FreeCAD."
    elif matched_goals:
        status = "recommended"
        reason = f"Requested by goal ({', '.join(matched_goals)})."
    else:
        status = "optional"
        reason = f"Not needed for core CAD; add --goal {goal_triggers[0]} if you use this workflow." if goal_triggers else "Optional desktop tool."

    return _sanitize_profile_entry(
        {
            "profile": profile_name,
            "title": title,
            "status": status,
            "reason": reason,
            "apps": profile_apps,
            "missing_apps": missing_apps,
            "install_commands": install_commands,
            "estimated_download_mib": download_mib,
            "post_checks": post_checks,
        }
    )


def build_plan(
    *,
    goals: tuple[str, ...] | list[str] = (),
    profiles_override: tuple[str, ...] | list[str] | None = None,
    system: str | None = None,
    machine_arch: str | None = None,
    env: dict | None = None,
) -> dict:
    """Build a passive, privacy-safe station onboarding recommendation plan."""
    os_name = system if system is not None else platform.system()
    arch_raw = machine_arch if machine_arch is not None else platform.machine()
    goal_list = list(dict.fromkeys(str(g).strip().lower() for g in goals if str(g).strip()))
    goal_set = set(goal_list)
    override_set = (
        set(str(p).strip() for p in profiles_override if str(p).strip())
        if profiles_override is not None
        else None
    )

    cap_profile = capabilities.adapt.profile()
    station = cap_profile.get("station") if isinstance(cap_profile.get("station"), dict) else {}
    live = resources.sample()
    ws_raw = workspace.show(core.ROOT)
    ws_mode = _sanitize_text(str(ws_raw.get("mode") or "local")) or "local"

    ram_total_mib = (
        station.get("ram_total_mib")
        if type(station.get("ram_total_mib")) is int
        else (live.get("ram_total_mib") if type(live.get("ram_total_mib")) is int else None)
    )
    disk_free_mib = live.get("disk_free_mib") if type(live.get("disk_free_mib")) is int else None
    gpus = station.get("gpus") if isinstance(station.get("gpus"), list) else []
    norm_arch = _sanitize_text(str(station.get("arch") or "")) or arch_raw.lower()
    headless = is_headless(os_name, env)
    plat = supported_platform(os_name, arch_raw)
    pkg_managers = detect_package_managers(os_name)
    agents = detect_agent_clients(os_name)

    ordered_profiles = list(RECOMMENDABLE_PROFILES)
    if override_set:
        for name in sorted(override_set):
            if name in apps.PROFILES and name not in ordered_profiles:
                ordered_profiles.append(name)

    profile_entries = [
        _evaluate_profile(
            name,
            goals=goal_set,
            profiles_override=override_set,
            system=os_name,
            arch=norm_arch,
            ram_total_mib=ram_total_mib,
            disk_free_mib=disk_free_mib,
            headless=headless,
            pkg_managers=pkg_managers,
            gpus=gpus,
        )
        for name in ordered_profiles
    ]

    recommended = [p["profile"] for p in profile_entries if p["status"] == "recommended"]
    post_checks: list[str] = []
    if recommended:
        prefix = ".\\cad.cmd" if os_name == "Windows" else "./cad"
        doctor_cmd = f"{prefix} doctor " + " ".join(f"--profile {p}" for p in recommended)
        post_checks.append(doctor_cmd)
    for entry in profile_entries:
        if entry["status"] in ("recommended", "installed"):
            for check in entry["post_checks"]:
                if check not in post_checks:
                    post_checks.append(check)
    if not post_checks:
        post_checks.append(".\\cad.cmd doctor" if os_name == "Windows" else "./cad doctor")

    apply_cmd = ".\\cad.cmd setup --apply" if os_name == "Windows" else "./cad setup --apply"
    if goal_list:
        apply_cmd += " " + " ".join(f"--goal {g}" for g in goal_list)
    if override_set:
        apply_cmd += " " + " ".join(f"--profile {p}" for p in sorted(override_set))

    sanitized_gpus = []
    for gpu in gpus:
        if not isinstance(gpu, dict):
            continue
        item = {"model": _sanitize_text(str(gpu.get("model") or ""))}
        if type(gpu.get("vram_mib")) is int and gpu["vram_mib"] > 0:
            item["vram_mib"] = gpu["vram_mib"]
        if item["model"]:
            sanitized_gpus.append(item)

    core_ready = bool(station.get("reference_ok") and station.get("runtime_ok"))
    return {
        "schema": 1,
        "branch": DEFAULT_BRANCH,
        "platform": plat,
        "station": {
            "os": _sanitize_text(os_name) or "Unknown",
            "arch": _sanitize_text(norm_arch) or "unknown",
            "cpu_cores": station.get("cpu_cores") if type(station.get("cpu_cores")) is int else None,
            "ram_total_mib": ram_total_mib,
            "disk_free_mib": disk_free_mib,
            "headless": headless,
            "gpus": sanitized_gpus,
            "core_ready": core_ready,
        },
        "package_managers": pkg_managers,
        "workspace": {
            "mode": ws_mode,
            "init_recommended": ws_mode == "local",
        },
        "goals": goal_list,
        "profiles": profile_entries,
        "recommended_profiles": recommended,
        "post_checks": post_checks,
        "agent_integrations": agents,
        "consent": {
            "default_countdown_seconds": DEFAULT_COUNTDOWN_SECONDS,
            "apply_command": apply_cmd,
        },
    }


def _poll_tty_input(timeout_s: float) -> str | None:
    if not sys.stdin or not getattr(sys.stdin, "isatty", lambda: False)():
        return None
    if os.name == "nt":
        import msvcrt

        if not msvcrt.kbhit():
            return None
        ch = msvcrt.getwch()
        if ch in ("\x03", "\x1b", "n", "N", "c", "C", "q", "Q"):
            return "cancel"
        if ch in ("\r", "\n", "y", "Y"):
            return "continue"
        return None
    ready, _, _ = select.select([sys.stdin], [], [], max(0.0, timeout_s))
    if not ready:
        return None
    line = sys.stdin.readline().strip().lower()
    if line in ("n", "no", "c", "cancel", "q", "quit"):
        return "cancel"
    if line in ("", "y", "yes"):
        return "continue"
    return None


def countdown_confirm(
    seconds: int,
    *,
    stream=None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    poll_input: Callable[[float], str | None] | None = None,
) -> bool:
    """Wait `seconds` before auto-continuing unless the user cancels."""
    out = stream if stream is not None else sys.stdout
    if seconds <= 0:
        return True
    print(
        f"Auto-continuing in {seconds}s... Press 'n' or Ctrl+C to cancel, or Enter to continue now.",
        file=out,
        flush=True,
    )
    deadline = clock() + seconds
    last_announced = seconds
    interactive = poll_input is not None or bool(
        sys.stdin and getattr(sys.stdin, "isatty", lambda: False)()
    )
    try:
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                print(
                    "Countdown complete. Proceeding with optional tool installs.",
                    file=out,
                    flush=True,
                )
                return True
            if poll_input is not None:
                action = poll_input(remaining)
            elif interactive:
                action = _poll_tty_input(min(0.25, remaining))
            else:
                action = None
            if action == "cancel":
                print("Cancelled optional tool installs.", file=out, flush=True)
                return False
            if action == "continue":
                print("Continuing now.", file=out, flush=True)
                return True
            rem_int = int(remaining)
            if rem_int != last_announced and rem_int > 0 and (rem_int <= 3 or rem_int % 5 == 0):
                print(f"  ...{rem_int}s remaining", file=out, flush=True)
                last_announced = rem_int
            if poll_input is not None:
                sleep(min(0.25, remaining))
            elif os.name == "nt" or not interactive:
                sleep(min(1.0 if not interactive else 0.25, remaining))
    except KeyboardInterrupt:
        print("\nCancelled optional tool installs.", file=out, flush=True)
        return False


def _default_configure_units(units: str) -> None:
    cfg = machine.load()
    cfg["units"] = units
    machine.save(cfg)


def _default_refresh(installed_profiles: list[str]) -> None:
    def _run() -> None:
        cfg = machine.load()
        profiles = list(dict.fromkeys([*cfg["required"], *installed_profiles]))
        report = core.doctor(profiles, cfg["printer"])
        capabilities.refresh(report)

    capabilities.automatic(_run)


def _min_free_disk_mib(profile_names: list[str]) -> int:
    total = 0
    for name in profile_names:
        spec = PROFILE_SPECS.get(name)
        total += spec.min_free_disk_mib if spec else 1024
    return total


def apply_setup(
    plan: dict,
    *,
    countdown: int = DEFAULT_COUNTDOWN_SECONDS,
    yes: bool = False,
    skip_apps: bool = False,
    skip_workspace: bool = False,
    units: str | None = None,
    confirm_fn: Callable[[int], bool] | None = None,
    provision_fn: Callable[[list[str], bool], None] | None = None,
    init_workspace_fn: Callable[[], object] | None = None,
    configure_units_fn: Callable[[str], None] | None = None,
    refresh_fn: Callable[[], None] | None = None,
    stream=None,
) -> dict:
    """Apply safe user-local setup and optionally install recommended desktop tools."""
    out = stream if stream is not None else sys.stdout
    do_provision = provision_fn or apps.provision
    do_init_ws = init_workspace_fn or (lambda: workspace.init(core.ROOT))
    do_units = configure_units_fn or _default_configure_units
    do_confirm = confirm_fn or (lambda secs: countdown_confirm(secs, stream=out))

    workspace_initialized = False
    workspace_note = None
    if not skip_workspace and plan["workspace"]["init_recommended"]:
        try:
            do_init_ws()
            workspace_initialized = True
        except ValueError as exc:
            workspace_note = _sanitize_text(str(exc)) or "Personal workspace already exists."
            print(
                f"Workspace note: {workspace_note} Use `cad workspace use PATH` to select an existing folder.",
                file=out,
                flush=True,
            )

    units_configured = None
    if units in ("in", "mm"):
        do_units(units)
        units_configured = units

    to_install = [] if skip_apps else list(plan["recommended_profiles"])
    apps_installed: list[str] = []
    apps_failed: list[str] = []
    apps_cancelled = False

    if to_install:
        disk_free = plan["station"].get("disk_free_mib")
        needed = _min_free_disk_mib(to_install)
        if type(disk_free) is int and disk_free < needed:
            raise ValueError(
                f"Low free disk space before installs: {disk_free} MiB free, "
                f"but the selected profiles need at least {needed} MiB. "
                "Free up space or install selectively with --profile."
            )
        print("Planned optional desktop tool installs:", file=out, flush=True)
        for entry in plan["profiles"]:
            if entry["profile"] in to_install:
                print(
                    f"  - {entry['profile']}: {entry['title']} (~{entry['estimated_download_mib']} MiB)",
                    file=out,
                    flush=True,
                )
        with redirect_stdout(out):
            do_provision(to_install, False)
        confirmed = True if (yes or countdown <= 0) else bool(do_confirm(countdown))
        if confirmed:
            with redirect_stdout(out):
                provision_result = do_provision(to_install, True)
                if isinstance(provision_result, dict):
                    apps_installed = list(provision_result["installed"])
                    apps_failed = list(provision_result["failed"])
                else:
                    apps_installed = list(to_install)
                if apps_installed or not apps_failed:
                    if refresh_fn is not None:
                        refresh_fn()
                    else:
                        _default_refresh(to_install)
        else:
            apps_cancelled = True

    return {
        "workspace_initialized": workspace_initialized,
        "workspace_note": workspace_note,
        "units_configured": units_configured,
        "apps_installed": apps_installed,
        "apps_failed": apps_failed,
        "apps_cancelled": apps_cancelled,
        "post_checks": list(plan["post_checks"]),
        "agent_integrations": list(plan["agent_integrations"]),
    }


def format_plan(plan: dict) -> str:
    """Format a readable station onboarding recommendation summary."""
    st = plan["station"]
    plat = plan["platform"]
    pm = plan["package_managers"]
    ram_text = f"{st['ram_total_mib'] / 1024:.1f} GiB RAM" if st["ram_total_mib"] else "RAM unknown"
    disk_text = f"{st['disk_free_mib'] / 1024:.1f} GiB free disk" if st["disk_free_mib"] else "disk free unknown"
    mode_text = "headless" if st["headless"] else "desktop"
    core_text = "Core CAD ready" if st["core_ready"] else "Core CAD check needed"
    pm_text = pm["primary"] if pm["ready"] else "none ready"
    ws = plan["workspace"]
    ws_text = (
        f"{ws['mode']} (recommend `cad workspace init`)"
        if ws["init_recommended"]
        else ws["mode"]
    )
    lines = [
        "CAD Workshop Setup Plan",
        f"  Platform  : {plat['platform']} ({'supported' if plat['supported'] else 'unsupported'})",
        f"  Station   : {st['os']} {st['arch']} · {ram_text} · {disk_text} · {mode_text}",
        f"  Core CAD  : {core_text}",
        f"  Pkg Mgr   : {pm_text}",
        f"  Workspace : {ws_text}",
    ]
    if plan["goals"]:
        lines.append(f"  Goals     : {', '.join(plan['goals'])}")

    badges = {
        "installed": "INSTALLED",
        "recommended": "RECOMMEND",
        "optional": "OPTIONAL",
        "skip": "SKIP",
    }
    lines.extend(["", "Optional Desktop Tools:"])
    for entry in plan["profiles"]:
        badge = badges.get(entry["status"], entry["status"].upper())
        size_bit = (
            f" (~{entry['estimated_download_mib']} MiB)"
            if entry["estimated_download_mib"] and entry["status"] != "installed"
            else ""
        )
        lines.append(f"  [{badge:<9}] {entry['profile']} — {entry['title']}{size_bit}")
        lines.append(f"              {entry['reason']}")
        for cmd in entry["install_commands"]:
            if entry["status"] == "recommended":
                lines.append(f"              Cmd: {cmd}")

    lines.extend(["", "Agent Integrations:"])
    for item in plan["agent_integrations"]:
        if item.get("connected"):
            tag = "connected"
        else:
            tag = "detected" if item["detected"] else "available"
        lines.append(f"  - {item['client']} ({tag}): {item['command']}")

    if plan["post_checks"]:
        lines.extend(["", "Post-Checks:"])
        for check in plan["post_checks"]:
            lines.append(f"  - {check}")

    next_hint = (
        f"Next: {plan['consent']['apply_command']} (30s auto-continue countdown; press 'n' or Ctrl+C to cancel)  |  ./cad start"
        if plan["recommended_profiles"]
        else "Next: ./cad setup --apply (initialize workspace)  |  ./cad start"
    )
    lines.extend(["", next_hint])
    return "\n".join(lines)


def register(sub) -> None:
    parser = sub.add_parser(
        "setup",
        help="inspect this computer, recommend optional tools, and finish station setup",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print machine-readable JSON output",
    )
    parser.add_argument(
        "--goal",
        action="append",
        default=[],
        choices=GOALS,
        dest="goals",
        help="intended workflow goal to tailor tool recommendations (repeatable)",
    )
    parser.add_argument(
        "--profile",
        action="append",
        default=None,
        choices=apps.PROFILES,
        dest="profiles",
        help="explicitly select optional tool profile(s) instead of auto-recommendations",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="initialize the personal workspace and install recommended optional tools",
    )
    parser.add_argument(
        "--countdown",
        type=int,
        default=DEFAULT_COUNTDOWN_SECONDS,
        help="seconds before auto-continuing optional tool installs (default 30; 0 skips wait)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="proceed immediately without waiting for the countdown",
    )
    parser.add_argument(
        "--skip-apps",
        action="store_true",
        help="skip optional desktop tool installation during --apply",
    )
    parser.add_argument(
        "--skip-workspace",
        action="store_true",
        help="skip personal workspace initialization during --apply",
    )
    parser.add_argument(
        "--units",
        choices=("in", "mm"),
        default=None,
        help="set default station units during --apply",
    )


def run(args) -> int:
    if args.countdown < 0:
        raise ValueError("--countdown must be 0 or greater.")
    plan = build_plan(goals=args.goals, profiles_override=args.profiles)
    if not args.apply:
        if args.json:
            print(json.dumps(plan, indent=2, allow_nan=False))
        else:
            print(format_plan(plan))
        return 0
    installing = bool(plan["recommended_profiles"]) and not args.skip_apps
    interactive = bool(sys.stdin and getattr(sys.stdin, "isatty", lambda: False)())
    if args.apply and installing and not args.yes and not interactive:
        raise ValueError(
            "Refusing to auto-install optional desktop tools without an interactive "
            "terminal. Re-run with --yes to proceed or --skip-apps to skip installs."
        )
    # In --json mode, send interactive countdown/preview text to stderr so stdout remains pure JSON.
    stream = sys.stderr if args.json else sys.stdout
    result = apply_setup(
        plan,
        countdown=args.countdown,
        yes=args.yes,
        skip_apps=args.skip_apps,
        skip_workspace=args.skip_workspace,
        units=args.units,
        stream=stream,
    )
    if args.json:
        print(json.dumps({"plan": plan, "result": result}, indent=2, allow_nan=False))
    else:
        print("")
        if result["workspace_initialized"]:
            print("Personal workspace initialized.")
        if result["units_configured"]:
            print(f"Default units set to {result['units_configured']}.")
        if result["apps_installed"]:
            print("Installed profiles: " + ", ".join(result["apps_installed"]))
        if result.get("apps_failed"):
            print(
                "Failed installs: "
                + ", ".join(result["apps_failed"])
                + " — re-run `cad setup --apply` to retry."
            )
        if result["apps_cancelled"]:
            print("Optional tool installs cancelled. Core CAD remains ready.")
        elif (
            not args.skip_apps
            and not result["apps_installed"]
            and not result.get("apps_failed")
        ):
            print("No optional desktop tool installs were needed.")
        print("Next: ./cad start (web studio)  |  ./cad status")
    return 0
