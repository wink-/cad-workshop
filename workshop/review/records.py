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


_NON_STRUCTURAL_HW_TOKENS = (
    "glide",
    "foot",
    "feet",
    "leveler",
    "pad",
    "handle",
    "pull",
    "knob",
)
_GLUE_GROUP_ROLES = frozenset(
    {"top", "shelf", "leg", "panel", "door", "case-side", "case-back", "divider"}
)
_NON_JOINING_OP_KINDS = frozenset({"notch", "cutout", "slot-clear"})


def _is_structural_hardware(kind):
    low = str(kind or "").strip().lower()
    return bool(low) and not any(tok in low for tok in _NON_STRUCTURAL_HW_TOKENS)


def _aabb(row):
    x0 = float(row["x_mm"])
    y0 = float(row["y_mm"])
    z0 = float(row["z_mm"])
    return (
        x0,
        x0 + float(row["span_x_mm"]),
        y0,
        y0 + float(row["span_y_mm"]),
        z0,
        z0 + float(row["span_z_mm"]),
    )


def _pt_near_aabb(pt, box, reach=28.0, face_tol=2.0):
    px, py, pz = pt
    x0, x1, y0, y1, z0, z1 = box
    dx = max(x0 - px, 0.0, px - x1)
    dy = max(y0 - py, 0.0, py - y1)
    dz = max(z0 - pz, 0.0, pz - z1)
    outside = [d for d in (dx, dy, dz) if d > face_tol]
    if not outside:
        return True
    return len(outside) == 1 and outside[0] <= reach


def _interpenetrates(a, b, min_depth=1.0):
    """True when two AABBs overlap by more than min_depth on every axis (seated in a cut)."""
    return all(
        min(a[2 * i + 1], b[2 * i + 1]) - max(a[2 * i], b[2 * i]) > min_depth
        for i in range(3)
    )


_CAPTURE_OP_KINDS = frozenset({"groove", "dado", "rabbet", "mortise"})


def _share_glue_face(a, b, tol=0.5, min_overlap=10.0):
    touch = 0
    overlaps = 0
    for i in range(3):
        a0, a1 = a[2 * i], a[2 * i + 1]
        b0, b1 = b[2 * i], b[2 * i + 1]
        gap = max(a0 - b1, b0 - a1)
        ov = min(a1, b1) - max(a0, b0)
        if abs(gap) <= tol and ov <= tol:
            touch += 1
        elif ov >= min_overlap:
            overlaps += 1
    return touch == 1 and overlaps == 2


def _pocket_exit_vector(pt, owner_box):
    """Project a pocket-screw coordinate onto the owner piece's mating edge.

    Returns (exit_pt, axis, direction) where exit_pt is shifted to board mid-thickness
    when the coordinate lies on the outer pocket face, and direction is +1/-1 into the
    receiving piece. Returns None if no mating edge is within the pocket-hole setback range.
    """
    px, py, pz = pt
    coords = [px, py, pz]
    best = None
    for axis in range(3):
        lo, hi = owner_box[2 * axis], owner_box[2 * axis + 1]
        for direction, edge_val in ((-1.0, lo), (1.0, hi)):
            dist = abs(coords[axis] - edge_val)
            if 12.0 <= dist <= 40.0:
                score = abs(dist - 25.4)
                if best is None or score < best[0]:
                    projected = list(coords)
                    projected[axis] = edge_val
                    # Shift outer-face coordinates to the board's mid-thickness exit plane.
                    for other in range(3):
                        if other == axis:
                            continue
                        olo, ohi = owner_box[2 * other], owner_box[2 * other + 1]
                        if ohi - olo <= 51.0 and (
                            abs(coords[other] - olo) <= 0.5 or abs(coords[other] - ohi) <= 0.5
                        ):
                            projected[other] = (olo + ohi) / 2.0
                    best = (score, (tuple(projected), axis, direction))
    return best[1] if best is not None else None


