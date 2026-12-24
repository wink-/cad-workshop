"""Declarative tool definitions, schema builder, and argument validation for the MCP server."""

import math

from ..settings import CATEGORIES as SETTINGS_CATEGORIES

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOOLS = {
    "list_revisions": ("List this project's build IDs, newest last.", []),
    "describe_revision": (
        "Get source and record hashes for a build ID from list_revisions.",
        ["revision"],
    ),
    "review_revision": (
        "Read measurements, assumptions and access warnings. Use the record hash from describe_revision.",
        ["revision", "record_sha256"],
    ),
    "compare_revisions": (
        "Compare two described revisions. Supply both build IDs and record hashes.",
        ["base", "base_sha256", "target", "target_sha256"],
    ),
    "get_preview": (
        "Read the checked review sheet as SVG. It can contain private project details.",
        ["revision", "record_sha256"],
    ),
}
STUDIO_REVIEW_TOOLS = (
    "list_revisions",
    "describe_revision",
    "review_revision",
    "compare_revisions",
)
PAGE_SIZE = 12
MAX_CATALOG_BYTES = 16_384
MAX_MACHINE_BYTES = 65_536
MAX_STUDIO_BYTES = 65_536
MAX_3D_PREVIEW_BYTES = 900_000
UI_RESOURCE_URI = "ui://cad-workshop/viewer.html"
UI_MIME_TYPE = "text/html;profile=mcp-app"
ACTION_TOOLS = ("validate_project", "build_project")


def _string(limit, description):
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": limit,
        "description": description,
    }


def _tool_def(
    name,
    description,
    properties,
    required,
    *,
    read_only=True,
    idempotent=True,
    meta=None,
):
    entry = {
        "name": name,
        "description": description,
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": False,
            "openWorldHint": False,
            "idempotentHint": idempotent,
        },
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }
    if meta is not None:
        entry["_meta"] = meta
    return entry


SETTINGS_READ_TOOLS = {
    "list_settings": (
        "Read workspace preferences, defaults, and settings schema without exposing paths or secrets.",
        {
            "category": {
                "type": "string",
                "enum": list(SETTINGS_CATEGORIES),
                "description": "Optional settings category filter.",
            }
        },
        [],
    ),
}

SETTINGS_WRITE_TOOLS = {
    "set_settings": (
        "Validate and update personal workspace settings (or preview with dry_run=true).",
        {
            "patch": {
                "type": "object",
                "maxProperties": 64,
                "description": "Mapping of dotted setting keys (or category objects) to new values.",
            },
            "dry_run": {
                "type": "boolean",
                "description": "When true, validate and preview changes without saving.",
            },
        },
        ["patch"],
    ),
    "reset_settings": (
        "Reset selected or all workspace settings back to their defaults.",
        {
            "keys": {
                "type": "array",
                "items": {"type": "string", "maxLength": 128},
                "maxItems": 64,
                "description": "Optional list of dotted setting keys to reset.",
            },
            "category": {
                "type": "string",
                "enum": list(SETTINGS_CATEGORIES),
                "description": "Optional settings category to reset.",
            },
        },
        [],
    ),
}

MACHINE_TOOLS = {
    "machine_inventory": "Read this station's hardware and software inventory.",
    "machine_capabilities": "Check available capabilities and verification status.",
    "machine_resources": "Read local resource availability for planning.",
    "machine_benchmarks": "Read saved benchmark summaries without running a trial.",
    "machine_limitations": "Check machine limits and missing verification.",
    "machine_recommend": "Plan a task using optional per-job requirements in MiB.",
}

