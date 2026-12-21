"""Read a fixed set of hash-checked workshop exports. No input-supplied filenames."""

import csv
import hashlib
import io
import json
import re
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .. import core
from ..parts.catalog import require

PREFIX = {kind: "build" if kind == "part" else kind for kind in core.TEMPLATES}


def regular(path, directory=False):
    require(
        not path.is_symlink() and not path.is_junction(),
        "Linked paths are not supported",
    )
    require(
        path.is_dir() if directory else path.is_file() and path.stat().st_nlink == 1,
        "Expected a local project directory or regular file",
    )
    return path


def project(name):
    core.valid_name(name)
    root = regular(core.data_root() / "projects", True)
    folder = regular(root / name, True)
    regular(folder / "design.toml")
    return folder


def kind_of(folder):
    regular(folder, True)
    kind = core.read_toml(regular(folder / "design.toml")).get("kind")
    require(isinstance(kind, str) and kind in PREFIX, "Unknown project kind")
    return kind


def history(folder):
    kind = kind_of(folder)
    out = regular(folder / "out", True) if (folder / "out").exists() else None
    pattern = PREFIX[kind] + r"-\d{8}-\d{6}-\d{6}Z"
    names = (
        sorted(p.name for p in out.iterdir() if re.fullmatch(pattern, p.name))
        if out
        else []
    )
    require(names, "Run cad build before reviewing this project")
    return names


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass
class Record:
    folder: Path
    directory: Path
    data: dict
    report: dict
    files: dict
    digest: str

    @property
    def kind(self):
        return self.data["kind"]

    def table(self, name):
        return list(csv.DictReader(io.StringIO(self.files[name].decode("utf-8-sig"))))

    def identity(self):
        return {
            "revision": self.directory.name,
            "source_sha256": sha(self.files["design.toml"]),
            "record_sha256": self.digest,
            "kind": self.kind,
        }


def read(folder, revision=None):
    kind = kind_of(folder)
    names = history(folder)
    if revision is None:
        revision = names[-1]
    require(
        isinstance(revision, str) and revision in names,
        "Unknown revision. Use cad revisions.",
    )
    dest = regular(folder / "out" / revision, True)
    raw = regular(dest / "checks.json").read_bytes()
    report = json.loads(raw)
    workflow = core.workflow(kind)
    FILES = workflow.FILES
    optional = set(getattr(workflow, "OPTIONAL_FILES", ()))
    require(
        isinstance(report, dict)
        and isinstance(report.get("sha256"), dict)
        and (set(FILES) - optional) <= set(report["sha256"]) <= set(FILES),
        "Incomplete revision manifest",
    )
    files = {}
    for name in FILES:
        if name not in report["sha256"]:
            continue
        path = regular(dest / name)
        if name.endswith((".csv", ".toml", ".svg")) or name == "model.step":
            files[name] = path.read_bytes()
            digest = sha(files[name])
        else:
            digest = file_sha(path)
        require(digest == report["sha256"][name], f"Modified revision file {name}")
    data = tomllib.loads(files["design.toml"].decode("utf-8-sig"))
    require(
        data.get("name") == folder.name
        and data.get("kind") == kind
        and (
            report.get("project") == folder.name
            if kind == "part"
            else report.get("kind") == kind
        ),
        "Revision does not belong to this project",
    )
    if revision == names[-1]:
        require(
            files["design.toml"] == regular(folder / "design.toml").read_bytes(),
            "Design changed. Rebuild before reviewing the latest revision.",
        )
    return Record(folder, dest, data, report, files, sha(raw))


FURNITURE_FAMILIES = (
    "workbench",
    "bench",
    "desk",
    "table",
    "shelves",
    "kitchen",
    "garage",
    "workshop",
)
WOOD_CONCEPT = (
    "Concept. Check measured stock, hardware patterns, joints, tip restraint and load capacity."
)
CABINET_CONCEPT = "Concept only. Check hardware, loading, bracing and wall restraint."
BUILDING_CONCEPT = "Concept only. Stock, structure and site conditions require review."


