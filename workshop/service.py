"""User-level background service management for CAD Workshop (`cad service`)."""

import ipaddress
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from . import core

DEFAULT_BIND = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_AUTH_HEADER = "Tailscale-User-Login"
DEFAULT_SYSTEMD_NAME = "cad-workshop"
DEFAULT_LAUNCHD_LABEL = "com.cadworkshop.server"

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_HEADER_RE = re.compile(r"[A-Za-z0-9-]+")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _no_control(value, label):
    _require(
        isinstance(value, str)
        and value
        and value.isascii()
        and all(32 <= ord(ch) < 127 for ch in value),
        f"Invalid {label}.",
    )


def resolve_target(target="auto", platform_name=None):
    """Map --target or host platform to 'darwin' or 'linux'."""
    choice = (target or "auto").strip().lower()
    if choice in ("darwin", "macos", "launchd"):
        return "darwin"
    if choice in ("linux", "systemd"):
        return "linux"
    if choice != "auto":
        raise ValueError(f"Unsupported service target: {target}")
    host = (platform_name or sys.platform).lower()
    if host == "darwin":
        return "darwin"
    if host.startswith("linux"):
        return "linux"
    raise ValueError(
        "Native background services support macOS (launchd) and Linux (systemd --user). "
        "Pass --target darwin or --target linux with --dry-run to preview unit files."
    )


def normalize_name(target, name=None):
    """Return validated service identifier without extension."""
    if name is None or name == "":
        return DEFAULT_LAUNCHD_LABEL if target == "darwin" else DEFAULT_SYSTEMD_NAME
    _no_control(name, "service name")
    cleaned = name
    if target == "linux" and cleaned.endswith(".service"):
        cleaned = cleaned[: -len(".service")]
    elif target == "darwin" and cleaned.endswith(".plist"):
        cleaned = cleaned[: -len(".plist")]
    _require(
        ".." not in cleaned and bool(_NAME_RE.fullmatch(cleaned)),
        "Use a portable service name of 1-64 ASCII letters, digits, dots, hyphens, or underscores.",
    )
    return cleaned


def validate_bind(bind):
    _no_control(bind, "bind address")
    _require(not any(ch.isspace() for ch in bind), "Bind address cannot contain spaces.")
    return bind


def validate_port(port):
    _require(type(port) is int and 1 <= port <= 65535, "Choose a port between 1 and 65535.")
    return port


def validate_public_origin(origin):
    if origin is None or origin == "":
        return None
    _no_control(origin, "public origin")
    _require(not any(ch.isspace() for ch in origin), "Public origin cannot contain spaces.")
    parts = urlsplit(origin)
    _require(
        parts.scheme.lower() in ("http", "https")
        and bool(parts.netloc)
        and "@" not in parts.netloc
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment,
        "Public origin must be an http:// or https:// origin without path, query, fragment, or userinfo.",
    )
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def validate_trusted_proxies(proxies):
    cleaned = []
    for raw in proxies or ():
        _no_control(raw, "trusted proxy")
        item = raw.strip()
        try:
            ipaddress.ip_network(item, strict=False)
        except ValueError as exc:
            raise ValueError(f"Invalid trusted proxy IP or CIDR: {raw}") from exc
        cleaned.append(item)
    return cleaned


def validate_auth_header(header):
    if header is None or header == "":
        return None
    _no_control(header, "auth header")
    _require(bool(_HEADER_RE.fullmatch(header)), "Auth header must use ASCII letters, digits, or hyphens.")
    return header


def default_python_exe(root=None):
    base = Path(root) if root is not None else core.ROOT
    for rel in (".cad/venv/bin/python", ".cad/venv/Scripts/python.exe"):
        candidate = base / rel
        if candidate.is_file():
            return candidate
    return Path(sys.executable)


def build_serve_command(
    *,
    python_exe=None,
    root=None,
    bind=DEFAULT_BIND,
    port=DEFAULT_PORT,
    public_origin=None,
    trusted_proxies=(),
    auth_header=DEFAULT_AUTH_HEADER,
):
    """Build exact argv for `cad start --serve ... --no-open` without a shell."""
    exe = Path(python_exe) if python_exe is not None else default_python_exe(root)
    bind = validate_bind(bind)
    port = validate_port(port)
    origin = validate_public_origin(public_origin)
    proxies = validate_trusted_proxies(trusted_proxies)
    header = validate_auth_header(auth_header)

    cmd = [
        str(exe),
        "-Es",
        "-m",
        "workshop",
        "start",
        "--serve",
        "--bind",
        bind,
        "--port",
        str(port),
        "--no-open",
    ]
    if origin:
        cmd.extend(["--public-origin", origin])
    for proxy in proxies:
        cmd.extend(["--trusted-proxy", proxy])
    if header:
        cmd.extend(["--auth-header", header])
    return cmd