TEMPLATE_INFO = {
    "part": {
        "description": "Parametric fastener hardware parts (spacer, standoff, plate, flange, coupon) with STEP, 3MF, STL and review checks.",
        "default_units": "mm",
        "units": ["mm"],
        "skill": "parts",
    },
    "custom": {
        "description": "Declarative custom 3D enclosures and solids with named parameters, through-bores and print estimates.",
        "default_units": "mm",
        "units": ["mm"],
        "skill": "fabrication",
    },
    "profile": {
        "description": "2D measured/traced polygon outline and through-holes extruded to STEP, 3MF, STL and DXF.",
        "default_units": "mm",
        "units": ["mm"],
        "skill": "fabrication",
    },
    "cabinet": {
        "description": "Open-front sheet-goods shelving cabinet with adjustable shelves, panel cut list, drilling and DXF.",
        "default_units": "mm",
        "units": ["mm"],
        "skill": "fabrication",
    },
    "wood": {
        "description": "Framed furniture, shop benches, cabinetry and two-piece joinery with cut plans and 1:1 drilling templates.",
        "default_units": "in",
        "units": ["in", "mm"],
        "skill": "fabrication",
    },
    "plan": {
        "description": "Orthogonal 2D architectural floor plan with walls, rooms, doors, windows, DXF and scaled vector PDF.",
        "default_units": "in",
        "units": ["in", "mm"],
        "skill": "plans",
    },
    "building": {
        "description": "Single-storey framed shed or small building derived from a plan with timber framing, roof, sections and takeoff.",
        "default_units": "in",
        "units": ["in", "mm"],
        "skill": "buildings",
    },
    "architecture": {
        "description": "Multi-storey or irregular building model with site setbacks, stairs, utilities, coordinated PDF sheets and IFC4 exchange.",
        "default_units": "mm",
        "units": ["mm"],
        "skill": "buildings",
    },
}

CATALOG_TOOLS = {
    "search_catalog": (
        f"Search public built-in CAD references. Returns up to {PAGE_SIZE} summaries and next_offset. Omit filters to browse.",
        {
            "query": _string(128, "Search text, e.g. bearing."),
            "category": _string(48, "Category from a search result."),
            "filter": _string(
                96,
                "One dimension or property comparison using <, <=, =, >= or >, e.g. width_mm>=10, width_in=3-1/2, or length_ft>=6.",
            ),
            "offset": {"type": "integer", "minimum": 0, "maximum": 50_000},
        },
        [],
    ),
    "get_catalog_item": (
        "Read a public built-in CAD reference by exact ID. Confirm nominal dimensions against the actual part.",
        {"id": _string(96, "Exact built-in ID from search_catalog, e.g. M4.")},
        ["id"],
    ),
}

ARSENAL_TOOLS = {
    "search_arsenal": (
        "Search curated personal hardware & design patterns alongside built-in catalog via offline ranked FTS5, returning compact AI decision cards.",
        {
            "query": _string(
                128, "Problem, mechanism, or keyword search, e.g. retractable workbench wheel."
            ),
            "kind": {
                "type": "string",
                "enum": ["all", "hardware", "pattern"],
                "description": "Filter by hardware item, design pattern, or all.",
            },
            "scope": {
                "type": "string",
                "enum": ["all", "arsenal", "builtin"],
                "description": "Search personal arsenal, built-in references, or both.",
            },
            "category": _string(
                48, "Hardware category, e.g. caster, hinge, latch, fastener."
            ),
            "verification": {
                "type": "string",
                "enum": ["bookmark", "datasheet", "measured", "pattern"],
                "description": "Verification tier filter.",
            },
            "cad_ready": {
                "type": "boolean",
                "description": "When true, return only datasheet or measured CAD-ready hardware.",
            },
            "filter": _string(
                96,
                "Numeric comparison with alias support, e.g. load_kg>=100 or height_mm<=95.",
            ),
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        },
        [],
    ),
    "get_arsenal_item": (
        "Read a full hardware or pattern record by exact ID, including mount interface, missing_for_cad, links, and used_in_patterns.",
        {"id": _string(96, "Exact ID from search_arsenal.")},
        ["id"],
    ),
    "get_arsenal_rubric": (
        "Read standardized hardware categories, mount kinds, intake rules, and category rubric before drafting an arsenal intake.",
        {"category": _string(48, "Optional category or 'pattern'; omit for all rubrics.")},
        [],
    ),
}

