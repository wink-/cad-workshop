"""Canonical schema, category rubrics, URL canonicalization, and intake validation."""

import math
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SCHEMA_VERSION = 1

VERIFICATIONS = ("bookmark", "datasheet", "measured")

CATEGORIES = (
    "caster",
    "hinge",
    "latch",
    "clamp",
    "slide",
    "actuator",
    "bracket",
    "fastener",
    "bearing",
    "washer",
    "extrusion",
    "motor",
    "servo",
    "electronics",
    "plumbing",
    "electrical",
    "hardware",
)

MOUNT_KINDS = (
    "4_bolt_rect",
    "2_bolt_inline",
    "bolt_circle",
    "two_part_seam",
    "cup_hinge",
    "threaded_stem",
    "panel_cutout_rect",
    "panel_cutout_round",
    "clevis_pin",
    "t_slot",
    "fastener",
    "clamp",
    "adhesive",
    "other",
)

SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
ASIN_RE = re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?]|$)", re.IGNORECASE)
YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")

_TRACKING_EXACT = {
    "srsltid",
    "adp",
    "fbclid",
    "gclid",
    "dclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_",
    "qid",
    "sr",
    "sprefix",
    "crid",
    "dib",
    "dib_tag",
    "keywords",
    "psc",
    "th",
    "tag",
    "linkcode",
    "camp",
    "creative",
    "creativeasin",
    "ie",
    "hvadid",
    "hvpos",
    "hvnetw",
    "hvrand",
    "hvpone",
    "hvptwo",
    "hvqmt",
    "hvdev",
    "hvdvcmdl",
    "hvlocint",
    "hvlocphy",
    "hvtargid",
    "pd_rd_i",
    "pd_rd_r",
    "pd_rd_w",
    "pd_rd_wg",
    "pf_rd_i",
    "pf_rd_p",
    "pf_rd_r",
    "pf_rd_s",
    "pf_rd_t",
    "pf_rd_w",
    "content-id",
    "_encoding",
}