def _systemd_quote(value):
    text = str(value)
    if any(ch in text for ch in ("\r", "\n", "\0")):
        raise ValueError("Control characters are not allowed in systemd units.")
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if any(ch.isspace() for ch in text) or any(ch in text for ch in ('"', "'", "\\", "$", "%")):
        return f'"{escaped}"'
    return escaped


def unit_path_for(target, unit_name, *, home_dir=None, xdg_config_home=None):
    home = Path(home_dir) if home_dir is not None else Path.home()
    if target == "darwin":
        return home / "Library" / "LaunchAgents" / f"{unit_name}.plist"
    cfg = Path(xdg_config_home) if xdg_config_home is not None else (
        Path(os.environ["XDG_CONFIG_HOME"])
        if os.environ.get("XDG_CONFIG_HOME")
        else home / ".config"
    )
    return cfg / "systemd" / "user" / f"{unit_name}.service"


def launchd_log_dir(home_dir=None):
    home = Path(home_dir) if home_dir is not None else Path.home()
    return home / "Library" / "Logs" / "cad-workshop"


def render_launchd_plist(
    label,
    cmd,
    *,
    root=None,
    home_dir=None,
    env_vars=None,
):
    """Render an Apple XML 1.0 launchd LaunchAgent plist via plistlib."""
    work_dir = Path(root) if root is not None else core.ROOT
    logs = launchd_log_dir(home_dir)
    payload = {
        "Label": label,
        "ProgramArguments": list(cmd),
        "WorkingDirectory": str(work_dir),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 10,
        "StandardOutPath": str(logs / f"{label}.out.log"),
        "StandardErrorPath": str(logs / f"{label}.err.log"),
    }
    env = dict(env_vars or {})
    if env:
        payload["EnvironmentVariables"] = env
    return plistlib.dumps(payload, fmt=plistlib.FMT_XML, sort_keys=False).decode("utf-8")


def render_systemd_unit(cmd, *, root=None, env_vars=None):
    """Render a systemd --user service unit."""
    work_dir = Path(root) if root is not None else core.ROOT
    exec_start = " ".join(_systemd_quote(part) for part in cmd)
    lines = [
        "[Unit]",
        "Description=CAD Workshop Web Studio Server",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={_systemd_quote(str(work_dir))}",
        f"ExecStart={exec_start}",
        "Restart=on-failure",
        "RestartSec=5",
        'Environment="PYTHONUNBUFFERED=1"',
    ]
    for key, val in sorted((env_vars or {}).items()):
        _no_control(key, "environment key")
        _require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) is not None, "Invalid environment key.")
        lines.append(f"Environment={_systemd_quote(f'{key}={val}')}")
    lines.extend(["", "[Install]", "WantedBy=default.target", ""])
    return "\n".join(lines)


def _check_no_links(path, stop_at=None):
    """Refuse symlinks and junctions along target path."""
    path = Path(path)
    chain = []
    cur = path
    while True:
        chain.append(cur)
        if stop_at is not None and cur == stop_at:
            break
        if cur.parent == cur:
            break
        cur = cur.parent
    for candidate in reversed(chain):
        try:
            st = candidate.lstat()
        except FileNotFoundError:
            continue
        _require(
            not stat.S_ISLNK(st.st_mode) and not candidate.is_junction(),
            f"Refusing linked service path: {candidate}",
        )


def _write_unit_file(path, content):
    path = Path(path)
    _check_no_links(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_no_links(path)
    with NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", newline="\n", delete=False
    ) as stream:
        tmp_path = Path(stream.name)
        stream.write(content)
    try:
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _host_matches(target, platform_name=None):
    host = (platform_name or sys.platform).lower()
    return (target == "darwin" and host == "darwin") or (
        target == "linux" and host.startswith("linux")
    )


def _gui_domain():
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return f"gui/{uid}"


def _planned_commands(target, action, unit_name, path):
    if target == "darwin":
        domain = _gui_domain()
        if action == "install":
            return [
                ["launchctl", "bootout", domain, str(path)],
                ["launchctl", "bootstrap", domain, str(path)],
            ]
        if action == "uninstall":
            return [["launchctl", "bootout", domain, str(path)]]
        return [["launchctl", "print", f"{domain}/{unit_name}"]]
    unit_file = f"{unit_name}.service"
    if action == "install":
        return [
            ["systemctl", "--user", "daemon-reload"],
            ["systemctl", "--user", "enable", "--now", unit_file],
        ]
    if action == "uninstall":
        return [
            ["systemctl", "--user", "disable", "--now", unit_file],
            ["systemctl", "--user", "daemon-reload"],
        ]
    return [
        ["systemctl", "--user", "is-enabled", unit_file],
        ["systemctl", "--user", "is-active", unit_file],
    ]