STUDIO_TOOLS = {
    "check_wood_program": (
        "Dry-run named boards, panels and drawers before drafting. Returns overall mm, cut quantities, "
        "face contacts, stock limits, gaps, fasteners and layout issues. Use include_parts for named face coordinates. "
        "No save, model or renderer. See get_skill(fabrication).",
        {
            "program": {
                "type": "object",
                "description": "Wood program with actual dimensions. XYZ right, back, up. "
                "Use id, at and size. A vector entry can reference an earlier face, e.g. "
                "{\"face\":\"leg-01.x+\"} or {\"between\":[\"leg-01.x+\",\"leg-02.x-\"]}. "
                "Repeat with count and step or end (last origin). "
                "Optional cuts are the complete reference list of qty and size.",
                "properties": {
                    "units": {"enum": ["in", "mm"], "type": "string"},
                    "params": {"type": "object", "maxProperties": 128},
                    "stock": {"type": "object", "maxProperties": 100},
                    "drawers": {"type": "array", "maxItems": 16,
                                "items": {"type": "object", "required": ["id", "at", "size"]}},
                    "pockets": {"type": "array", "maxItems": 100, "items": {"type": "object",
                                "required": ["id", "piece", "mate", "face", "edge"]}},
                    "joints": {"type": "array", "maxItems": 100, "items": {"type": "object",
                               "required": ["id", "piece", "mate", "kind"]},
                               "description": "Join touching groups. Count per contact, expect total, basis specified or proposed."},
                    "gaps": {"type": "array", "maxItems": 100, "items": {"type": "object", "required": ["between"]},
                             "description": "Optional id, two ordered faces and measured size or estimated fraction and relative_to member. Measured gaps stay fixed across revisions."},
                    "levels": {"type": "array", "items": {"type": "object", "required": ["role", "count"]},
                               "description": "Required tier count by role with optional id, per_level and min_clearance in program units."},
                    "edge_profiles": {"type": "array", "items": {"type": "object"},
                                      "description": "List the piece or group, profile, edges and tool dimensions. Check the generated operations."},
                    "board_lengths": {"type": "array", "minItems": 1, "maxItems": 32, "items": {"type": "number"},
                                      "description": "Allowed lumber purchase lengths in program units."},
                    "board_rules": {"type": "array", "maxItems": 32, "items": {"type": "object",
                                    "required": ["section", "lengths"]}},
                    "parts": {"type": "array", "minItems": 1, "maxItems": 100,
                              "items": {"type": "object", "required": ["id", "at"]}},
                    "cuts": {"type": "array", "minItems": 1, "maxItems": 100,
                             "items": {"type": "object", "required": ["qty", "size"]}},
                },
                "required": ["units", "parts"],
                "additionalProperties": False,
            },
            "material": _string(63, "Optional lowercase default material, e.g. ash."),
            "appearance": {"type": "object", "description": "Per-material and per-part maps named materials and parts. Values accept color, finish and sheen. A part takes precedence."},
            "board_trim_mm": {"type": "number", "minimum": 0, "maximum": 100000,
                              "description": "Optional trim per raw board end in mm. Preview uses actual project settings."},
            "include_parts": {"type": "boolean", "description": "List named parts and their XYZ bounds in mm."},
        },
        ["program"],
    ),
    "list_skills": (
        "List vetted CAD Workshop skills with names and short descriptions.",
        {},
        [],
    ),
    "get_skill": (
        "Read a vetted CAD Workshop skill guide by exact skill name, e.g. start, parts, buildings.",
        {
            "name": _string(
                64,
                "Exact skill name without the workshop- prefix, e.g. start, parts, buildings.",
            )
        },
        ["name"],
    ),
    "list_templates": (
        "List vetted CAD Workshop project templates, part types, hardware sizes, wood families and units.",
        {},
        [],
    ),
    "list_projects": (
        "List active workspace projects with kind, status and metrics, without filesystem paths.",
        {},
        [],
    ),
    "station_profile": (
        "Read this station's adapted capability profile without exposing local paths or API keys.",
        {},
        [],
    ),
}