RUBRICS = {
    "caster": {
        "description": "Swivel, rigid, or leveling casters supporting rolling/leveled loads.",
        "mount_kinds": ("4_bolt_rect", "2_bolt_inline", "bolt_circle", "threaded_stem"),
        "default_datum": "Origin at top-plate center, Z=0 on mounting face, wheel extends -Z",
        "cad_required_any_of": (
            ("wheel_diameter_mm",),
            ("height_rolling_mm", "mounted_height_mm"),
        ),
        "cad_recommended_dims": (
            "swivel_radius_mm",
            "plate_length_mm",
            "plate_width_mm",
            "hole_spacing_x_mm",
            "hole_spacing_y_mm",
            "hole_diameter_mm",
        ),
        "canonical_properties": {
            "load_rating_per_unit_kg": "Single-caster rated load capacity in kg (never pack total).",
            "pack_quantity": "Number of casters included in the reference listing.",
            "swivel_deg": "Swivel rotation range in degrees (360 for full swivel).",
            "brake_type": "Lock mechanism (e.g. total-lock, wheel-brake, leveling-foot, none).",
            "wheel_material": "Tread/wheel material (e.g. nylon, polyurethane, rubber).",
        },
    },
    "hinge": {
        "description": "Concealed cabinet cup hinges, butt hinges, continuous hinges, and pivots.",
        "mount_kinds": ("cup_hinge", "4_bolt_rect", "2_bolt_inline", "other"),
        "default_datum": "Origin at cup bore center on door back face, Z=0 at door surface",
        "cad_required_any_of": (
            ("cup_diameter_mm", "leaf_length_mm", "overall_length_mm"),
        ),
        "cad_recommended_dims": (
            "cup_depth_mm",
            "boring_distance_mm",
            "overlay_mm",
            "screw_centers_mm",
        ),
        "canonical_properties": {
            "opening_angle_deg": "Maximum door opening angle in degrees.",
            "soft_close": "Boolean indicating integrated soft-close damping.",
            "mount_context": "Cabinet style (face-frame, frameless, surface, flush).",
            "load_rating_per_unit_kg": "Rated mass capacity per hinge if published.",
        },
    },
    "latch": {
        "description": "Toggle, draw, compression, rotary, and magnetic latches spanning a seam.",
        "mount_kinds": ("two_part_seam", "panel_cutout_rect", "panel_cutout_round", "4_bolt_rect", "2_bolt_inline"),
        "default_datum": "Origin at latch base centerline on seam, Z=0 at mounting surface",
        "cad_required_any_of": (
            ("overall_length_mm", "body_length_mm"),
        ),
        "cad_recommended_dims": (
            "base_hole_spacing_mm",
            "catch_hole_spacing_mm",
            "hole_diameter_mm",
            "reach_min_mm",
            "reach_max_mm",
            "overall_width_mm",
            "overall_height_mm",
        ),
        "canonical_properties": {
            "holding_force_kg": "Rated holding capacity per latch in kg.",
            "holding_force_n": "Rated holding force per latch in Newtons.",
            "latch_style": "Mechanism style (toggle-pull, compression, cam, slam, magnetic).",
            "adjustable_reach": "Boolean indicating threaded/adjustable hook or striker.",
        },
    },
    "clamp": {
        "description": "Hold-down, vertical/horizontal toggle, and T-track fixture clamps.",
        "mount_kinds": ("4_bolt_rect", "2_bolt_inline", "t_slot", "clamp", "other"),
        "default_datum": "Origin at baseplate mounting center, Z=0 on fixture deck",
        "cad_required_any_of": (
            ("overall_length_mm", "arm_length_mm"),
        ),
        "cad_recommended_dims": (
            "hole_spacing_x_mm",
            "hole_spacing_y_mm",
            "hole_diameter_mm",
            "clamping_height_mm",
        ),
        "canonical_properties": {
            "holding_force_kg": "Rated holding capacity per clamp in kg.",
            "handle_swing_deg": "Handle travel angle between open and clamped states.",
        },
    },
    "slide": {
        "description": "Drawer slides, telescopic rails, and linear bearing guides.",
        "mount_kinds": ("2_bolt_inline", "4_bolt_rect", "other"),
        "default_datum": "Origin at front cabinet-member end, Z=0 on outer mounting plane",
        "cad_required_any_of": (
            ("closed_length_mm", "length_mm"),
            ("travel_mm", "extension_mm"),
        ),
        "cad_recommended_dims": (
            "section_height_mm",
            "section_thickness_mm",
            "side_clearance_mm",
        ),
        "canonical_properties": {
            "load_rating_per_pair_kg": "Rated dynamic load per pair in kg.",
            "load_rating_per_unit_kg": "Rated load per single rail in kg.",
            "extension_type": "full-extension, over-travel, or three-quarter.",
            "locking": "Boolean indicating lock-in / lock-out detents.",
        },
    },
    "actuator": {
        "description": "Electric linear actuators, gas struts, lead-screw stages, and solenoids.",
        "mount_kinds": ("clevis_pin", "4_bolt_rect", "2_bolt_inline", "threaded_stem"),
        "default_datum": "Origin at rear clevis/mount center, +X along extension axis",
        "cad_required_any_of": (
            ("retracted_length_mm",),
            ("stroke_mm",),
        ),
        "cad_recommended_dims": (
            "extended_length_mm",
            "body_width_mm",
            "body_diameter_mm",
            "clevis_pin_diameter_mm",
        ),
        "canonical_properties": {
            "force_n": "Dynamic push/pull force per unit in Newtons.",
            "speed_mm_s": "No-load travel speed in mm/s.",
            "voltage_v": "Nominal operating voltage in Volts.",
            "ip_rating": "Ingress protection rating string (e.g. IP65).",
        },
    },
    "bracket": {
        "description": "Folding shelf brackets, gussets, corner braces, and structural mounts.",
        "mount_kinds": ("2_bolt_inline", "4_bolt_rect", "t_slot", "other"),
        "default_datum": "Origin at inner corner intersection of mounting legs",
        "cad_required_any_of": (
            ("arm_length_mm", "leg_length_mm"),
        ),
        "cad_recommended_dims": (
            "wall_leg_mm",
            "bracket_width_mm",
            "folded_projection_mm",
            "hole_diameter_mm",
        ),
        "canonical_properties": {
            "load_rating_per_pair_kg": "Rated load per pair in kg.",
            "load_rating_per_unit_kg": "Rated load per bracket in kg.",
            "lock_angle_deg": "Locked operating angle in degrees.",
        },
    },
    "fastener": {
        "description": "Screws, bolts, threaded inserts, pocket screws, and captive hardware.",
        "mount_kinds": ("fastener", "threaded_stem", "panel_cutout_round", "t_slot"),
        "default_datum": "Origin at under-head bearing face on shank axis, shank extends -Z",
        "cad_required_any_of": (
            ("length_mm",),
        ),
        "cad_recommended_dims": (
            "shank_diameter_mm",
            "head_diameter_mm",
            "pilot_hole_mm",
            "for_stock_thickness_mm",
        ),
        "canonical_properties": {
            "thread": "Thread style or pitch (e.g. coarse, fine, M6x1.0, #8).",
            "drive": "Drive recess (e.g. square-2, hex-4mm, torx-t25).",
            "head_style": "Head geometry (e.g. maxi-loc, socket-cap, pan, countersunk).",
            "environment": "Intended exposure (indoor, outdoor, marine).",
            "pack_quantity": "Count of fasteners in the reference pack.",
        },
    },
    "default": {
        "description": "General mechanical, electrical, or shop hardware reference.",
        "mount_kinds": MOUNT_KINDS,
        "default_datum": "Record explicit coordinate origin and mounting face in mount.datum",
        "cad_required_any_of": (),
        "cad_recommended_dims": (),
        "canonical_properties": {
            "load_rating_per_unit_kg": "Rated load per single unit in kg.",
            "pack_quantity": "Count of units per pack in the reference listing.",
        },
    },
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_text(value, key, limit=500, *, min_len=1):
    require(
        isinstance(value, str)
        and len(value) >= min_len
        and len(value) <= limit
        and value.strip() == value
        and value.isprintable(),
        f"Expected printable {key} ({min_len} to {limit} characters)",
    )
    return value


def check_slug(value, key="id"):
    check_text(value, key, 64)
    require(
        SLUG_RE.fullmatch(value) is not None,
        f"Use lowercase letters, digits, and internal hyphens for {key}: {value!r}",
    )
    return value


def check_number(value, key, *, positive=True, high=1e15):
    require(
        type(value) in (int, float)
        and math.isfinite(value)
        and (value > 0 if positive else value >= 0)
        and value <= high,
        f"Invalid numeric value for {key}: {value!r}",
    )
    return float(value) if isinstance(value, float) else value


def check_string_list(value, key, *, max_items=40, item_limit=160):
    require(isinstance(value, list) and len(value) <= max_items, f"Invalid {key} list")
    return [check_text(v, f"{key} item", item_limit) for v in value]


def canonicalize_url(url: str) -> str:
    """Validate and strip tracking/playlist clutter from HTTP(S) URLs."""
    check_text(url, "url", 1000)
    require(not any(ch.isspace() for ch in url), f"URL cannot contain whitespace: {url!r}")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    require(scheme in ("http", "https"), f"Only http/https URLs are allowed: {url!r}")
    require(bool(parts.netloc), f"URL missing host: {url!r}")
    host = parts.netloc.lower()

    # Normalize YouTube watch / short links, preserving optional timestamp `t`.
    if host in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"):
        video_id = None
        query_pairs = parse_qsl(parts.query, keep_blank_values=False)
        qmap = dict(query_pairs)
        if host == "youtu.be":
            seg = parts.path.strip("/").split("/")[0] if parts.path.strip("/") else ""
            if YOUTUBE_ID_RE.fullmatch(seg):
                video_id = seg
        elif parts.path == "/watch" and "v" in qmap:
            if YOUTUBE_ID_RE.fullmatch(qmap["v"]):
                video_id = qmap["v"]
        elif parts.path.startswith("/shorts/") or parts.path.startswith("/embed/"):
            seg = parts.path.strip("/").split("/")[1] if len(parts.path.strip("/").split("/")) > 1 else ""
            if YOUTUBE_ID_RE.fullmatch(seg):
                video_id = seg
        if video_id:
            kept = [("t", qmap["t"])] if "t" in qmap and qmap["t"] else []
            return urlunsplit(("https", "youtu.be", f"/{video_id}", urlencode(kept), ""))

    # Normalize Amazon product links to canonical /dp/<ASIN>.
    if "amazon." in host:
        match = ASIN_RE.search(parts.path)
        if match:
            asin = match.group(1).upper()
            clean_host = host if host.startswith("www.") else f"www.{host}"
            return urlunsplit(("https", clean_host, f"/dp/{asin}", "", ""))

    # Strip known tracking parameters while preserving meaningful query args.
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_EXACT and not k.lower().startswith("utm_")
    ]
    path = parts.path or ""
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return urlunsplit((scheme, host, path, urlencode(kept_params), ""))