def shop_findings(kind, data, status, hardware_count=None, operations=None):
    """Advisory findings that a checked concept revision still needs before building."""
    warnings = []
    status = str(status or "")
    concept = status.lower().startswith("concept")
    if kind == "architecture" and concept:
        warnings.append(
            finding(
                "CONCEPT_ONLY",
                "architecture",
                status,
                "Confirm dimensions, site, loads, and permits with qualified reviewers.",
            )
        )
    elif kind == "wood":
        if concept:
            warnings.append(
                finding(
                    "CONCEPT_ONLY",
                    (data or {}).get("family", "wood"),
                    status,
                    "Record measured stock, joints, hardware, and load checks before treating this revision as ready to build.",
                )
            )
        family = (data or {}).get("family")
        if family in FURNITURE_FAMILIES:
            if not hardware_count:
                warnings.append(
                    finding(
                        "MISSING_HARDWARE",
                        family,
                        "This furniture revision lists no hardware.",
                        "Add the frame fasteners, or record why the joints need none.",
                    )
                )
            if not operations:
                warnings.append(
                    finding(
                        "NO_MACHINING",
                        family,
                        "This furniture revision lists no drilling or routing operations.",
                        "Add the joint and fastener operations before cutting.",
                    )
                )
    elif kind == "cabinet" and concept:
        warnings.append(
            finding(
                "CONCEPT_ONLY",
                "cabinet",
                status,
                "Check hardware, loading, bracing, and wall restraint before building.",
            )
        )
    elif kind == "building" and concept:
        warnings.append(
            finding(
                "CONCEPT_ONLY",
                "building",
                status,
                "Confirm stock, structure, and site conditions before construction.",
            )
        )
    return warnings


def finding(code, location, evidence, action, severity="warning"):
    return {
        "code": code,
        "location": location,
        "severity": severity,
        "evidence": evidence,
        "action": action,
    }