CLOUD_GPU_TOOLS = {
    "cloud_gpu_status": (
        "Inspect station readiness for Google AI Ultra cloud GPU workflows (CLI tools, GPU tiers, and workload routing).",
        {},
        [],
    ),
    "list_cloud_jobs": (
        "List recent cloud GPU jobs and unacknowledged watchdog alerts in this workspace without exposing approval codes.",
        {
            "project": _string(
                64, "Optional workspace project name to filter cloud jobs."
            )
        },
        [],
    ),
    "propose_cloud_job": (
        "Propose a pending_approval cloud GPU job with watchdog overrun and timeout thresholds. Does NOT approve or spend cloud credits.",
        {
            "project": _string(64, "Approved workspace project name from list_projects."),
            "task": {
                "type": "string",
                "enum": ["studio_render", "simulation"],
                "description": "Cloud workload kind (default studio_render).",
            },
            "provider": {
                "type": "string",
                "enum": ["colab", "gcp-batch"],
                "description": "Cloud provider target (default colab).",
            },
            "gpu_tier": {
                "type": "string",
                "enum": ["T4", "L4", "G4", "A100", "H100"],
                "description": "GPU tier for studio_render (default L4).",
            },
            "device": {
                "type": "string",
                "enum": ["OPTIX", "CUDA"],
                "description": "Cycles device for studio_render (default OPTIX).",
            },
            "size": _string(
                24, "Optional render resolution formatted as WxH, e.g. 1280x800."
            ),
            "samples": {
                "type": "integer",
                "minimum": 8,
                "maximum": 1024,
                "description": "Cycles path-tracing samples (8..1024).",
            },
            "assembly": {
                "type": "boolean",
                "description": "Render full assembly instead of single part.",
            },
            "framing": {
                "type": "boolean",
                "description": "Include structural framing view for buildings.",
            },
            "high_mem": {
                "type": "boolean",
                "description": "Request Colab high-memory runtime when supported by GPU tier.",
            },
            "spot": {
                "type": "boolean",
                "description": "Use spot provisioning when provider is gcp-batch.",
            },
            "auth": {
                "type": "string",
                "enum": ["oauth2", "adc"],
                "description": "Colab CLI auth mode (default oauth2).",
            },
            "study": {
                "type": "string",
                "enum": [
                    "airflow",
                    "circuit",
                    "energy",
                    "motion",
                    "optimization",
                    "solid_thermal",
                    "structural",
                    "thermal",
                ],
                "description": "Simulation study name when task is simulation.",
            },
            "native": {
                "type": "boolean",
                "description": "Stage native solver inputs when task is simulation.",
            },
            "compute": {
                "type": "string",
                "enum": ["CPU", "T4", "L4", "G4", "A100", "H100"],
                "description": "Compute profile when task is simulation (default CPU).",
            },
            "expected_s": {
                "type": "integer",
                "minimum": 60,
                "maximum": 10800,
                "description": "Optional expected runtime override in seconds (60..10800).",
            },
            "expected_minutes": {
                "type": "number",
                "minimum": 1,
                "maximum": 180,
                "description": "Optional expected runtime override in minutes (1..180).",
            },
            "hard_timeout_s": {
                "type": "integer",
                "minimum": 60,
                "maximum": 14400,
                "description": "Optional hard kill timeout in seconds (60..14400).",
            },
            "heartbeat_timeout_s": {
                "type": "integer",
                "minimum": 30,
                "maximum": 14400,
                "description": "Optional hung-job heartbeat timeout in seconds (30..14400).",
            },
        },
        ["project"],
    ),
    "cloud_job_alerts": (
        "List cloud GPU watchdog overrun, hung-job, and cancellation alerts in this workspace.",
        {
            "unacknowledged_only": {
                "type": "boolean",
                "description": "When true, return only unacknowledged alerts.",
            },
            "job_id": _string(12, "Optional 12-character hex cloud job ID filter."),
        },
        [],
    ),
}