def _glue_seams(pieces, tol=0.5, min_overlap=10.0):
    """Return shared glue-plane descriptors between adjacent same-role solid pieces."""
    seams = []
    ids = sorted(pieces)
    for idx, aid in enumerate(ids):
        a = pieces[aid]
        if a["role"] not in _GLUE_GROUP_ROLES:
            continue
        abox = a["box"]
        for bid in ids[idx + 1 :]:
            b = pieces[bid]
            if b["role"] != a["role"]:
                continue
            bbox = b["box"]
            touch_axes = []
            overlaps = {}
            for ax in range(3):
                a0, a1 = abox[2 * ax], abox[2 * ax + 1]
                b0, b1 = bbox[2 * ax], bbox[2 * ax + 1]
                gap = max(a0 - b1, b0 - a1)
                ov_lo, ov_hi = max(a0, b0), min(a1, b1)
                ov = ov_hi - ov_lo
                if abs(gap) <= tol and ov <= tol:
                    coord = (a1 + b0) / 2.0 if abs(a1 - b0) <= abs(b1 - a0) else (b1 + a0) / 2.0
                    touch_axes.append((ax, coord))
                elif ov >= min_overlap:
                    overlaps[ax] = (ov_lo, ov_hi)
            if len(touch_axes) == 1 and len(overlaps) == 2:
                seam_axis, coord = touch_axes[0]
                seams.append(
                    {
                        "pair": (aid, bid),
                        "role": a["role"],
                        "axis": seam_axis,
                        "coord": coord,
                        "bounds": overlaps,
                    }
                )
    return seams


def _ortho_seg_dist(a0, a1, axis_a, b0, b1, axis_b):
    """Exact minimum Euclidean distance between two orthogonal axis-aligned segments."""
    other = 3 - axis_a - axis_b
    a_lo, a_hi = (a0[axis_a], a1[axis_a]) if a0[axis_a] <= a1[axis_a] else (a1[axis_a], a0[axis_a])
    b_lo, b_hi = (b0[axis_b], b1[axis_b]) if b0[axis_b] <= b1[axis_b] else (b1[axis_b], b0[axis_b])
    da = max(a_lo - b0[axis_a], 0.0, b0[axis_a] - a_hi)
    db = max(b_lo - a0[axis_b], 0.0, a0[axis_b] - b_hi)
    dc = abs(a0[other] - b0[other])
    return (da * da + db * db + dc * dc) ** 0.5


def _declared_exit(hw, pt, box, patterns):
    """Use the declared mating edge when the generator identifies a pocket screw."""
    key, sep, suffix = str(hw.get("id", "")).rpartition("-screw-")
    row = patterns.get((key, hw.get("piece"))) if sep and suffix.isdigit() else None
    if not row:
        return _pocket_exit_vector(pt, box)
    from ..wood.furniture import _norm_edge

    edge = _norm_edge(row["edge"], "pocket hole")
    axis = "xyz".index(edge[0])
    face = "xyz".index(row["face"][0])
    direction = 1 if edge[1] == "+" else -1
    projected = list(pt)
    projected[axis] = box[2*axis + (direction > 0)]
    projected[face] = (box[2*face] + box[2*face+1])/2
    return tuple(projected), axis, direction


