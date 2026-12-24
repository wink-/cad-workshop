"""Join one verified wood build, stock allocation and 3D scene by stable piece ID."""
import base64
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from . import compact, instructions, templates
from ..parts.catalog import require

_NAMES = {
    "handle": "Pull",
    "handle-bolt": "Pull bolt",
    "handle-bolt-8-32-1-3-4": '#8-32 × 1-3/4" pull bolt',
    "clip-screw-6-5-8": '#6 × 5/8" clip screw',
    "slide-screw-8-5-8": '#8 × 5/8" slide screw',
    "pocket-screw-1-1-4": '1-1/4" pocket screw',
    "cabinet-screw-black": "Black cabinet screw • verify length",
    "black-figure-8-clip": "Black figure-8 tabletop clip",
    "black-foot-glide": "Black foot glide",
}
_CUES = {
    "leg": "Align the feet to the floor datum and mark the inside faces before pairing the legs.",
    "apron": "Dry-fit between the legs. Compare the two frame diagonals before fastening.",
    "rail": "Check the rail height and pocket orientation against the adjoining pieces.",
    "case-side": "Square the side to its supports. Keep the slide path clear of fasteners.",
    "case-back": "Dry-fit the back and compare diagonals before closing the case.",
    "shelf": "Test the shelf between its supports. Check notch clearance and movement before fixing.",
    "top": "Check the overhang and fastening layout. Allow for cross-grain movement on solid wood.",
    "drawer-front": "Clamp the face with equal reveals. Verify the pull on the actual hardware and check bolt reach through both layers.",
    "door": "Shim the reveals and check the full swing before fixing the hinges.",
}
_DIRECTIONS = {"fl": "front left", "fr": "front right", "rl": "rear left", "rr": "rear right",
               "bot": "bottom", "fb": "box", "mid": "middle"}


def human(value):
    return " ".join(_DIRECTIONS.get(w, w) for w in re.split(r"[-_ ]+", value)).capitalize()


def hardware_name(kind):
    screw = re.fullmatch(r"wood-screw-no-(\d+)", kind)
    if screw:
        return f"#{screw[1]} wood screw"
    slide = re.fullmatch(r"slide-(\d+)in", kind)
    if slide:
        return slide[1] + '" drawer slide'
    return _NAMES.get(kind, human(kind))


def _sequence(job, data):
    for plate in instructions._groups(job, data):
        parts = list(plate.pieces)
        # Fit a captured panel before the last grooved wall closes the box.
        if any(p.role == "drawer-box" for p in parts):
            walls = {o.piece for o in job.operations if o.kind == "groove"}
            closing = next((p for p in reversed(parts) if p.id in walls), None)
            if closing and any(p.id.endswith("-bottom") for p in parts):
                parts.remove(closing)
                parts.append(closing)
        for p in parts:
            yield plate.title, p


def _cue(p, job):
    if p.role == "rail" and not any(o.piece == p.id and o.kind == "pocket-hole" for o in job.operations):
        return "Check the rail height and the faces that meet the adjoining pieces."
    if p.role.startswith("drawer") and p.role != "drawer-front":
        if p.id.endswith("-bottom") and any(o.kind == "groove" and o.piece.startswith(
                p.id.removesuffix("bottom")) for o in job.operations):
            return "Dry-fit the bottom in the grooves before closing the last side. Check the fit without forcing it."
        return "Measure the actual opening and slide clearance before final sizing. Dry-fit the box and check both diagonals."
    return _CUES.get(p.role, "Match the label to the drawing. Check the mating faces, support and clearances on a dry fit.")


