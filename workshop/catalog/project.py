"""Read a validated current project and suggest only traceable catalog quantities."""

import csv
import io
from collections import Counter, defaultdict
from math import isclose

from .. import core, cutting
from ..parts.catalog import require
from ..review import records


def _matches(item, dimensions):
    values = item.get("dimensions", {})
    return all(
        key in values and isclose(values[key], value, abs_tol=1e-8, rel_tol=0)
        for key, value in dimensions.items()
    )


def _select(
    items, category, tag, dimensions, grain, warnings, description, *, framing=False
):
    # Only the first tag identifies a specific material or fitting. A generic
    # building has no species, so it uses the explicit timber classification.
    candidates = [
        uid
        for uid, item in items.items()
        if item["category"] == category
        and (
            tag in item.get("tags", [])
            if framing
            else item.get("tags", [])[:1] == [tag]
        )
        and (not grain or item.get("grain", False))
        and _matches(item, dimensions)
    ]
    if len(candidates) == 1:
        return candidates[0]
    issue = "No exact catalog match" if not candidates else "Ambiguous catalog match"
    warnings.append(f"{issue} for {description}. Omitted from demand.")
    return None


def _stock(rec, items, warnings):
    # This reruns the layout with its original overrides and compares every file.
    path, report = cutting.validate(rec.folder)
    require(
        report["revision"] == rec.directory.name
        and report["record_sha256"] == rec.digest,
        "Different CAD revision in the cut plan. Run cad cut again.",
    )

    def table(name):
        data = records.regular(path / name).read_bytes()
        require(
            records.sha(data) == report["sha256"][name],
            f"Cut plan changed while reading {name}",
        )
        return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))

    pieces = {
        row["id"]: row
        for filename in ("panels.csv", "cut-list.csv")
        if filename in rec.files
        for row in rec.table(filename)
    }
    by_stock = defaultdict(list)
    for row in table("shop.csv"):
        by_stock[row["stock"]].append(pieces.pop(row["id"]))
    require(not pieces, "Missing scheduled pieces")
    batches = defaultdict(list)
    for row in table("stock.csv"):
        label = row["stock"]
        group = by_stock.pop(label)
        part = group[0]
        sheet = row["unit"] == "m2"
        length = float(row["x_mm"])
        if sheet:
            width, thickness = float(row["y_mm"]), float(part["thickness_mm"])
        else:
            # A board's narrow and wide dimensions can trade places in assembly.
            thickness, width = sorted((float(part["face_mm"]), float(part["depth_mm"])))
        grain = sheet and any(p["grain"] != "none" for p in group)
        material = "timber" if rec.kind == "building" else part["material"]
        batches[sheet, material, length, width, thickness].append(
            (label, len(group), grain)
        )
    require(not by_stock, "Missing stock assignments")

    for (sheet, material, length, width, thickness), batch in sorted(batches.items()):
        grain = any(entry[2] for entry in batch)
        quantity = len(batch)
        n = sum(entry[1] for entry in batch)
        dims = {"length_mm": length, "width_mm": width, "thickness_mm": thickness}
        size = f"{length:g} × {width:g} × {thickness:g} mm"
        stock_type = "sheet" if sheet else "board"
        description = f"{quantity} {material} {stock_type}{'s' if quantity != 1 else ''} at {size} for {n} piece{'s' if n != 1 else ''}"
        if grain:
            description += " with grain along the length"
        uid = _select(
            items,
            "sheet" if sheet else "lumber",
            material,
            dims,
            grain,
            warnings,
            description,
            framing=rec.kind == "building",
        )
        if uid:
            labels = ", ".join(entry[0] for entry in batch[:6])
            if len(batch) > 6:
                labels += f" and {len(batch) - 6} more"
            yield {
                "id": uid,
                "quantity": quantity,
                "length_mm": length,
                **({"width_mm": width, "grain": grain} if sheet else {}),
                "reason": f"{description} in stock.csv ({labels}).",
            }
    warnings.append(
        f"{path.name} includes {report['kerf_mm']:g} mm kerf and {report['trim_mm']:g} mm trim per edge or end. Full stock counts assume sound material and may exceed the minimum."
    )
    if rec.kind == "building":
        warnings.append(
            "Concept framing only. Generic timber matches by section and length, including rafter allowances. Verify species, grade, connections and loads. Sheet areas, fasteners, foundations and the separate waste factor are excluded."
        )


def _wood_dimensions(rec, kind, fittings, hw, length, data=None):
    """Resolve variable interfaces from the design and the checked machining table."""
    if data is None:
        data = rec.data
        if rec.kind == "wood":
            from ..wood import params

            data = params.normalize(data)
    elif rec.kind == "wood" and data is rec.data:
        from ..wood import params

        data = params.normalize(data)
    if rec.kind == "cabinet":
        cfg = data["drilling"]
        if kind == "case-screw":
            return {"clearance_mm": cfg["screw_clearance_mm"]}
        if kind == "shelf-pin":
            return {
                "pin_diameter_mm": cfg["pin_diameter_mm"],
                "pin_depth_mm": cfg["pin_depth_mm"],
                "pin_drop_mm": cfg["pin_drop_mm"],
            }
        return None
    if kind.startswith("dowel-") and data["family"] == "dowel":
        return {
            "diameter_mm": data["dowel_diameter_mm"],
            "length_mm": data["dowel_length_mm"],
        }
    if kind == "slide":
        # A legacy schedule has no length column. An empty cell is unsized.
        if length is None:
            length = hw["slide_length_mm"]
        if not length or isinstance(length, list):
            return None
        return {
            "length_mm": float(length),
            "slide_clearance_mm": hw["slide_clearance_mm"],
        }
    if kind == "handle":
        return {"pull_centers_mm": hw["pull_centers_mm"]}
    ops = rec.table("operations.csv")
    if kind in ("case-screw", "top-screw"):
        holes = {
            f["id"].removesuffix("-screw") + "-clear"
            for f in fittings
            if f["kind"] == kind
        }
        values = {float(op["diameter_mm"]) for op in ops if op["id"] in holes}
        if len(values) == 1:
            return {"clearance_mm": values.pop()}
    if kind in ("hinge", "shelf-pin"):
        op_kind, prefix = (
            ("hinge-cup", "cup") if kind == "hinge" else ("pin-hole", "pin")
        )
        bores = {
            (float(op["diameter_mm"]), float(op["depth_mm"]))
            for op in ops
            if op["kind"] == op_kind
        }
        if len(bores) == 1:
            diameter, depth = bores.pop()
            dims = {prefix + "_diameter_mm": diameter, prefix + "_depth_mm": depth}
            if kind == "shelf-pin":
                dims["pin_pitch_mm"] = hw["pin_pitch_mm"]
            return dims
    return None


