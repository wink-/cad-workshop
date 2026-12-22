"""Single source of nominal hardware, fit selection and FDM process settings."""

import csv
import hashlib
import json
import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..apps import ROOT
from ..core import read_toml, valid_name

CATALOG = ROOT / "library/hardware.csv"
PROFILES = ROOT / "profiles"
DEFAULT_PROFILE = "generic-pla"
FITS = ("close", "normal", "loose")
_LOCAL_PROFILES = ContextVar("cad_local_profiles", default=None)


def require(test, message):
    if not test:
        raise ValueError(message)


def number(value, label, low=0.001, high=10000):
    require(
        type(value) in (int, float) and low <= value <= high and math.isfinite(value),
        f"{label} must be a finite number between {low} and {high}",
    )
    return value


def schema(data, keys, label):
    require(isinstance(data, dict), f"{label} must be a table")
    diff = set(data) ^ set(keys)
    require(not diff, f"Missing or unknown {label} fields: {', '.join(sorted(diff))}")


@dataclass(frozen=True)
class Fastener:
    id: str
    shank_mm: float
    pitch_mm: float
    close_mm: float
    normal_mm: float
    loose_mm: float
    head_od_mm: float
    head_height_mm: float
    key_mm: float
    nut_af_mm: float | None
    nut_height_mm: float | None
    washer_od_mm: float | None

    def clearance(self, fit):
        require(fit in FITS, f"fit must be one of {FITS}")
        return getattr(self, f"{fit}_mm")


def hardware(path=CATALOG):
    result = {}
    with Path(path).open(encoding="utf8", newline="") as stream:
        rows = csv.reader(stream)
        require(
            next(rows, []) == [f.name for f in fields(Fastener)],
            "Invalid hardware header",
        )
        for row in rows:
            require(
                len(row) == len(fields(Fastener)),
                f"Invalid hardware row {rows.line_num}",
            )
            name = row[0]
            require(
                name and name not in result, f"Empty or duplicate hardware ID {name}"
            )
            values = [number(float(v), name) if v else None for v in row[1:]]
            require(
                None not in values[:8]
                and (None not in values[8:] or values[8:] == [None] * 3),
                f"Incomplete hardware dimensions for {name}",
            )
            item = Fastener(name, *values)
            require(
                item.shank_mm
                < item.close_mm
                < item.normal_mm
                < item.loose_mm
                < item.head_od_mm,
                f"Invalid clearance sequence for {name}",
            )
            result[name] = item
    require(result, "Hardware catalog is empty")
    return result


def lookup(key):
    items = hardware()
    require(
        isinstance(key, str) and key in items,
        f"Unknown fastener {key!r}. Run cad hardware.",
    )
    return items[key]


@dataclass(frozen=True)
class Profile:
    printer: str
    material: str
    build_mm: list
    margin_mm: float
    nozzle_mm: float
    line_width_mm: float
    layer_mm: float
    wall_lines: int
    min_layers: int
    hole_correction_mm: float

    def __post_init__(self):
        for label in (self.printer, self.material):
            require(
                isinstance(label, str) and label.strip() and label.isprintable(),
                "Specify printer and material",
            )
        require(
            isinstance(self.build_mm, list) and len(self.build_mm) == 3,
            "build_mm must give X, Y and Z",
        )
        for span in self.build_mm:
            number(span, "build_mm")
        number(self.margin_mm, "margin_mm", 0)
        require(
            2 * self.margin_mm < min(self.build_mm[:2]),
            "Bed margin consumes the build area",
        )
        number(self.nozzle_mm, "nozzle_mm", 0.1, 3)
        number(
            self.line_width_mm,
            "line_width_mm",
            self.nozzle_mm * 0.8,
            self.nozzle_mm * 2,
        )
        number(self.layer_mm, "layer_mm", 0.01, self.nozzle_mm * 0.8)
        for count in (self.wall_lines, self.min_layers):
            require(
                type(count) is int and 1 <= count <= 100,
                "wall_lines and min_layers must be positive integers up to 100",
            )
        number(self.hole_correction_mm, "hole_correction_mm", -0.5, 0.5)

    @property
    def wall(self):
        return round(self.line_width_mm * self.wall_lines, 6)


@contextmanager
def local_profiles(home):
    """Use the scanned workspace's profiles without switching the user's selection."""
    token = _LOCAL_PROFILES.set(home / "profiles" / "local")
    try:
        yield
    finally:
        _LOCAL_PROFILES.reset(token)


def profile_directory(folder):
    if folder == "print":
        return PROFILES / folder
    if folder == "local" and (local := _LOCAL_PROFILES.get()) is not None:
        return local
    if PROFILES.parent == ROOT:
        from .. import core

        return core.data_root() / PROFILES.name / folder
    from ..workspace import home

    return home(PROFILES.parent) / PROFILES.name / folder


def profile_path(name):
    valid_name(name)
    files = [
        p
        for folder in ("print", "local")
        if (p := profile_directory(folder) / f"{name}.toml").is_file()
    ]
    require(
        len(files) == 1,
        f"Expected one profile named {name!r} in profiles/print or profiles/local",
    )
    return files[0]


def profile(name):
    settings = read_toml(profile_path(name))
    schema(settings, [f.name for f in fields(Profile)], "printer profile")
    return Profile(**settings)


def profile_digest(printer):
    return hashlib.sha256(
        json.dumps(asdict(printer), sort_keys=True).encode()
    ).hexdigest()


def save_local(name, printer, comment):
    from ..sync import linked

    valid_name(name)
    require(
        not (PROFILES / "print" / f"{name}.toml").exists(),
        "Cannot shadow a shared profile",
    )
    local = profile_directory("local")
    require(not linked(local), "Use a local printer profile directory")
    local.mkdir(exist_ok=True)
    target = local / f"{name}.toml"
    with target.open("x", encoding="utf8") as stream:
        stream.write(comment + "\n")
        for key, value in asdict(printer).items():
            stream.write(f"{key} = {json.dumps(value, ensure_ascii=False)}\n")
    return target