def _run_manager(cmd, *, check=True):
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip() or f"exit {result.returncode}"
        raise ValueError(f"Service command {' '.join(cmd)} failed: {detail}")
    return result


def _service_env_vars():
    env = {}
    if ws := os.environ.get("CAD_WORKSPACE"):
        _no_control(ws, "CAD_WORKSPACE")
        env["CAD_WORKSPACE"] = ws
    return env


def install_service(
    *,
    target="auto",
    name=None,
    bind=DEFAULT_BIND,
    port=DEFAULT_PORT,
    public_origin=None,
    trusted_proxies=(),
    auth_header=DEFAULT_AUTH_HEADER,
    dry_run=False,
    root=None,
    home_dir=None,
    xdg_config_home=None,
    python_exe=None,
    platform_name=None,
):
    resolved_target = resolve_target(target, platform_name=platform_name)
    unit_name = normalize_name(resolved_target, name)
    work_root = Path(root) if root is not None else core.ROOT
    cmd = build_serve_command(
        python_exe=python_exe,
        root=work_root,
        bind=bind,
        port=port,
        public_origin=public_origin,
        trusted_proxies=trusted_proxies,
        auth_header=auth_header,
    )
    path = unit_path_for(
        resolved_target,
        unit_name,
        home_dir=home_dir,
        xdg_config_home=xdg_config_home,
    )
    env_vars = _service_env_vars()
    if resolved_target == "darwin":
        content = render_launchd_plist(
            unit_name, cmd, root=work_root, home_dir=home_dir, env_vars=env_vars
        )
    else:
        content = render_systemd_unit(cmd, root=work_root, env_vars=env_vars)

    commands = _planned_commands(resolved_target, "install", unit_name, path)
    applied = False
    note = None

    if not dry_run:
        if resolved_target == "darwin":
            logs = launchd_log_dir(home_dir)
            _check_no_links(logs)
            logs.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write_unit_file(path, content)
        if _host_matches(resolved_target, platform_name=platform_name):
            manager = "launchctl" if resolved_target == "darwin" else "systemctl"
            if shutil.which(manager):
                if resolved_target == "darwin":
                    _run_manager(commands[0], check=False)
                    _run_manager(commands[1], check=True)
                else:
                    _run_manager(commands[0], check=True)
                    _run_manager(commands[1], check=True)
                applied = True
            else:
                note = f"{manager} not found on PATH; unit file written only."
        else:
            note = "Target does not match host OS; unit file written without activating service manager."

    return {
        "ok": True,
        "action": "install",
        "dry_run": bool(dry_run),
        "target": resolved_target,
        "name": unit_name,
        "path": str(path),
        "command": cmd,
        "commands": commands,
        "content": content,
        "installed": False if dry_run else path.is_file(),
        "applied": applied,
        **({"note": note} if note else {}),
    }


def service_status(
    *,
    target="auto",
    name=None,
    dry_run=False,
    home_dir=None,
    xdg_config_home=None,
    platform_name=None,
):
    resolved_target = resolve_target(target, platform_name=platform_name)
    unit_name = normalize_name(resolved_target, name)
    path = unit_path_for(
        resolved_target,
        unit_name,
        home_dir=home_dir,
        xdg_config_home=xdg_config_home,
    )
    _check_no_links(path)
    installed = path.is_file()
    commands = _planned_commands(resolved_target, "status", unit_name, path)
    enabled = None
    active = None
    pid = None
    detail = "not installed" if not installed else "unit file present"

    if not dry_run and installed and _host_matches(resolved_target, platform_name=platform_name):
        manager = "launchctl" if resolved_target == "darwin" else "systemctl"
        if shutil.which(manager):
            if resolved_target == "darwin":
                res = _run_manager(commands[0], check=False)
                active = res.returncode == 0
                enabled = True
                if active:
                    m = re.search(r"\bpid\s*=\s*(\d+)", res.stdout)
                    if m:
                        pid = int(m.group(1))
                    detail = f"loaded (pid {pid})" if pid else "loaded"
                else:
                    detail = "not loaded in launchctl"
            else:
                en_res = _run_manager(commands[0], check=False)
                act_res = _run_manager(commands[1], check=False)
                enabled = en_res.returncode == 0 and en_res.stdout.strip() == "enabled"
                active = act_res.returncode == 0 and act_res.stdout.strip() == "active"
                if active:
                    show_res = _run_manager(
                        ["systemctl", "--user", "show", "-p", "MainPID", "--value", f"{unit_name}.service"],
                        check=False,
                    )
                    raw_pid = show_res.stdout.strip()
                    if raw_pid.isdigit() and int(raw_pid) > 0:
                        pid = int(raw_pid)
                detail = f"enabled={en_res.stdout.strip() or 'unknown'}, active={act_res.stdout.strip() or 'unknown'}"

    return {
        "ok": True,
        "action": "status",
        "dry_run": bool(dry_run),
        "target": resolved_target,
        "name": unit_name,
        "path": str(path),
        "installed": installed,
        "enabled": enabled,
        "active": active,
        "pid": pid,
        "detail": detail,
        "commands": commands,
    }