def _fittings(rec, items, warnings):
    fittings = rec.table("hardware.csv")
    norm = None
    if rec.kind == "wood":
        from ..wood import params
        from ..wood.furniture import FITTINGS

        norm = params.normalize(rec.data)
        hw = FITTINGS | norm.get("hardware", {})
        counts = Counter((row["kind"], row.get("length_mm")) for row in fittings)
    else:
        hw = {}
        counts = Counter()
        for row in fittings:
            if row["unit"] == "each":
                counts[row["item"], None] += int(row["quantity"])
            else:
                warnings.append(
                    f"Specify {row['item']} separately ({row['quantity']} {row['unit']} in hardware.csv)."
                )
    for (kind, length), quantity in sorted(counts.items()):
        dimensions = _wood_dimensions(rec, kind, fittings, hw, length, data=norm)
        if not dimensions:
            warnings.append(
                f"Omitted {quantity} {kind} fittings with unverified dimensions."
            )
            continue
        details = ", ".join(f"{key}={value:g}" for key, value in dimensions.items())
        description = f"{quantity} {kind} fittings ({details})"
        uid = _select(items, "cabinet", kind, dimensions, False, warnings, description)
        if uid:
            yield {
                "id": uid,
                "quantity": quantity,
                "reason": f"hardware.csv lists {description}.",
            }
    warnings.append(
        "Fittings are individual schedule counts, including each slide side. Confirm supplier pack sizes, length, mounting pattern, joint fit, load rating and anchorage. Unscheduled supplies are excluded."
    )


def _fasteners(rec, nominal, items, warnings):
    rows = rec.table("bores.csv")
    require(
        len(rows)
        == len(nominal.holes)
        == rec.report["checks"]["step"]["verified_bores"],
        "Bore schedule differs from the verified STEP",
    )
    uid = nominal.hardware.id
    count = 0
    for i, (row, hole) in enumerate(zip(rows, nominal.holes, strict=True), 1):
        require(
            row["id"] == str(i)
            and row["purpose"] == hole.role
            and float(row["target_mm"]) == hole.diameter
            and float(row["x_mm"]) == round(hole.x, 6)
            and float(row["y_mm"]) == round(hole.y, 6),
            "Bore row differs from the validated design",
        )
        if hole.role == "fastener":
            require(row["hardware"] == uid, "Mismatched hardware ID in bores.csv")
            count += 1
    warnings.append(
        "Mating suggestions only. Confirm which bores are populated, hardware length, thread, grip, head clearance and physical fit. Nuts, washers and print material are excluded."
    )
    if not count:
        warnings.append(
            "No fastener bores. Center and gauge holes do not require mating items."
        )
    elif (
        uid not in items
        or items[uid]["category"] != "fastener"
        or not _matches(
            items[uid],
            {
                "shank_mm": nominal.hardware.shank_mm,
                "pitch_mm": nominal.hardware.pitch_mm,
            },
        )
    ):
        warnings.append(
            f"Missing matching {uid} reference in the catalog. Omitted {count} potential fasteners."
        )
    else:
        yield {
            "id": uid,
            "quantity": count,
            "reason": f"Suggested one {uid} per fastener bore for {count} verified positions in bores.csv.",
        }


def demand(name: str, items: dict[str, dict]) -> dict:
    """Count checked purchase blanks or mating suggestions without changing a project."""
    return demand_for(records.project(name), items)


def demand_for(folder, items):
    """Also support a checked folder inside an isolated application demo."""
    name = folder.name
    kind = records.kind_of(folder)
    require(
        kind in ("wood", "cabinet", "building", "part"),
        "Catalog plans support wood, cabinet, building and part projects.",
    )
    rec = records.read(folder)
    validated = core.workflow(kind).validate(folder)
    dest, report = validated[:2]
    require(
        rec.kind == kind and rec.directory == dest and rec.report == report,
        "CAD revision changed during validation. Run the catalog plan again.",
    )
    warnings = []
    if kind == "part":
        _, _, _, nominal, _ = validated
        lines = list(_fasteners(rec, nominal, items, warnings))
    else:
        lines = list(_stock(rec, items, warnings))
        if kind != "building":
            lines.extend(_fittings(rec, items, warnings))
    require(
        records.read(folder).identity() == rec.identity(),
        "CAD project changed while counting demand",
    )
    return {
        "project": name,
        "revision": dest.name,
        "kind": kind,
        "lines": lines,
        "warnings": warnings,
    }