def wood_dfm_findings(data, panels, boards, operations, hardware):
    """Woodshop manufacturability (DFM) advisories for checked wood revisions."""
    warnings = []
    pieces = {}
    for row in (*boards, *panels):
        pid = row.get("id")
        if not pid:
            continue
        pieces[pid] = {
            "id": pid,
            "role": str(row.get("role") or "").strip().lower(),
            "box": _aabb(row),
            "spans": (
                float(row["span_x_mm"]),
                float(row["span_y_mm"]),
                float(row["span_z_mm"]),
            ),
        }

    patterns = {(r["id"], r["piece"]): r for r in (data or {}).get("pocket_holes", [])}
    if (data or {}).get("pending_slides"):
        owners = {h["id"]: h["piece"] for h in hardware}
        pending = [dict(slide=r["slide"], moving=owners[r["slide"]], support=r["support"])
                   for r in data["pending_slides"]]
        warnings.append(finding(
            "SLIDE_PATTERN_PENDING", "hardware", pending,
            "Slide mounting holes are pending. Confirm hole positions for both slide members, "
            "pilot diameter and depth against the actual hardware before drilling.",
        ))
    receivers = {f"{r['id']}-{i:02d}-fastener": r["receiver"]
                 for r in (data or {}).get("screw_joints", [])
                 for i in range(1, len(r["points_mm"])+1)}
    # 1. NARROW_POCKET_HOLE_PAIR: crowded pocket holes on narrow stock or too close to edge.
    pocket_groups = {}
    for op in operations:
        if str(op.get("kind") or "").strip().lower() != "pocket-hole":
            continue
        pid = op.get("piece")
        face = str(op.get("face") or "").strip().lower()
        if pid not in pieces or len(face) != 2 or face[0] not in "xyz":
            continue
        pocket_groups.setdefault((pid, face), []).append(
            (float(op["u_mm"]), float(op["v_mm"]))
        )
    narrow_issues = []
    for (pid, face), pts in sorted(pocket_groups.items()):
        axis = "xyz".index(face[0])
        other = [i for i in range(3) if i != axis]
        span_u, span_v = pieces[pid]["spans"][other[0]], pieces[pid]["spans"][other[1]]
        flagged = set()
        for fixed_idx, spread_idx, spread_span in ((0, 1, span_v), (1, 0, span_u)):
            buckets = {}
            for pt in pts:
                key = round(pt[fixed_idx] / 2.0)
                buckets.setdefault(key, []).append(pt[spread_idx])
            for vals in buckets.values():
                if len(vals) < 2:
                    continue
                vals.sort()
                min_gap = min(b - a for a, b in zip(vals, vals[1:]))
                min_edge = min(vals[0], spread_span - vals[-1])
                reasons = []
                if spread_span <= 51.0:
                    reasons.append(f"face width {spread_span:.1f} mm <= 51 mm (2 in)")
                if min_gap < 22.0 - 1e-3:
                    reasons.append(f"spacing {min_gap:.1f} mm < 22 mm")
                if min_edge < 11.0 - 1e-3:
                    reasons.append(f"edge margin {min_edge:.1f} mm < 11 mm")
                if reasons and pid not in flagged:
                    flagged.add(pid)
                    narrow_issues.append(
                        {
                            "piece": pid,
                            "face": face,
                            "holes": len(vals),
                            "reasons": reasons,
                        }
                    )
    if narrow_issues:
        names = ", ".join(item["piece"] for item in narrow_issues[:6])
        if len(narrow_issues) > 6:
            names += f" (+{len(narrow_issues) - 6} more)"
        warnings.append(
            finding(
                "NARROW_POCKET_HOLE_PAIR",
                "pocket_holes",
                narrow_issues,
                f"Crowded pocket-hole pair on {names}; use 1 centered screw on <=2 in (1x2) stock or widen spacing/edge margin to avoid splitting.",
            )
        )

    # 2. UNFASTENED_WOOD_PART: explicit-frame pieces with no modeled joinery or structural hardware.
    if (data or {}).get("frame") == "explicit" and pieces:
        from ..wood.connections import end_message, joint_groups, missing_ends, needs_review
        from ..wood.types import Piece

        fastened = set()
        connections = (data or {}).get("connections", [])
        provisional = []
        for joint in connections:
            if needs_review(joint):
                provisional.append(joint["id"])
            # A proposed or unquantified joint has a named pair. Its approval
            # and purchase status is separate from a missing connection.
            if needs_review(joint) or joint["kind"] == "glue":
                fastened.update((joint["piece"], joint["mate"]))
        if provisional:
            warnings.append(finding(
                "UNCONFIRMED_CONNECTION", "joinery", {"connections": provisional},
                "Verify proposed joints and missing quantities or fastener lengths before drilling or purchasing.",
            ))
        rows = [*connections, *data.get("pocket_holes", [])]
        rows.extend({"piece": j["piece"], "mate": j["receiver"]} for j in data.get("screw_joints", []))
        if rows:
            subassemblies = [group for group in joint_groups(pieces, rows) if len(group) > 1]
            if len(subassemblies) > 1:
                warnings.append(finding(
                    "SEPARATE_WOOD_ASSEMBLIES", "joinery", {"groups": subassemblies},
                    "The named joints leave separate subassemblies. Check how they connect.",
                ))
        # Use actual dimensions from the checked schedules, including legacy
        # explicit projects without compiled requirement tables.
        axes = {r["id"]: r["axes"] for r in data.get("extra_boards", []) if "axes" in r}
        stock = []
        for pid, info in pieces.items():
            order = tuple(sorted(range(3), key=info["spans"].__getitem__, reverse=True))
            stock.append(Piece(pid, info["box"][::2], info["spans"], "", "board",
                               tuple(axes.get(pid, order)), role=info["role"]))
        ends = missing_ends(stock, rows)
        if ends:
            warnings.append(finding(
                "MISSING_END_ATTACHMENT", "joinery", {"ends": ends, "count": len(ends)},
                " ".join(end_message(item) for item in ends[:4])
                + " Verify bearing or another support where an end is intentionally free.",
            ))
        for op in operations:
            pid = op.get("piece")
            kind = str(op.get("kind") or "").strip().lower()
            if pid in pieces and kind not in _NON_JOINING_OP_KINDS and kind not in ("joint-pilot", "dowel-bore"):
                fastened.add(pid)
        pocket_exit_pts = []
        general_hw_pts = []
        for hw in hardware:
            kind = str(hw.get("kind") or "").strip().lower()
            if not _is_structural_hardware(kind):
                continue
            pid = hw.get("piece")
            if hw.get("mate") in pieces and pid in pieces:
                # A named fastener connects just this pair. A nearby board or
                # a crossing rail must not inherit the same hardware station.
                fastened.update((pid, hw["mate"]))
                continue
            if pid in pieces:
                fastened.add(pid)
            try:
                pt = (float(hw["x_mm"]), float(hw["y_mm"]), float(hw["z_mm"]))
            except (KeyError, TypeError, ValueError):
                continue
            if hw.get("id") in receivers:
                fastened.add(receivers[hw["id"]])
            elif "pocket" in kind and pid in pieces:
                group, sep, number = str(hw.get("id", "")).rpartition("-screw-")
                pocket = patterns.get((group, pid)) if sep and number.isdigit() else None
                if pocket and pocket.get("mate") in pieces:
                    fastened.add(pocket["mate"])
                else:
                    vector = _declared_exit(hw, pt, pieces[pid]["box"], patterns)
                    pocket_exit_pts.append(vector[0] if vector else pt)
            else:
                general_hw_pts.append(pt)
        for pid, info in pieces.items():
            if pid in fastened:
                continue
            box = info["box"]
            if any(_pt_near_aabb(pt, box, reach=2.5, face_tol=2.5) for pt in pocket_exit_pts) or any(
                _pt_near_aabb(pt, box, reach=22.0, face_tol=2.0) for pt in general_hw_pts
            ):
                fastened.add(pid)
        # Panels seated in a neighbour's groove, dado, rabbet or mortise are captured joinery.
        capture_hosts = {
            op.get("piece")
            for op in operations
            if str(op.get("kind") or "").strip().lower() in _CAPTURE_OP_KINDS
            and op.get("piece") in pieces
        }
        for pid, info in pieces.items():
            if pid in fastened:
                continue
            if any(
                host != pid and _interpenetrates(info["box"], pieces[host]["box"])
                for host in capture_hosts
            ):
                fastened.add(pid)
        # Propagate fastening across same-role edge-/face-glued sub-assemblies (e.g. multi-board tops, laminated legs).
        changed = True
        while changed:
            changed = False
            for pid, info in pieces.items():
                if connections or pid in fastened or info["role"] not in _GLUE_GROUP_ROLES:
                    continue
                for other_id in list(fastened):
                    other = pieces[other_id]
                    if other["role"] == info["role"] and _share_glue_face(
                        info["box"], other["box"]
                    ):
                        fastened.add(pid)
                        changed = True
                        break
        unfastened = sorted(pid for pid in pieces if pid not in fastened)
        if unfastened:
            preview = ", ".join(unfastened[:8])
            if len(unfastened) > 8:
                preview += f" (+{len(unfastened) - 8} more)"
            warnings.append(
                finding(
                    "UNFASTENED_WOOD_PART",
                    "joinery",
                    {"pieces": unfastened, "count": len(unfastened)},
                    f"Explicit-frame pieces have no modeled pocket holes, bores, or structural fasteners: {preview}. Add joinery or record how they attach.",
                )
            )

    # 3. DOUBLE_FRONT_HANDLE_BOLT: pull/handle mounted through false front + drawer sub-front (>=30 mm).
    long_bolt_pieces = set()
    for hw in hardware:
        kind = str(hw.get("kind") or "").strip().lower()
        if any(tok in kind for tok in ("bolt", "machine-screw", "1-3-4", "45mm")):
            long_bolt_pieces.add(hw.get("piece"))
    double_fronts = []
    for hw in hardware:
        kind = str(hw.get("kind") or "").strip().lower()
        if not any(tok in kind for tok in ("handle", "pull", "knob")):
            continue
        if any(tok in kind for tok in ("bolt", "screw")):
            continue
        pid = hw.get("piece")
        if pid not in pieces:
            continue
        front = pieces[pid]
        if front["role"] != "drawer-front" and "drawer" not in pid.lower():
            continue
        try:
            hx, hy, hz = float(hw["x_mm"]), float(hw["y_mm"]), float(hw["z_mm"])
        except (KeyError, TypeError, ValueError):
            continue
        fx0, fx1, fy0, fy1, fz0, fz1 = front["box"]
        # Determine mounting thickness axis (thin dimension of front face, usually Y).
        thin_axis = min(range(3), key=lambda i: front["spans"][i])
        front_t = front["spans"][thin_axis]
        other_axes = [i for i in range(3) if i != thin_axis]
        pt = (hx, hy, hz)
        for qid, back in pieces.items():
            if qid == pid or back["role"] != "drawer-box":
                continue
            bbox = back["box"]
            # Check back piece sits flush behind front along thin_axis and covers handle coordinate on other axes.
            gap = max(front["box"][2 * thin_axis] - bbox[2 * thin_axis + 1], bbox[2 * thin_axis] - front["box"][2 * thin_axis + 1])
            if abs(gap) > 2.0:
                continue
            if not all(
                bbox[2 * ax] - 2.0 <= pt[ax] <= bbox[2 * ax + 1] + 2.0
                for ax in other_axes
            ):
                continue
            total_t = front_t + back["spans"][thin_axis]
            if total_t >= 30.0 - 1e-3 and pid not in long_bolt_pieces and qid not in long_bolt_pieces:
                double_fronts.append(
                    {
                        "handle": hw.get("id"),
                        "front": pid,
                        "subfront": qid,
                        "combined_thickness_mm": round(total_t, 2),
                    }
                )
                break
    if double_fronts:
        names = ", ".join(f"{d['front']}+{d['subfront']}" for d in double_fronts[:4])
        warnings.append(
            finding(
                "DOUBLE_FRONT_HANDLE_BOLT",
                "hardware",
                double_fronts,
                f"Drawer pull on double-thickness front ({names}) exceeds standard 1 in pull screws; schedule #8-32 x 1-3/4 in (45 mm) machine screws or counterbore the sub-front.",
            )
        )

    # Collect projected pocket-screw vectors once for checks 4 and 5.
    pocket_screws = []
    for hw in hardware:
        kind = str(hw.get("kind") or "").strip().lower()
        if "pocket" not in kind:
            continue
        pid = hw.get("piece")
        if pid not in pieces:
            continue
        try:
            pt = (float(hw["x_mm"]), float(hw["y_mm"]), float(hw["z_mm"]))
        except (KeyError, TypeError, ValueError):
            continue
        vec = _declared_exit(hw, pt, pieces[pid]["box"], patterns)
        if vec is None:
            continue
        exit_pt, axis, direction = vec
        tip = list(exit_pt)
        tip[axis] += direction * 19.05  # ~3/4 in penetration for a 1-1/4 in pocket screw
        pocket_screws.append(
            {
                "id": hw.get("id"),
                "owner": pid,
                "exit": exit_pt,
                "tip": tuple(tip),
                "axis": axis,
                "direction": direction,
            }
        )

    # 4. SCREW_ON_GLUE_SEAM: pocket screw lands along a glue seam of a laminated receiving assembly.
    seams = _glue_seams(pieces)
    seam_hits = []
    seen_seams = set()
    for sc in pocket_screws:
        exit_pt = sc["exit"]
        axis = sc["axis"]
        for seam in seams:
            if sc["owner"] in seam["pair"] or axis == seam["axis"]:
                continue
            aid, bid = seam["pair"]
            if not (
                _pt_near_aabb(exit_pt, pieces[aid]["box"], reach=2.5, face_tol=2.5)
                or _pt_near_aabb(exit_pt, pieces[bid]["box"], reach=2.5, face_tol=2.5)
            ):
                continue
            s_axis = seam["axis"]
            offset = abs(exit_pt[s_axis] - seam["coord"])
            if offset > 3.0 + 1e-3:
                continue
            other_axis = 3 - axis - s_axis
            if other_axis in seam["bounds"]:
                lo, hi = seam["bounds"][other_axis]
                if not (lo - 2.0 <= exit_pt[other_axis] <= hi + 2.0):
                    continue
            key = (sc["id"], aid, bid)
            if key in seen_seams:
                continue
            seen_seams.add(key)
            seam_hits.append(
                {
                    "screw": sc["id"],
                    "owner": sc["owner"],
                    "receiving_pair": [aid, bid],
                    "seam_axis": "xyz"[s_axis],
                    "offset_mm": round(offset, 2),
                }
            )
    if seam_hits:
        pairs = sorted({f"{h['receiving_pair'][0]}+{h['receiving_pair'][1]}" for h in seam_hits})
        warnings.append(
            finding(
                "SCREW_ON_GLUE_SEAM",
                "joinery",
                seam_hits,
                f"{len(seam_hits)} pocket screw(s) drive near a glue seam ({', '.join(pairs[:4])}); switch to solid stock or shift pocket holes at least 6 mm (1/4 in) off the seam.",
            )
        )

    # 5. POCKET_SCREW_TIP_COLLISION: non-parallel pocket screws from different owners meeting inside one piece.
    tip_collisions = []
    seen_collisions = set()
    for recv_id, recv_info in sorted(pieces.items()):
        incoming = [
            sc
            for sc in pocket_screws
            if sc["owner"] != recv_id
            and _pt_near_aabb(sc["exit"], recv_info["box"], reach=2.5, face_tol=2.5)
        ]
        for i in range(len(incoming)):
            s1 = incoming[i]
            for s2 in incoming[i + 1 :]:
                if s1["owner"] == s2["owner"] or s1["axis"] == s2["axis"]:
                    continue
                dist = _ortho_seg_dist(
                    s1["exit"], s1["tip"], s1["axis"], s2["exit"], s2["tip"], s2["axis"]
                )
                if dist <= 6.0 + 1e-3:
                    pair_key = (recv_id, tuple(sorted((str(s1["id"]), str(s2["id"])))))
                    if pair_key in seen_collisions:
                        continue
                    seen_collisions.add(pair_key)
                    tip_collisions.append(
                        {
                            "receiving": recv_id,
                            "screws": [s1["id"], s2["id"]],
                            "owners": [s1["owner"], s2["owner"]],
                            "min_clearance_mm": round(dist, 2),
                        }
                    )
    if tip_collisions:
        targets = sorted({c["receiving"] for c in tip_collisions})
        warnings.append(
            finding(
                "POCKET_SCREW_TIP_COLLISION",
                "joinery",
                tip_collisions,
                f"{len(tip_collisions)} orthogonal pocket-screw pair(s) pass within 6 mm (1/4 in) inside {', '.join(targets[:4])}; stagger screw heights by at least 13 mm (1/2 in).",
            )
        )

    # 6. TRAPPED_CROSS_GRAIN_PANEL: wide solid shelf/top notched tightly around corner legs with <1.5 mm expansion slack.
    board_ids = {r.get("id") for r in boards if r.get("id")}
    leg_ids = [pid for pid, info in pieces.items() if info["role"] == "leg"]
    panel_roles = ("shelf", "top")
    if leg_ids:
        notches_by_board = {}
        for op in operations:
            if str(op.get("kind") or "").strip().lower() != "notch":
                continue
            pid = op.get("piece")
            if pid not in board_ids or pieces[pid]["role"] not in panel_roles:
                continue
            face = str(op.get("face") or "").strip().lower()
            if face not in ("z+", "z-"):
                continue
            try:
                u0, v0 = float(op["u_mm"]), float(op["v_mm"])
                su, sv = float(op["span_u_mm"]), float(op["span_v_mm"])
            except (KeyError, TypeError, ValueError):
                continue
            notches_by_board.setdefault(pid, []).append((u0, v0, su, sv))
        trapped = []
        for role in panel_roles:
            role_boards = sorted(
                pid for pid in board_ids if pieces[pid]["role"] == role
            )
            if not role_boards:
                continue
            # Build connected groups of same-role boards touching along the cross-grain axis.
            visited = set()
            for start in role_boards:
                if start in visited:
                    continue
                group = [start]
                visited.add(start)
                stack = [start]
                while stack:
                    cur = stack.pop()
                    for cand in role_boards:
                        if cand not in visited and _share_glue_face(
                            pieces[cur]["box"], pieces[cand]["box"], tol=1.0
                        ):
                            visited.add(cand)
                            group.append(cand)
                            stack.append(cand)
                # Determine cross-grain axis from member boards (shorter horizontal dimension).
                ref = pieces[group[0]]
                cg = 1 if ref["spans"][0] >= ref["spans"][1] else 0
                lg = 1 - cg
                cg_lo = min(pieces[pid]["box"][2 * cg] for pid in group)
                cg_hi = max(pieces[pid]["box"][2 * cg + 1] for pid in group)
                cg_span = cg_hi - cg_lo
                if cg_span < 200.0:
                    continue
                cg_mid = (cg_lo + cg_hi) / 2.0
                lo_slacks = []
                hi_slacks = []
                hit_legs = set()
                for pid in group:
                    pbox = pieces[pid]["box"]
                    for u0, v0, su, sv in notches_by_board.get(pid, []):
                        nx0, nx1 = pbox[0] + u0, pbox[0] + u0 + su
                        ny0, ny1 = pbox[2] + v0, pbox[2] + v0 + sv
                        nbox = (nx0, nx1, ny0, ny1, pbox[4], pbox[5])
                        n_span_cg = nbox[2 * cg + 1] - nbox[2 * cg]
                        n_mid_cg = (nbox[2 * cg] + nbox[2 * cg + 1]) / 2.0
                        for lid in leg_ids:
                            lbox = pieces[lid]["box"]
                            if (
                                min(nbox[1], lbox[1]) - max(nbox[0], lbox[0]) <= 1.0
                                or min(nbox[3], lbox[3]) - max(nbox[2], lbox[2]) <= 1.0
                                or min(nbox[5], lbox[5]) - max(nbox[4], lbox[4]) <= 1.0
                            ):
                                continue
                            leg_span_cg = lbox[2 * cg + 1] - lbox[2 * cg]
                            slack = max(0.0, n_span_cg - leg_span_cg)
                            hit_legs.add(lid)
                            if n_mid_cg <= cg_mid:
                                lo_slacks.append(slack)
                            else:
                                hi_slacks.append(slack)
                if not (lo_slacks and hi_slacks):
                    continue
                # Account for any intentional expansion gap between adjacent boards along cg.
                ordered = sorted(group, key=lambda pid: pieces[pid]["box"][2 * cg])
                seam_gap = 0.0
                for a_id, b_id in zip(ordered, ordered[1:]):
                    gap = pieces[b_id]["box"][2 * cg] - pieces[a_id]["box"][2 * cg + 1]
                    if gap > 0.0:
                        seam_gap += gap
                total_clearance = min(lo_slacks) + min(hi_slacks) + seam_gap
                if total_clearance < 1.5 - 1e-3:
                    trapped.append(
                        {
                            "boards": sorted(group),
                            "role": role,
                            "cross_grain_axis": "xyz"[cg],
                            "cross_grain_span_mm": round(cg_span, 2),
                            "clearance_mm": round(total_clearance, 2),
                            "legs": sorted(hit_legs),
                        }
                    )
        if trapped:
            names = ", ".join("+".join(t["boards"]) for t in trapped[:4])
            warnings.append(
                finding(
                    "TRAPPED_CROSS_GRAIN_PANEL",
                    "joinery",
                    trapped,
                    f"Wide solid-wood {names} notched tightly between rigid legs (<1.5 mm / 1/16 in total cross-grain expansion slack); widen corner notches to at least 1.5-3.0 mm (1/16-1/8 in) total clearance or leave seam unglued.",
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
        panels_rows = r.table("panels.csv")
        boards_rows = r.table("cut-list.csv")
        ops_rows = r.table("operations.csv")
        hw_rows = r.table("hardware.csv")
        result["features"] = {
            prefix + "." + row["id"]: {k: v for k, v in row.items() if k != "id"}
            for prefix, rows in [
                ("panel", panels_rows),
                ("board", boards_rows),
                ("op", ops_rows),
                ("hardware", hw_rows),
            ]
            for row in rows
        }
        result["assumptions"] = {
            "geometry": "Stock and operation coordinates in mm. Verify local face orientations.",
            "unresolved": rep["status"],
        }
        targets = rep["checks"].get("requirements", {})
        for gap in targets.get("gaps", []):
            result["features"]["gap." + gap["id"]] = gap
            if "warning" in gap:
                warnings.append(finding("ESTIMATED_WOOD_GAP", gap["id"], gap, gap["warning"]))
        for level in targets.get("levels", []):
            result["features"]["levels." + level["id"]] = level
        if targets:
            metrics["checked_gaps"] = len(targets.get("gaps", []))
            metrics["checked_joints"] = targets.get("joints", 0)
            metrics["checked_cut_rows"] = targets.get("cut_rows", 0)
            metrics["checked_materials"] = targets.get("materials", 0)
        warnings.extend(
            shop_findings(
                "wood",
                d,
                rep.get("status"),
                rep.get("hardware_count"),
                rep.get("operations"),
            )
        )
        warnings.extend(
            wood_dfm_findings(d_norm, panels_rows, boards_rows, ops_rows, hw_rows)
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