def extract_asin(url: str) -> str | None:
    parts = urlsplit(url)
    if "amazon." not in parts.netloc.lower():
        return None
    match = ASIN_RE.search(parts.path)
    return match.group(1).upper() if match else None


def rubric_for(category: str) -> dict:
    return RUBRICS.get(category, RUBRICS["default"])


def _validate_mount(mount: dict) -> dict:
    require(isinstance(mount, dict), "mount must be a table")
    allowed = {"kind", "datum", "fastener", "included_hardware", "notes"}
    out = {}
    require("kind" in mount, "mount.kind is required")
    kind = check_text(mount["kind"], "mount.kind", 48)
    require(kind in MOUNT_KINDS, f"Unknown mount.kind {kind!r}")
    out["kind"] = kind
    for key, value in mount.items():
        if key == "kind":
            continue
        if key in allowed:
            out[key] = check_text(value, f"mount.{key}", 300)
        elif KEY_RE.fullmatch(key) and key.endswith("_mm"):
            out[key] = check_number(value, f"mount.{key}")
        else:
            raise ValueError(f"Unsupported mount field {key!r} (metric fields must end in _mm)")
    return out


def _validate_links(links: dict) -> dict:
    require(isinstance(links, dict), "links must be a table")
    allowed = {"product", "datasheet", "cad", "inspiration", "reference"}
    unknown = set(links) - allowed
    require(not unknown, "Unknown links fields: " + ", ".join(sorted(unknown)))
    out = {}
    for key in ("product", "datasheet", "cad", "reference"):
        if key in links:
            urls = links[key]
            require(isinstance(urls, list) and len(urls) <= 20, f"Invalid links.{key}")
            seen = set()
            cleaned = []
            for raw in urls:
                canon = canonicalize_url(raw)
                if canon not in seen:
                    seen.add(canon)
                    cleaned.append(canon)
            out[key] = cleaned
    if "inspiration" in links:
        entries = links["inspiration"]
        require(isinstance(entries, list) and len(entries) <= 20, "Invalid links.inspiration")
        cleaned = []
        for entry in entries:
            if isinstance(entry, str):
                cleaned.append({"url": canonicalize_url(entry)})
            elif isinstance(entry, dict):
                unknown_e = set(entry) - {"url", "timestamp", "note", "creator", "title"}
                require(not unknown_e, "Unknown inspiration fields: " + ", ".join(sorted(unknown_e)))
                require("url" in entry, "inspiration entry requires url")
                rec = {"url": canonicalize_url(entry["url"])}
                if "timestamp" in entry:
                    rec["timestamp"] = check_text(entry["timestamp"], "inspiration.timestamp", 24)
                if "note" in entry:
                    rec["note"] = check_text(entry["note"], "inspiration.note", 240)
                if "creator" in entry:
                    rec["creator"] = check_text(entry["creator"], "inspiration.creator", 120)
                if "title" in entry:
                    rec["title"] = check_text(entry["title"], "inspiration.title", 200)
                cleaned.append(rec)
            else:
                raise ValueError("Invalid inspiration entry")
        out["inspiration"] = cleaned
    return out