def describe(r):
    d, rep = r.data, r.report
    warnings = []
    result = {**r.identity(), "findings": warnings}
    if r.kind == "architecture":
        metrics = {
            key: rep[key]
            for key in (
                "size_mm",
                "storeys",
                "spaces",
                "elements",
                "openings",
                "gross_m2",
                "net_m2",
                "roof_m2",
                "porch_roof_m2",
                "ridge_mm",
                "roof_style",
                "paper",
                "scale",
            )
        }
        metrics["drawing_pages"] = rep["checks"]["drawing_pages"]
        metrics["service_length_m"] = round(
            sum(float(row["length_m"]) for row in r.table("service-lengths.csv")), 6
        )
        result["features"] = {
            prefix + "." + row["id"]: {k: v for k, v in row.items() if k != "id"}
            for prefix, file in [
                ("level", "levels.csv"),
                ("wall", "walls.csv"),
                ("opening", "openings.csv"),
                ("element", "elements.csv"),
                ("roof", "roofs.csv"),
                ("route", "routes.csv"),
                ("fixture", "fixtures.csv"),
            ]
            for row in r.table(file)
        }
        result["assumptions"] = {
            "scope": rep["status"],
            "coordination": rep["warnings"],
        }
        warnings.extend(shop_findings("architecture", d, rep.get("status")))
        if rep["site"]:
            metrics["setback_status"] = rep["site"]["status"]
            metrics["coverage_percent"] = rep["site"]["coverage_percent"]
            if metrics["setback_status"] != "clear":
                warnings.append(
                    finding(
                        "SITE_LIMIT",
                        "site",
                        rep["site"],
                        "Check the parcel, all projections and measured setbacks before proceeding.",
                    )
                )
    elif r.kind == "wood":
        metrics = {
            k: rep[k]
            for k in (
                "size_mm",
                "family",
                "panels",
                "boards",
                "pieces",
                "operations",
                "hardware_count",
                "currency",
            )
        }
        from ..wood import params as wood_params

        d_norm = wood_params.normalize(d)
        metrics.update({k: d_norm[k] for k in ("width_mm", "depth_mm", "height_mm")})
        metrics["net_wood_mm3"] = rep["checks"]["net_wood_mm3"]
        result["features"] = {
            prefix + "." + row["id"]: {k: v for k, v in row.items() if k != "id"}
            for prefix, file in [
                ("panel", "panels.csv"),
                ("board", "cut-list.csv"),
                ("op", "operations.csv"),
                ("hardware", "hardware.csv"),
            ]
            for row in r.table(file)
        }
        result["assumptions"] = {
            "geometry": "Stock and operation coordinates in mm. Verify local face orientations.",
            "unresolved": rep["status"],
        }
        warnings.extend(
            shop_findings(
                "wood",
                d,
                rep.get("status"),
                rep.get("hardware_count"),
                rep.get("operations"),
            )
        )
        mobility = rep.get("mobility")
        if isinstance(mobility, dict):
            tip = mobility.get("static_tipping_screening", {})
            metrics["finished_elevation_mm"] = mobility["finished_elevation_mm"]
            metrics["caster_count"] = mobility["caster_count"]
            metrics["caster_mounted_height_mm"] = mobility["mounted_height_mm"]
            metrics["rated_total_capacity_kg"] = mobility["rated_total_capacity_kg"]
            metrics["tipping_horizontal_force_kgf"] = tip["tipping_horizontal_force_kgf"]
            metrics["tipping_horizontal_force_n"] = tip["tipping_horizontal_force_n"]
            if "wing_edge_vertical_tip_load_kg" in tip:
                metrics["wing_edge_vertical_tip_load_kg"] = tip[
                    "wing_edge_vertical_tip_load_kg"
                ]
            result["assumptions"]["mobility"] = tip["disclaimer"]
            if (
                tip["effective_half_track_mm"] <= 0
                or tip["tipping_horizontal_force_kgf"] < 10
                or (
                    "wing_edge_vertical_tip_load_kg" in tip
                    and tip["wing_edge_vertical_tip_load_kg"] < 15
                )
            ):
                warnings.append(
                    finding(
                        "TIPPING_RISK",
                        "casters",
                        tip,
                        "Increase caster stance width, lower center of gravity, or shorten cantilevered wings.",
                    )
                )
    elif r.kind == "cabinet":
        metrics = {
            key: rep[key]
            for key in (
                "size_mm",
                "panels",
                "shelves",
                "clear_width_mm",
                "clear_heights_mm",
                "estimated_mass_kg",
            )
            if key in rep
        }
        metrics.update(
            {
                k: v
                for k, v in d.items()
                if k.endswith("_mm") and isinstance(v, (int, float))
            }
        )
        result["features"] = {
            "panel." + row["id"]: {k: v for k, v in row.items() if k != "id"}
            for row in r.table("panels.csv")
        }
        result["assumptions"] = {
            "geometry": "Panel sizes in mm. Compare matching panel IDs.",
            "unresolved": "Verify stock, grain, joinery, support and anti-tip anchorage.",
        }
        warnings.extend(shop_findings("cabinet", d, rep.get("status")))
    elif r.kind == "profile":
        metrics = {key: rep[key] for key in ("profile", "envelope_mm", "volume_mm3")}
        metrics.update(
            scale=d["scale"], thickness_mm=d["thickness_mm"], holes=len(d["holes_mm"])
        )
        result["features"] = {
            "outline_mm": d["outline_mm"],
            **{"bore." + str(i): h for i, h in enumerate(d["holes_mm"], 1)},
        }
        result["assumptions"] = {
            "geometry": "Nominal flat extrusion, outline and holes in source mm before XY scale.",
            "unresolved": "Compare original measurements, hidden detail and material thickness. Confirm the fit by test print.",
        }
    elif r.kind == "custom":
        metrics = {
            key: rep[key]
            for key in ("envelope_mm", "volume_mm3", "profile", "required_wall_mm")
            if key in rep
        }
        metrics.update(
            {
                "parameters." + key: v
                for key, v in d.get("parameters", {}).items()
                if type(v) in (int, float)
            }
        )
        metrics.update(
            {
                k: rep["estimate"][k]
                for k in ("filament_g", "time_min", "total_cost", "currency")
            }
        )
        result["features"] = {"feature." + k: v for k, v in rep["features"].items()}
        result["features"].update(
            {"bore." + k: v for k, v in rep.get("through_bores", {}).items()}
        )
        result["assumptions"] = {
            "geometry": "Nominal STEP in mm",
            "unresolved": "Check slicing, unsupported regions, process settings and fit on the real machine.",
        }
    elif r.kind == "part":
        metrics = {
            key: rep[key]
            for key in (
                "part",
                "fit",
                "envelope_mm",
                "target_bores_mm",
                "mesh_bores_mm",
                "min_wall_mm",
                "required_wall_mm",
                "bore_tolerance_mm",
            )
        }
        metrics.update(
            hardware=d["hardware"],
            volume_mm3=rep["checks"]["step"]["volume_mm3"],
            **d["dimensions"],
        )
        holes = r.table("bores.csv")
        clearances = [
            float(h["lower_mm"]) - rep["hardware"]["shank_mm"]
            for h in holes
            if h["purpose"] == "fastener"
        ]
        if clearances:
            metrics["min_radial_clearance_mm"] = round(min(clearances) / 2, 6)
        result["features"] = {
            "bore." + h["id"]: [float(h[k]) for k in ("x_mm", "y_mm", "target_mm")]
            for h in holes
        }
        result["assumptions"] = {
            "geometry": "Nominal STEP in mm. Bore entries are x, y and diameter.",
            "compensation_mm": rep["printer"]["hole_correction_mm"],
            "profile": rep["profile"],
            "wall_source": "Printer line width × requested wall lines",
            "unresolved": "Verify actual fit, slicing and material on the intended machine.",
        }
    else:
        from .access import from_source, routes

        plan = from_source(d, paper=rep["paper"], scale=rep["scale"])
        result["access"] = access = routes(plan)
        for label in access["unreachable"]:
            warnings.append(
                finding(
                    "NO_DOOR_ROUTE",
                    label,
                    "No confirmed door path from outside",
                    "Review the room and doors or document the intentional separation.",
                )
            )
        for door in access["unresolved_doors"]:
            warnings.append(
                finding(
                    "UNKNOWN_DOOR_SIDES",
                    door,
                    "Could not identify both sides",
                    "Check room boundaries and the host wall.",
                )
            )
        metrics = {
            key: rep[key]
            for key in ("size_mm", "net_m2", "footprint_m2", "rooms", "scale", "paper")
        }
        features = {}
        for name, key in [("walls.csv", "wall"), ("openings.csv", "id")]:
            for row in r.table(name):
                features[("wall." if key == "wall" else "opening.") + row[key]] = {
                    k: float(v) if k.endswith("_mm") else v
                    for k, v in row.items()
                    if k != key
                }
        for opening in plan.openings:
            features["opening." + opening.id]["jambs_mm"] = [
                [round(x, 6) for x in pt] for pt in opening.endpoints
            ]
        metrics.update(
            {
                "area_m2." + name: round(room.polygon.area / 1e6, 6)
                for name, room in zip(access["room_labels"], plan.rooms)
            }
        )
        result["features"] = features
        result["assumptions"] = {
            "geometry": "Wall centerlines and opening offsets in mm",
            "unresolved": "Door paths ignore furniture, clear widths, accessibility, egress and code.",
        }
        if r.kind == "building":
            metrics.update(
                roof_area_m2=rep["roof_area_m2"],
                ridge_mm=rep["ridge_above_floor_mm"],
                pitch=rep["pitch"],
                cuts=rep["checks"]["cuts"],
                waste_percent=rep["waste_percent"],
            )
            metrics.update({"count." + k: v for k, v in rep["members"].items()})
            result["assumptions"]["structure"] = (
                "Concept quantities only. Verify loads, connections and actual stock."
            )
            warnings.extend(shop_findings("building", d, rep.get("status")))
    result["metrics"] = metrics
    return result


def cut_groups(rec):
    groups = defaultdict(list)
    for row in rec.table("cut-list.csv"):
        # Match by host and role, never the generated sequence number.
        key = "/".join([row["host"], row["opening"] or "-", row["role"]])
        groups[key].append(
            tuple(
                float(row[k])
                for k in (
                    "face_mm",
                    "depth_mm",
                    "long_mm",
                    "short_mm",
                    "start_off_square_deg",
                    "end_off_square_deg",
                )
            )
        )
    return {k: sorted(v) for k, v in groups.items()}