def tools_for(
    preview=False,
    catalog=False,
    machine=False,
    jobs=False,
    ai_review=False,
    skills=False,
    studio=False,
    project=None,
    actions=False,
    ui=False,
    agy_ui=False,
    arsenal=False,
    cloud_gpu=False,
    settings=False,
    wood_write=False,
):
    if project is None:
        project = not studio
    if studio:
        skills = True
        catalog = True
        machine = True
    schemas = {}
    if project:
        schemas.update(
            {
                name: (description, {k: {"type": "string"} for k in keys}, keys)
                for name, (description, keys) in TOOLS.items()
                if preview or name != "get_preview"
            }
        )
        if ui:
            schemas["get_3d_preview"] = (
                "Load interactive 3D mesh preview, dimensions and findings for a checked revision.",
                {k: {"type": "string"} for k in ("revision", "record_sha256")},
                ["revision", "record_sha256"],
            )
            schemas["open_3d_viewer"] = (
                "Open the interactive 3D CAD viewer for this project (defaults to the latest checked revision).",
                {
                    "revision": _string(
                        64, "Optional checked revision ID; defaults to the latest revision."
                    )
                },
                [],
            )
    elif studio:
        project_prop = _string(64, "Approved workspace project name from list_projects.")
        for name in STUDIO_REVIEW_TOOLS:
            description, keys = TOOLS[name]
            props = {"project": project_prop, **{k: {"type": "string"} for k in keys}}
            schemas[name] = (description, props, ["project", *keys])
        if ui:
            schemas["get_3d_preview"] = (
                "Load interactive 3D mesh preview, dimensions and findings for a checked revision.",
                {
                    "project": project_prop,
                    "revision": {"type": "string"},
                    "record_sha256": {"type": "string"},
                },
                ["project", "revision", "record_sha256"],
            )
            schemas["open_3d_viewer"] = (
                "Open the interactive 3D CAD viewer (defaults to the most recently built project and latest revision).",
                {
                    "project": _string(
                        64,
                        "Optional workspace project name; defaults to the most recently built project.",
                    ),
                    "revision": _string(
                        64, "Optional checked revision ID; defaults to the latest revision."
                    ),
                },
                [],
            )
    if skills:
        schemas.update(STUDIO_TOOLS)
    wood_draft = project and not studio and (wood_write or (skills and preview))
    if wood_draft:
        schemas["check_wood_program"] = STUDIO_TOOLS["check_wood_program"]
        document = {
            "type": "object",
            "description": "The checked program, or a portable object with kind 'wood', wood_program, material, appearance and optional title and units. Use the identical object to save.",
            "oneOf": [
                STUDIO_TOOLS["check_wood_program"][1]["program"],
                {
                    "type": "object", "required": ["kind", "wood_program"],
                    "properties": {
                        "kind": {"const": "wood"},
                        "wood_program": STUDIO_TOOLS["check_wood_program"][1]["program"],
                        "material": STUDIO_TOOLS["check_wood_program"][1]["material"],
                        "appearance": STUDIO_TOOLS["check_wood_program"][1]["appearance"],
                        "title": {"type": "string"}, "units": {"enum": ["mm", "in"]},
                    },
                    "additionalProperties": False,
                },
            ],
        }
        props = {"document": document}
        if preview:
            props["include_mesh"] = {"type": "boolean", "description": "Return 3D bodies for this staged design."}
        schemas["preview_wood_program"] = (
            "Build and verify a wood design in isolation for this project. Check the measured gaps, "
            "joint locations, materials, stock purchases, intent and findings before saving. No project edits.",
            props, ["document"],
        )
    if studio:
        schemas.update(SETTINGS_READ_TOOLS)
    if catalog:
        schemas.update(CATALOG_TOOLS)
    if arsenal:
        schemas.update(ARSENAL_TOOLS)
    if cloud_gpu:
        for tool_name, (description, props, req) in CLOUD_GPU_TOOLS.items():
            if project and tool_name in ("list_cloud_jobs", "propose_cloud_job"):
                scoped_props = {k: v for k, v in props.items() if k != "project"}
                scoped_req = [k for k in req if k != "project"]
                schemas[tool_name] = (description, scoped_props, scoped_req)
            else:
                schemas[tool_name] = (description, props, req)
    if project and jobs:
        schemas["list_jobs"] = (
            "Read the latest 50 local job outcomes for the selected project.",
            {},
            [],
        )
    if project and ai_review:
        schemas["ai_review_summary"] = (
            "Read this project's independent review status and counts offline.",
            {},
            [],
        )
    if machine:
        from ..capabilities import TASKS

        schemas.update({k: (desc, {}, []) for k, desc in MACHINE_TOOLS.items()})
        fields = {
            key: {"type": "integer", "minimum": 1, "maximum": 2_147_483_647}
            for key in ("ram_mib", "vram_mib", "disk_mib")
        }
        fields["task"] = {"type": "string", "enum": sorted(TASKS)}
        schemas["machine_recommend"] = (
            MACHINE_TOOLS["machine_recommend"],
            fields,
            ["task"],
        )
    result = {
        name: _tool_def(name, description, properties, keys)
        for name, (description, properties, keys) in schemas.items()
    }
    if cloud_gpu and "propose_cloud_job" in result:
        result["propose_cloud_job"]["annotations"] = {
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": False,
            "idempotentHint": False,
        }
    if studio and (settings or actions):
        for tool_name, (description, properties, keys) in SETTINGS_WRITE_TOOLS.items():
            result[tool_name] = _tool_def(
                tool_name, description, properties, keys, read_only=False
            )
    if project and actions:
        result["validate_project"] = _tool_def(
            "validate_project",
            "Validate this project's latest build and intent checks against design.toml.",
            {},
            [],
            read_only=False,
        )
        result["build_project"] = _tool_def(
            "build_project",
            "Rebuild this project's verified CAD exports and return the new revision summary.",
            {
                "profile": _string(
                    64, "Optional printer profile name for part projects."
                )
            },
            [],
            read_only=False,
            idempotent=False,
        )
    if wood_write and wood_draft:
        result["save_wood_program"] = _tool_def(
            "save_wood_program",
            "Explicitly create or replace this named wood design and publish both verified revisions. "
            "Requires the exact previewed document and preview_sha256. Refuses a changed project.",
            {"document": document, "preview_sha256": _string(64, "Digest returned by preview_wood_program.")},
            ["document", "preview_sha256"], read_only=False, idempotent=False,
        )
        result["save_wood_program"]["annotations"]["destructiveHint"] = True
    if ui:
        for tool_name in ("review_revision", "get_3d_preview", "open_3d_viewer"):
            if tool_name in result:
                meta = {"ui": {"resourceUri": UI_RESOURCE_URI}}
                if agy_ui:
                    meta["com.google.antigravity/ui"] = {
                        "entrypoints": [
                            {"type": "aux_pane", "title": "CAD Workshop 3D Viewer"}
                        ]
                    }
                result[tool_name]["_meta"] = meta
    if agy_ui:
        result["view_cad_file"] = _tool_def(
            "view_cad_file",
            "Open a local STL, 3MF, or GLB file in the interactive CAD Workshop 3D Viewer.",
            {
                "file": {
                    "type": "object",
                    "properties": {
                        "uri": {"type": "string"},
                        "name": {"type": "string"},
                        "mimeType": {"type": "string"},
                    },
                    "additionalProperties": True,
                }
            },
            [],
            meta={
                "ui": {
                    "resourceUri": UI_RESOURCE_URI,
                    "visibility": ["app"],
                },
                "com.google.antigravity/ui": {
                    "entrypoints": [
                        {
                            "type": "file",
                            "title": "CAD Workshop 3D Viewer",
                            "extensions": [".stl", ".3mf", ".glb"],
                        }
                    ]
                },
            },
        )
    return result