def _validate_listings(listings: list) -> list[dict]:
    require(isinstance(listings, list) and len(listings) <= 25, "Invalid listings array")
    out = []
    seen_urls = set()
    for entry in listings:
        require(isinstance(entry, dict), "Each listing must be a table")
        unknown = set(entry) - {"retailer", "url", "sku", "pack_quantity", "unit_note"}
        require(not unknown, "Unknown listing fields: " + ", ".join(sorted(unknown)))
        require("retailer" in entry and "url" in entry, "Listing requires retailer and url")
        url = canonicalize_url(entry["url"])
        require(url not in seen_urls, f"Duplicate listing URL: {url}")
        seen_urls.add(url)
        rec = {
            "retailer": check_text(entry["retailer"], "listing.retailer", 80),
            "url": url,
        }
        if "sku" in entry:
            rec["sku"] = check_text(entry["sku"], "listing.sku", 120)
        if "pack_quantity" in entry:
            qty = entry["pack_quantity"]
            require(type(qty) is int and 0 < qty <= 100_000, "Invalid listing.pack_quantity")
            rec["pack_quantity"] = qty
        if "unit_note" in entry:
            rec["unit_note"] = check_text(entry["unit_note"], "listing.unit_note", 160)
        out.append(rec)
    return out


def _validate_dims(table: dict) -> dict:
    require(isinstance(table, dict) and len(table) <= 60, "dimensions must be a table")
    out = {}
    for key, val in table.items():
        require(
            KEY_RE.fullmatch(key) and key.endswith("_mm"),
            f"Dimension key must be snake_case ending in _mm: {key!r}",
        )
        out[key] = check_number(val, f"dimensions.{key}")
    return out