def _scene(raw, job):
    # Read only JSON. Never evaluate model.html or copy its scripting into Studio.
    marker = "const sets="
    require(marker in raw, "Rebuild to update the wood viewer.")
    bodies = json.JSONDecoder().raw_decode(raw.split(marker, 1)[1].lstrip())[0][0]
    ids = {p.id for p in job.pieces}
    owners = {h.id: h.piece for h in job.hardware}
    scene = []
    for body in bodies:
        uid = body.get("id")
        hw = body.get("role") == "hardware"
        owner = owners.get(body.get("cartHardware", {}).get("id", uid)) if hw else uid
        if owner in ids:
            scene.append({k: body[k] for k in ("id","role","points","faces","edges","color","offset")
                          if k in body} | {"owner":owner, "fitting":hw})
    require({s["id"] for s in scene if not s["fitting"]} == ids, "Wood viewer IDs differ from stock.")
    return scene


def _piece_pdfs(guides, folder, title):
    """Keep the portable packet bounded. Never split a shared or mirrored pattern."""
    by_piece = defaultdict(list)
    for guide in guides:
        if guide.ops:
            by_piece[guide.piece.id].append(guide)
    if sum(g.cols * g.rows for group in by_piece.values() for g in group) > 64:
        return {}
    files = {}
    path = Path(folder) / "piece.pdf"
    for uid, faces in by_piece.items():
        templates.draw(path, title, faces)
        templates.verify(path, faces)
        files[uid] = {
            "pages": sum(g.cols * g.rows for g in faces),
            "faces": templates.face_index(faces),
            "overlap_mm": templates.OVERLAP,
            "pdf": base64.b64encode(path.read_bytes()).decode("ascii"),
        }
    return files


def _patterns(rec, job, paper):
    if not job.operations:
        return None
    try:
        guides = templates.layout(job, paper=paper, all_pages=True)
    except ValueError as exc:
        if "Over 1000 pages" not in str(exc):
            raise
        return {"paper":paper, "large":True}
    sheets, index = compact.plan(guides, paper)
    count = len(sheets)+len(index)
    if count > 24:
        return {"paper":paper, "large":True, "pages":count}
    with TemporaryDirectory() as folder:
        path = Path(folder)/"compact.pdf"
        title = f"{rec.folder.name}   /   {rec.directory.name}"
        result = compact.render(path, title, guides, paper)
        return {"paper":paper,"pages":count, "faces":result["faces"],
                "pieces": _piece_pdfs(guides, folder, title),
                "pdf":base64.b64encode(path.read_bytes()).decode("ascii")}


def _stock_name(row):
    label = row["group"]
    match = re.fullmatch(r"(.+) ([\d.]+) x ([\d.]+) mm", label)
    if match and match[1].lower() in ("pine", "spf", "spruce", "fir", "douglas fir", "cedar"):
        a, b = (float(q) / 25.4 for q in match.groups()[1:])
        widths = {.75:1, 1.5:2, 2.5:3, 3.5:4, 5.5:6, 7.25:8, 9.25:10, 11.25:12}
        if round(a,6) in widths and round(b,6) in widths:
            return f"{widths[round(a,6)]}×{widths[round(b,6)]} {match[1]}"
    return label


def _opening(p, pieces):
    """Nearest coplanar neighbors on each edge of an inset front (assembly X/Z)."""
    if p.role != "drawer-front":
        return None
    gaps = []
    for axis in (0, 2):
        before, after = [], []
        for q in pieces:
            if p is q or q.role.startswith("drawer"):
                continue
            if any(min(p.origin[j]+p.size[j], q.origin[j]+q.size[j])
                   - max(p.origin[j], q.origin[j]) <= 1e-5 for j in range(3) if j != axis):
                continue
            left = p.origin[axis] - q.origin[axis] - q.size[axis]
            right = q.origin[axis] - p.origin[axis] - p.size[axis]
            if left >= -1e-5:
                before.append(max(left, 0))
            if right >= -1e-5:
                after.append(max(right, 0))
        if not before or not after:
            return None
        gaps.extend((min(before), min(after)))
    return gaps