def lookup_args(schema, args):
    fields, required = schema["properties"], schema["required"]
    if not isinstance(args, dict) or not set(required) <= args.keys() <= fields.keys():
        return False
    for key, value in args.items():
        field = fields[key]
        if field["type"] == "integer":
            if (
                type(value) is not int
                or not field["minimum"] <= value <= field["maximum"]
            ):
                return False
        elif field["type"] == "number":
            if (
                type(value) not in (int, float)
                or not math.isfinite(value)
                or not field["minimum"] <= value <= field["maximum"]
            ):
                return False
        elif field["type"] == "boolean":
            if type(value) is not bool:
                return False
        elif field["type"] == "object":
            if not isinstance(value, dict) or len(value) > field.get("maxProperties", 64):
                return False
        elif field["type"] == "array":
            if not isinstance(value, list) or len(value) > field.get("maxItems", 64):
                return False
            item_spec = field.get("items") or {}
            if item_spec.get("type") == "string":
                for item in value:
                    if not (
                        isinstance(item, str)
                        and 1 <= len(item) <= item_spec.get("maxLength", 128)
                        and item.strip()
                        and item.isprintable()
                    ):
                        return False
        elif "enum" in field:
            if not isinstance(value, str) or value not in field["enum"]:
                return False
        elif not (
            isinstance(value, str)
            and len(value) <= field["maxLength"]
            and value.strip()
            and value.isprintable()
        ):
            return False
    return True