def _validate_props(table: dict) -> dict:
    require(isinstance(table, dict) and len(table) <= 60, "properties must be a table")
    out = {}
    for key, val in table.items():
        require(KEY_RE.fullmatch(key), f"Invalid property key: {key!r}")
        if type(val) is bool:
            out[key] = val
        elif type(val) in (int, float):
            require(math.isfinite(val), f"Non-finite property {key}")
            out[key] = val
        elif isinstance(val, str):
            out[key] = check_text(val, f"properties.{key}", 120)
        else:
            raise ValueError(f"Unsupported property value type for {key!r}")
    return out


def _has_any_source_url(item: dict) -> bool:
    links = item.get("links", {})
    if any(links.get(k) for k in ("product", "datasheet", "cad", "inspiration", "reference")):
        return True
    return bool(item.get("listings"))


def _has_verified_source(item: dict) -> bool:
    if item.get("evidence"):
        return True
    links = item.get("links", {})
    if any(links.get(k) for k in ("datasheet", "product", "cad", "reference")):
        return True
    return bool(item.get("listings"))


def validate_hardware(row: dict) -> dict:
    """Validate and normalize a hardware arsenal record."""
    require(isinstance(row, dict), "Expected a hardware record table")
    required = {"id", "name", "category", "verification", "solves"}
    optional = {
        "manufacturer",
        "model",
        "series",
        "variant_axis",
        "variant_value",
        "tags",
        "requires",
        "best_for",
        "not_for",
        "dimensions",
        "properties",
        "mount",
        "missing_for_cad",
        "caveats",
        "links",
        "listings",
        "evidence",
        "notes",
        "relates_to",
    }
    unknown = set(row) - required - optional
    missing = required - set(row)
    require(not missing, "Missing required fields: " + ", ".join(sorted(missing)))
    require(not unknown, "Unknown fields: " + ", ".join(sorted(unknown)))

    item = {
        "id": check_slug(row["id"], "id"),
        "name": check_text(row["name"], "name", 180),
        "category": check_text(row["category"], "category", 48),
        "verification": check_text(row["verification"], "verification", 24),
        "solves": check_text(row["solves"], "solves", 300, min_len=10),
    }
    require(item["category"] in CATEGORIES, f"Unknown category {item['category']!r}")
    require(
        item["verification"] in VERIFICATIONS,
        f"Unknown verification {item['verification']!r}",
    )

    for key, limit in (
        ("manufacturer", 100),
        ("model", 100),
        ("series", 100),
        ("variant_axis", 64),
        ("variant_value", 64),
        ("notes", 1000),
    ):
        if key in row:
            item[key] = check_text(row[key], key, limit)

    for key, max_items, item_limit in (
        ("tags", 40, 64),
        ("requires", 20, 120),
        ("best_for", 20, 120),
        ("not_for", 20, 120),
        ("missing_for_cad", 30, 80),
        ("caveats", 20, 280),
        ("evidence", 20, 300),
        ("relates_to", 15, 64),
    ):
        item[key] = check_string_list(
            row.get(key, []), key, max_items=max_items, item_limit=item_limit
        )
    for rel_id in item["relates_to"]:
        check_text(rel_id, "relates_to", 64)

    item["dimensions"] = _validate_dims(row.get("dimensions", {}))
    item["properties"] = _validate_props(row.get("properties", {}))
    if "mount" in row:
        item["mount"] = _validate_mount(row["mount"])
    item["links"] = _validate_links(row.get("links", {})) if "links" in row else {}
    item["listings"] = (
        _validate_listings(row["listings"]) if "listings" in row else []
    )

    require(
        _has_any_source_url(item) or bool(item["dimensions"]),
        "Hardware record must include at least one source URL/listing or verified dimensions",
    )

    # Enforce category CAD rubric for datasheet/measured items.
    if item["verification"] in ("datasheet", "measured"):
        rubric = rubric_for(item["category"])
        present_dims = set(item["dimensions"])
        if "mount" in item:
            present_dims |= {k for k in item["mount"] if k.endswith("_mm")}
        for group in rubric["cad_required_any_of"]:
            if not (present_dims & set(group)):
                opts = " or ".join(group)
                raise ValueError(
                    f"Verification {item['verification']!r} for {item['category']} requires {opts} "
                    f"(or save as verification='bookmark' until measured)"
                )
        if item["verification"] == "datasheet":
            require(
                _has_verified_source(item),
                "Verification 'datasheet' requires at least one evidence entry or product/datasheet URL",
            )
    return item