def make(rec, model, shop, stock, shopping, cut_report, *, include_pdf=True):
    job = templates.checked_job(rec)
    from .params import normalize
    connections = defaultdict(list)
    for joint in normalize(rec.data).get("screw_joints", []):
        for key in ("piece", "receiver"):
            connections[joint[key]].append(dict(
                piece=joint["piece"], receiver=joint["receiver"], face=joint["face"],
                quantity=len(joint["points_mm"]), length=joint["length_mm"],
                gauge=joint["gauge"], priced="unit_cost" in joint))
    hardware = defaultdict(list)
    ops = defaultdict(list)
    profiles = defaultdict(list)
    for h in job.hardware:
        hardware[h.piece].append(dict(id=h.id, kind=h.kind, at=h.at, name=hardware_name(h.kind),
                                      length=h.length_mm, mate=h.mate, face=h.face, basis=h.basis,
                                      diameter=h.diameter_mm))
    for op in job.operations:
        ops[op.piece].append(asdict(op))
    for profile in job.edge_profiles:
        profiles[profile.piece].append(asdict(profile))
    parts = []
    tools = ["Tape measure", "Square", "Saw", "Clamps"]
    if job.hardware or job.operations:
        tools.append("Drill / driver")
    kinds = {o.kind for o in job.operations}
    if "pocket-hole" in kinds:
        tools.append("Pocket-hole jig")
    if "notch" in kinds:
        tools.append("Jigsaw or handsaw")
    if "groove" in kinds or profiles:
        tools.append("Router or suitable saw setup")
    for group, p in _sequence(job, rec.data):
        hold = p.role.startswith("drawer")
        # Stock lengths always follow the grain/long axis. Boards record the
        # two cross-section axes in assembly order, not width/thickness order.
        stock_size = [p.size[i] for i in p.axes]
        if p.stock == "board":
            stock_size[1:] = sorted(stock_size[1:], reverse=True)
        glue = [r["mate"] for r in job.connections if r["piece"] == p.id and r["kind"] == "glue"]
        cue = _cue(p, job) + (" Check glue joints with " + ", ".join(glue) + "." if glue else "")
        for joint in job.connections:
            if joint["piece"] == p.id and joint.get("quantity_unknown"):
                cue += f' Confirm {joint["kind"]} count and placement into {joint["mate"]}.'
        parts.append(dict(id=p.id, name=human(p.id), role=p.role, group=group,
                          origin=p.origin, size=p.size, stock=stock_size, gaps=_opening(p, job.pieces),
                          material=p.material, grain=p.grain, cue=cue, hold=hold,
                          ops=ops[p.id], profiles=profiles[p.id], hardware=hardware[p.id]))
        if connections[p.id]:
            parts[-1]["connections"] = connections[p.id]
    require(len(parts)==len(job.pieces) and len({p["id"] for p in parts})==len(parts),
            "Assembly sequence does not cover every part.")
    places = defaultdict(list)
    for item in shop:
        places[item["stock"]].append(item)
    boards = [dict(row, label=_stock_name(row), cuts=sorted(places[row["stock"]],key=lambda v:int(v["slot"])))
              for row in stock]
    buys = [dict(r, label=hardware_name(r["group"]) if r["category"]=="hardware" else _stock_name(r))
            for r in shopping]
    if not shopping:
        buys = [dict(category="hardware", group=kind, label=hardware_name(kind), quantity=n,
                     x_mm=length or "", y_mm="") for (kind,length),n in
                Counter((h.kind,h.length_mm) for h in job.hardware).items()]
    imperial = rec.data.get("units") == "in" or rec.data.get("_imperial_clearances")
    supplies = ["Abrasives", "Wood glue where specified", "Finish and applicators"]
    if job.appearance and "paint" in str(job.appearance.get("finish", "")):
        supplies[-1] = "Primer, paint and applicators"
    return dict(name=rec.folder.name, revision=rec.directory.name, digest=rec.digest,
                parts=parts, boards=boards, buys=buys, tools=tools, supplies=supplies,
                units="in" if imperial else "mm", meshes=_scene(model, job) if model else [],
                kerf=cut_report.get("kerf_mm"), cost=cut_report.get("estimated_cost"),
                currency=cut_report.get("currency"), steps=job.steps,
                templates=_patterns(rec, job, "letter" if imperial else "a4") if include_pdf else None)
