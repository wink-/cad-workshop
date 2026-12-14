"""Cross-platform stdio MCP launcher for CAD Workshop plugin clients."""

from __future__ import annotations

import importlib.util
import os
import platform
import subprocess
import sys
from pathlib import Path

MISSING_RUNTIME_MESSAGE = (
    "CAD Workshop runtime not initialized. Run bash setup/install.sh "
    "(Linux/macOS) or .\\setup\\install.ps1 (Windows) first."
)


def _is_windows(platform_name: str | None = None) -> bool:
    if platform_name is None:
        return os.name == "nt" or platform.system().lower().startswith("win")
    low = platform_name.strip().lower()
    return low.startswith("win") or low == "nt"


def resolve_root(env: dict[str, str] | None = None) -> Path:
    """Resolve the CAD Workshop root from plugin env vars or script location."""
    mapping = os.environ if env is None else env
    for key in ("PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"):
        raw = (mapping.get(key) or "").strip()
        if raw and not raw.startswith("${"):
            return Path(raw).resolve()
    return Path(__file__).resolve().parents[1]


def _venv_python(root: Path, platform_name: str | None = None) -> Path:
    if _is_windows(platform_name):
        return root / ".cad" / "venv" / "Scripts" / "python.exe"
    return root / ".cad" / "venv" / "bin" / "python"


def _workshop_importable() -> bool:
    return importlib.util.find_spec("workshop") is not None


def resolve_command(
    root: Path | str,
    extra_args: list[str] | tuple[str, ...] | None = None,
    platform_name: str | None = None,
) -> tuple[str, list[str]]:
    """Return (python_executable, argv) for launching the read-only studio MCP server."""
    root_path = Path(root).resolve()
    venv_py = _venv_python(root_path, platform_name=platform_name)
    if venv_py.is_file():
        python_exe = str(venv_py)
    elif _workshop_importable():
        python_exe = sys.executable
    else:
        raise RuntimeError(MISSING_RUNTIME_MESSAGE)

    server_script = str(root_path / "setup" / "review_server.py")
    argv = [python_exe, "-Es", server_script, "mcp", "--studio"]
    if extra_args:
        argv.extend(str(arg) for arg in extra_args)
    return python_exe, argv


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    root = resolve_root()
    try:
        python_exe, cmd = resolve_command(root, extra_args=args)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if not (root / "setup" / "review_server.py").is_file():
        print(MISSING_RUNTIME_MESSAGE, file=sys.stderr)
        return 1

    if _is_windows():
        completed = subprocess.run(cmd, check=False)
        return int(completed.returncode)

    os.execv(python_exe, cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
