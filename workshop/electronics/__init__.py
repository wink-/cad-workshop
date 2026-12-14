"""KiCad PCB parsing, custom enclosure generation, and IPC-2221 trace sizing."""

from .enclosure import create_enclosure_project, enclosure_toml, plan_enclosure, render_toml
from .kicad import parse_pcb, parse_sexpr
from .tools import (
    discover_tools,
    example,
    ipc2221_trace,
    locate_kicad_cli,
    locate_ngspice,
    register,
    run,
)

__all__ = [
    "create_enclosure_project",
    "discover_tools",
    "enclosure_toml",
    "example",
    "ipc2221_trace",
    "locate_kicad_cli",
    "locate_ngspice",
    "parse_pcb",
    "parse_sexpr",
    "plan_enclosure",
    "register",
    "render_toml",
    "run",
]