def uninstall_service(
    *,
    target="auto",
    name=None,
    dry_run=False,
    home_dir=None,
    xdg_config_home=None,
    platform_name=None,
):
    resolved_target = resolve_target(target, platform_name=platform_name)
    unit_name = normalize_name(resolved_target, name)
    path = unit_path_for(
        resolved_target,
        unit_name,
        home_dir=home_dir,
        xdg_config_home=xdg_config_home,
    )
    _check_no_links(path)
    existed = path.is_file()
    commands = _planned_commands(resolved_target, "uninstall", unit_name, path)
    removed = False
    applied = False

    if not dry_run:
        if _host_matches(resolved_target, platform_name=platform_name):
            manager = "launchctl" if resolved_target == "darwin" else "systemctl"
            if shutil.which(manager):
                if resolved_target == "darwin":
                    _run_manager(commands[0], check=False)
                    if existed:
                        path.unlink()
                        removed = True
                else:
                    _run_manager(commands[0], check=False)
                    if existed:
                        path.unlink()
                        removed = True
                    _run_manager(commands[1], check=False)
                applied = True
            elif existed:
                path.unlink()
                removed = True
        elif existed:
            path.unlink()
            removed = True

    return {
        "ok": True,
        "action": "uninstall",
        "dry_run": bool(dry_run),
        "target": resolved_target,
        "name": unit_name,
        "path": str(path),
        "existed": existed,
        "removed": removed,
        "applied": applied,
        "commands": commands,
    }


def register(sub):
    cli = sub.add_parser(
        "service", help="manage user-level background server service"
    )
    actions = cli.add_subparsers(dest="action", required=True)
    for action, desc in (
        ("install", "install and enable a user-level background service"),
        ("status", "inspect user-level service registration and runtime state"),
        ("uninstall", "disable and remove the user-level background service"),
    ):
        p = actions.add_parser(action, help=desc, allow_abbrev=False)
        p.add_argument("--name", help="override service unit or launchd label name")
        p.add_argument(
            "--target",
            choices=("auto", "darwin", "linux", "macos", "systemd", "launchd"),
            default="auto",
            help="service manager target (default auto-detect)",
        )
        p.add_argument(
            "--dry-run",
            action="store_true",
            help="preview without modifying files or service state",
        )
        p.add_argument(
            "--json",
            action="store_true",
            help="print machine-readable JSON",
        )
        if action == "install":
            p.add_argument(
                "--bind",
                default=DEFAULT_BIND,
                help=f"bind address (default {DEFAULT_BIND})",
            )
            p.add_argument(
                "--port",
                type=int,
                default=DEFAULT_PORT,
                help=f"listen port (default {DEFAULT_PORT})",
            )
            p.add_argument(
                "--public-origin",
                help="external reverse-proxy origin (e.g. https://cad.example.com)",
            )
            p.add_argument(
                "--trusted-proxy",
                action="append",
                default=[],
                help="trusted proxy IP or CIDR (repeatable)",
            )
            p.add_argument(
                "--auth-header",
                default=DEFAULT_AUTH_HEADER,
                help=f"trusted proxy identity header (default {DEFAULT_AUTH_HEADER})",
            )


def _print_human(result):
    action = result["action"]
    prefix = "[dry-run] " if result["dry_run"] else ""
    print(f"{prefix}service {action} ({result['target']}): {result['name']}")
    print(f"Unit path: {result['path']}")
    if action == "install":
        if result.get("note"):
            print(f"Note: {result['note']}")
        if result["dry_run"]:
            print("--- unit preview ---")
            print(result["content"].rstrip())
    elif action == "status":
        print(f"Installed: {'yes' if result['installed'] else 'no'}")
        print(f"Detail: {result['detail']}")
    elif action == "uninstall":
        print(f"Removed: {'yes' if result['removed'] else 'no'}")


def run(args):
    if args.action == "install":
        result = install_service(
            target=args.target,
            name=args.name,
            bind=args.bind,
            port=args.port,
            public_origin=args.public_origin,
            trusted_proxies=args.trusted_proxy,
            auth_header=args.auth_header,
            dry_run=args.dry_run,
        )
    elif args.action == "status":
        result = service_status(
            target=args.target,
            name=args.name,
            dry_run=args.dry_run,
        )
    elif args.action == "uninstall":
        result = uninstall_service(
            target=args.target,
            name=args.name,
            dry_run=args.dry_run,
        )
    else:
        raise ValueError(f"Unsupported service action: {args.action}")

    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        _print_human(result)
    return 0