def validate_pattern(row: dict) -> dict:
    """Validate and normalize a design pattern / workshop technique record."""
    require(isinstance(row, dict), "Expected a pattern record table")
    required = {"id", "name", "solves", "mechanism", "summary"}
    optional = {
        "tags",
        "uses",
        "requires",
        "best_for",
        "not_for",
        "caveats",
        "links",
        "notes",
    }
    unknown = set(row) - required - optional
    missing = required - set(row)
    require(not missing, "Missing required pattern fields: " + ", ".join(sorted(missing)))
    require(not unknown, "Unknown pattern fields: " + ", ".join(sorted(unknown)))

    pattern = {
        "id": check_slug(row["id"], "id"),
        "name": check_text(row["name"], "name", 180),
        "solves": check_text(row["solves"], "solves", 300, min_len=10),
        "mechanism": check_text(row["mechanism"], "mechanism", 120),
        "summary": check_text(row["summary"], "summary", 1000, min_len=10),
        "tags": check_string_list(row.get("tags", []), "tags", max_items=40, item_limit=64),
        "uses": [check_slug(u, "uses") for u in row.get("uses", [])],
        "requires": check_string_list(row.get("requires", []), "requires", max_items=20, item_limit=120),
        "best_for": check_string_list(row.get("best_for", []), "best_for", max_items=20, item_limit=120),
        "not_for": check_string_list(row.get("not_for", []), "not_for", max_items=20, item_limit=120),
        "caveats": check_string_list(row.get("caveats", []), "caveats", max_items=20, item_limit=280),
        "links": _validate_links(row.get("links", {})) if "links" in row else {},
    }
    if "notes" in row:
        pattern["notes"] = check_text(row["notes"], "notes", 1000)
    require(
        bool(pattern["uses"]) or _has_any_source_url(pattern),
        "Pattern record must link at least one inspiration/reference URL or hardware ID in uses",
    )
    return pattern


def check_warnings(item: dict) -> list[str]:
    """Return non-blocking quality warnings for a validated hardware record."""
    warnings = []
    props = item.get("properties", {})
    suspicious_total_keys = {"total_load_kg", "pack_total_load_kg", "set_load_kg"}
    if (suspicious_total_keys & set(props)) and "load_rating_per_unit_kg" not in props:
        warnings.append(
            "Pack/total load rating detected without load_rating_per_unit_kg; normalize ratings to 1 unit."
        )
    rubric = rubric_for(item["category"])
    present_dims = set(item.get("dimensions", {}))
    if "mount" in item:
        present_dims |= {k for k in item["mount"] if k.endswith("_mm")}
    missing_set = set(item.get("missing_for_cad", []))
    unlisted_rec = [
        k for k in rubric["cad_recommended_dims"] if k not in present_dims and k not in missing_set
    ]
    if unlisted_rec:
        warnings.append(
            "Recommended CAD dimensions not recorded in dimensions/mount or missing_for_cad: "
            + ", ".join(unlisted_rec)
        )
    if item["verification"] == "bookmark":
        needed = [" or ".join(g) for g in rubric["cad_required_any_of"]]
        suffix = f" ({'; '.join(needed)})" if needed else ""
        warnings.append(
            f"Saved at 'bookmark' tier — usable for brainstorming only; add required dimensions{suffix} to promote to 'datasheet'."
        )
    if not item.get("requires") and not item.get("not_for"):
        warnings.append(
            "Consider adding 'requires' or 'not_for' constraints so AI search avoids incompatible selections."
        )
    return warnings
