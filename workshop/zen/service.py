"""One offline Designer workflow for the authenticated Web Studio and opt-in MCP."""

import base64
from contextlib import nullcontext
import hashlib
import math
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from .. import core
from ..intelligence import designer
from ..parts.catalog import require
from ..review import records
from . import store, video

# Arguments accepted on both transports. No provider, path, command or approval
# argument is part of the agent protocol.
TEXT = {"type": "string", "maxLength": 2000}
OBJ = {"type": "object"}


def choice(*values):
    return {"type": "string", "enum": list(values)}


def count(low, high):
    return {"type": "integer", "minimum": low, "maximum": high}


DOMAINS = designer.SUPPORTED_DOMAINS
SCHEMA = {
    "list": ("List local Designer drafts and current digests.", {}, []),
    "create": (
        "Create a separate offline design concept. For custom rectangular stock, use kind wood and "
        "spec.wood_program from check_wood_program. Also supports folding tables and joint assemblies.",
        {
            "kind": choice(*DOMAINS, "folding", "assembly"),
            "prompt": TEXT,
            "spec": OBJ,
            "parameters": OBJ,
        },
        ["kind"],
    ),
    "status": (
        "Read concept, joint definitions, source evidence and recent revision history.",
        {},
        [],
    ),
    "intake": (
        "Attach a primary view and optional additional_references (12 files and 12 MiB total). Set adopt to replace a static concept with the offline interpretation.",
        {
            "filename": TEXT,
            "mime_type": TEXT,
            "data_url": {"type": "string", "maxLength": 17000000},
            "additional_references": {
                "type": "array",
                "maxItems": 11,
                "items": {
                    "type": "object",
                    "properties": {
                        "filename": TEXT,
                        "mime_type": TEXT,
                        "data_url": {"type": "string", "maxLength": 17000000},
                    },
                    "required": ["filename", "mime_type", "data_url"],
                    "additionalProperties": False,
                },
            },
            "prompt": TEXT,
            "page": count(1, 10000),
            "calibration": OBJ,
            "adopt": {"type": "boolean"},
            "seconds": {"type": "number"},
        },
        ["data_url", "filename", "mime_type"],
    ),
    "video": (
        "Extract timestamped length candidates, steps and joint hints from supplied captions. YouTube links are provenance only.",
        {"transcript": {"type": "string", "maxLength": 160000}, "url": TEXT},
        ["transcript"],
    ),
    "revise": (
        "Revise an offline concept by prompt, spec, dimensions, or inch folding parameters. For a new "
        "board layout send a complete spec.wood_program. Map parameter names to caption IDs using bindings.",
        {
            "prompt": TEXT,
            "spec": OBJ,
            "parameters": OBJ,
            "dimensions": OBJ,
            "bindings": OBJ,
            "assembly": OBJ,
        },
        [],
    ),
    "restore": (
        "Create a new draft revision from an earlier digest.",
        {"revision": TEXT},
        ["revision"],
    ),
    "preview": (
        "Preview the active concept. Include geometry to receive static mesh data or sampled joint transforms.",
        {"geometry": {"type": "boolean"}},
        [],
    ),
    "pose": (
        "Send a normalized 0–1 motion position to the live Studio viewport.",
        {"position": {"type": "number", "minimum": 0, "maximum": 1}},
        ["position"],
    ),
    "study": (
        "Check moving solids, floor and linkage closure at 2–1001 positions.",
        {"samples": count(2, 1001)},
        [],
    ),
    "promote": (
        "Stage a checked CAD candidate for local review. Never saves or replaces a master.",
        {},
        [],
    ),
    "instructions": ("Read the review guide for this checked draft.", {}, []),
}
READ = {"list", "status", "preview", "study", "instructions"}


def tools():
    result = {}
    for action, (desc, props, required) in SCHEMA.items():
        shared = (
            {} if action == "list" else {"name": {"type": "string", "maxLength": 63}}
        )
        if action not in {"list", "create", "status"}:
            shared["digest"] = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
        result["designer_" + action] = dict(
            name="designer_" + action,
            description=desc,
            annotations=dict(
                readOnlyHint=action in READ,
                destructiveHint=False,
                openWorldHint=False,
                idempotentHint=action in READ,
            ),
            inputSchema={
                "type": "object",
                "properties": shared | props,
                "required": list(shared) + required,
                "additionalProperties": False,
            },
        )
    return result


def valid_args(action, args):
    schema = tools()["designer_" + action]["inputSchema"]
    require(
        isinstance(args, dict)
        and set(schema["required"]) <= args.keys() <= schema["properties"].keys(),
        "Check the Designer tool arguments.",
    )
    for key, v in args.items():
        s = schema["properties"][key]
        typ = s["type"]
        if typ == "string":
            ok = (
                isinstance(v, str)
                and len(v) <= s.get("maxLength", 2000)
                and v in s.get("enum", [v])
            )
        elif typ == "array":
            ok = isinstance(v, list) and len(v) <= s["maxItems"]
        elif typ == "object":
            ok = isinstance(v, dict)
        elif typ == "integer":
            ok = type(v) is int and s["minimum"] <= v <= s["maximum"]
        elif typ == "number":
            ok = (
                type(v) in (int, float)
                and 0 <= v <= s.get("maximum", 86400)
                and math.isfinite(v)
            )
        else:
            ok = type(v) is bool
        if key == "name" and isinstance(v, str):
            require(bool(v.strip()), "Enter a draft name.")
        require(ok, "Invalid Designer argument: " + key)
    require(len(store.encode(args)) <= 18000000, "Designer input too large.")


def view_spec(d):
    if d["kind"] in ("assembly", "folding"):
        from .motion import frames

        return {"assembly": d["assembly"], "frames": frames(d["assembly"])}
    from ..intelligence import designer

    data = designer.preview_spec(d["spec"])
    return dict(
        meshes=data["meshes"],
        metrics=data["metrics"],
        warnings=data.get("warnings", []),
    )


def edit(d, a):
    from ..intelligence import designer
    from .folding import DEFAULTS, folding, sample
    from .motion import check

    kind = d["kind"]
    values = dict(a.get("parameters", {}))
    override = dict(a.get("dimensions", {}))
    for key, cid in a.get("bindings", {}).items():
        row = next(
            (r for r in d.get("video", {}).get("dimensions", []) if r["id"] == cid),
            None,
        )
        require(row is not None, "Choose a candidate from this video.")
        if kind == "folding":
            values[key] = round(row["mm"] / 25.4, 8)
        else:
            require(key.endswith("_mm"), "Use a millimetre key for dimension bindings.")
            override[key] = row["mm"]
        d.setdefault("evidence", {})[key] = dict(
            row, source=d["video"]["url"], status="inferred"
        )
    if kind == "folding":
        require(
            not override and not any(k in a for k in ("assembly", "spec", "prompt")),
            "Use named inch parameters for this linkage.",
        )
        d["parameters"] = d.get("parameters", DEFAULTS) | values
        d["assembly"] = folding(d["parameters"])
    elif kind == "assembly":
        require(
            not values and not override and not a.get("prompt"),
            "Edit the assembly definition.",
        )
        d["assembly"] = check(
            a.get("assembly", a.get("spec", d.get("assembly", sample())))
        )
    else:
        require(
            not values and "assembly" not in a, "Use a static Designer specification."
        )
        spec = designer.normalize_spec(
            a.get("spec", d.get("spec", designer.default_spec(kind)))
        )
        if a.get("prompt"):
            spec = designer.interpret_prompt(a["prompt"], spec)["spec"]
            d["prompt"] = a["prompt"]
        if override:
            result = designer.apply_dimension_overrides(spec, override)
            spec = result["spec"]
            require(
                not any(w.startswith("Ignored") for w in result["warnings"]),
                "Unsupported dimension for this design.",
            )
        # Offline Designer normally treats typed numbers as user-confirmed.
        # An agent's proposal does not provide a physical measurement.
        for key, meta in spec.get("dimension_provenance", {}).items():
            if key in override or (
                a.get("prompt")
                and meta.get("provenance") == "measured"
                and meta != d.get("spec", {}).get("dimension_provenance", {}).get(key)
            ):
                meta.update(
                    provenance="estimated",
                    evidence="Unconfirmed video candidate"
                    if key in a.get("bindings", {})
                    else "Unconfirmed proposal",
                )
        require(
            designer.spec_domain(spec) == kind,
            "Changing the domain requires a new draft.",
        )
        d["spec"] = spec
    # Preserve provenance for unchanged fields, including a full form resubmit.
    spec = d.get("spec", {})
    dimensions = spec.get("dimensions", spec)
    for key, source in list(d.get("evidence", {}).items()):
        actual = (
            d["parameters"].get(key, 0) * 25.4
            if kind == "folding"
            else dimensions.get(key)
        )
        if actual is None or not math.isclose(actual, source["mm"], abs_tol=1e-5):
            require(
                key not in a.get("bindings", {}),
                "Candidate doesn't match this parameter.",
            )
            del d["evidence"][key]


def attach(home, d, a):
    from ..intelligence import intake

    extras = a.get("additional_references", [])
    require(
        len(d["references"]) + 1 + len(extras) <= intake.MAX_REFERENCES,
        "Use at most twelve references per draft.",
    )
    require(
        not a.get("adopt") or d["kind"] in DOMAINS,
        "Reference frames cannot overwrite a linkage.",
    )
    keys = {
        "filename",
        "mime_type",
        "data_url",
        "calibration",
        "page",
        "prompt",
        "additional_references",
    }
    res = intake.process_intake(
        **{k: a[k] for k in keys if k in a},
        home=home,
        vision_provider="offline",
        domain_override=d["kind"] if d["kind"] in DOMAINS else "wood",
        start_mode="3d",
    )
    info = {
        key: res[key]
        for key in ("intake_id", "domain", "dimensions", "source_kind", "summary")
    }
    sha_list = res["reference_sha256s"]
    info["seconds"] = a.get("seconds")
    info["sha256"] = sha_list[0]
    d["references"].append(info)
    for ident, digest in zip(res["intake_ids"][1:], sha_list[1:], strict=True):
        d["references"].append(
            dict(
                intake_id=ident,
                seconds=None,
                domain=res["domain"],
                source_kind="supporting_view",
                sha256=digest,
                dimensions=[],
                summary="Additional reference for " + res["intake_id"],
            )
        )
    if a.get("adopt"):
        require(res["domain"] == d["kind"], "Check the selected design domain.")
        d["spec"] = res["spec"]
        d.pop("evidence", None)


def thumbnails(home, d):
    """Render only hash-matched local raster references for this draft."""
    import io
    import re
    from PIL import Image, ImageOps

    def thumbnail(item):
        ident = item["intake_id"]
        require(re.fullmatch(r"intake-[0-9a-f]{12}", ident), "Invalid reference.")
        base = store.directory(store.directory(home / ".cad") / "intake")
        for ext in ("png", "jpg", "webp"):
            path = base / (ident + "." + ext)
            if not path.exists():
                continue
            data = records.regular(path).read_bytes()
            require(
                hashlib.sha256(data).hexdigest() == item["sha256"], "Reference changed."
            )
            with Image.open(io.BytesIO(data)) as im:
                im.thumbnail((300, 240))
                out = io.BytesIO()
                ImageOps.exif_transpose(im).convert("RGB").save(out, "JPEG", quality=82)
                return "data:image/jpeg;base64," + base64.b64encode(
                    out.getvalue()
                ).decode("ascii")

    return {"images": [thumbnail(item) for item in d["references"]]}


def summary(d, h):
    return dict(
        name=d["name"],
        kind=d["kind"],
        change=d["change"],
        references=len(d["references"]),
        **h,
    )


def status(path, d, h):
    previous = d
    history = []
    digest = h["digest"]
    for _ in range(30):
        history.append(dict(digest=digest, change=previous["change"]))
        digest = previous["parent"]
        if not digest:
            break
        previous = store.revision(path, digest)
    return d | h | {"history": history}


def prepare(path, d, h, home, config, guard):
    from ..app import projects
    from ..intelligence import designer, intake

    key = h["digest"]
    builds = store.directory(path / "checks", True)
    if not h["prepared"]:
        with TemporaryDirectory(dir=builds) as tmp:
            name = d["name"]
            base = Path(tmp)
            folder = base / name
            if "assembly" in d:
                from .export import generate

                proof = generate(folder, d["assembly"], key, 901)
                guide = dict(
                    title="Motion review",
                    steps=[
                        "Check the dimensions of the stock, pivots and tool envelope.",
                        "Compare start, middle and end STEP files with the travel report.",
                        "Resolve mounting, stops, locking, load and stability before fabrication.",
                    ],
                    note="Concept only. No fastener or load approval.",
                )
            else:
                spec = d["spec"]
                kind = d["kind"]
                units = spec["units"] if "wood_program" in spec else "mm"
                folder = designer.scaffold_project(kind, name, base, spec, units=units)
                designer.save_concepts(folder, spec, [])
                projects.build(folder, config)
                rec = records.read(folder)
                proof = designer.evaluate_fff(folder, rec, rec.data)
                guide = designer.build_guide(folder, rec, rec.data)
            for source in d["references"]:
                saved = intake.attach_intake_to_project(
                    source["intake_id"], folder, home=home
                )
                require(
                    saved
                    and hashlib.sha256(saved.read_bytes()).hexdigest()
                    == source["sha256"],
                    "Reattach the changed reference.",
                )
            (folder / "src" / "zen-draft.json").write_bytes(store.encode(d))
            evidence = store.encode({"proof": proof, "guide": guide, "digest": key})
            require(len(evidence) <= 2000000, "Oversized build report.")
            (base / "check.json").write_bytes(evidence)
            h["check_hash"] = hashlib.sha256(evidence).hexdigest()
            # A unique directory is published before the atomic pointer changes.
            ident = secrets.token_hex(16)
            if guard:
                guard()
            os.rename(base, builds / ident)
            h["prepared"] = ident
            store.publish(path, h)
    return checked(path, d, h)


def checked(path, d, h):
    import re

    require(
        isinstance(h["prepared"], str) and re.fullmatch("[0-9a-f]{32}", h["prepared"]),
        "Prepare this revision first.",
    )
    dest = store.directory(store.directory(path / "checks") / h["prepared"])
    folder = store.directory(dest / d["name"])
    result = store.read(dest / "check.json")
    require(
        result.get("digest") == h["digest"]
        and hashlib.sha256(store.encode(result)).hexdigest() == h.get("check_hash"),
        "Prepared report changed.",
    )
    require(
        store.read(store.directory(folder / "src") / "zen-draft.json") == d,
        "Prepared draft changed.",
    )
    return result


def accept(path, d, h, home, guard):
    # Local, explicit save only. Copy a checked candidate into a fresh project.
    from ..app import mesh_assembly
    from ..intelligence import designer
    import shutil

    result = checked(path, d, h)
    projects = store.directory(home / "projects", True)
    dest = projects / d["name"]
    require(
        not os.path.lexists(dest), "Project already exists. Choose a new draft name."
    )
    src = path / "checks" / h["prepared"] / d["name"]
    with TemporaryDirectory(dir=projects) as tmp:
        for file in src.rglob("*"):
            records.regular(file, file.is_dir())
        stage = Path(tmp) / d["name"]
        shutil.copytree(src, stage)
        for item in d["references"]:
            source = list(
                (stage / "references" / "capture").glob(item["intake_id"] + ".*")
            )
            require(
                len(source) == 1
                and hashlib.sha256(records.regular(source[0]).read_bytes()).hexdigest()
                == item["sha256"],
                "Reference changed.",
            )
        if "assembly" in d:
            require(
                store.read(stage / "src" / "mechanism.json") == d["assembly"],
                "Joint definition changed.",
            )
            require(
                store.read(stage / "out" / "motion" / "study.json") == result["proof"],
                "Motion report changed.",
            )
            require(
                mesh_assembly.validate(stage)["digest"]
                == result["proof"]["mesh_digest"],
                "Mesh changed.",
            )
            for key, check in result["proof"]["exports"].items():
                require(
                    hashlib.sha256(
                        records.regular(
                            stage / "out" / "motion" / (key + ".step")
                        ).read_bytes()
                    ).hexdigest()
                    == check["sha256"],
                    "STEP changed.",
                )
        else:
            require(
                (stage / "design.toml").read_text(encoding="utf8")
                == designer.compile_for_domain(d["name"], d["spec"], units=(
                    d["spec"]["units"] if "wood_program" in d["spec"] else "mm"
                )),
                "Design changed.",
            )
            rec = records.read(stage)
            if "wood_program" in d["spec"]:
                from ..intelligence._designer.review import record_program_source

                record_program_source(stage, rec)
        require(not os.path.lexists(dest), "Destination changed.")
        if guard:
            guard()
        os.rename(stage, dest)
    return dict(saved=d["name"], digest=h["digest"])


def run(home, action, args, *, config=None, browser=False, guard=None):
    if action == "download" and browser:
        require(
            args.get("pose") in ("start", "middle", "end"), "Choose a STEP position."
        )
        valid_args("promote", {k: v for k, v in args.items() if k != "pose"})
    elif action in ("accept", "thumbnails") and browser:
        valid_args("promote", args)
    else:
        require(action in SCHEMA, "Unknown Designer operation.")
        valid_args(action, args)
    if guard:
        guard()
    if action == "list":
        return {"drafts": store.listing(home)}
    name = args["name"]
    require(isinstance(name, str) and bool(name.strip()), "Enter a draft name.")
    if action == "create":
        core.valid_name(name)
        require(
            not os.path.lexists(home / "projects" / name),
            "Project already exists. Choose an unused draft name.",
        )
    path = store.folder(home, name, action == "create")
    # Readers follow an atomic head to an immutable revision. A concurrent CAD
    # build must not block a live preview or hide the most recent edit.
    with (
        nullcontext()
        if action in READ or action in ("download", "thumbnails")
        else store.lock(path)
    ):
        if action == "create":
            require(
                not (path / "head.json").exists(),
                "Draft exists. Open it or choose a new name.",
            )
            d = dict(name=name, kind=args["kind"], references=[])
            edit(d, args)
            previous = None
        else:
            h, d = store.head(path, args.get("digest"))
            previous = h["digest"]
            if action == "thumbnails" and browser:
                return thumbnails(home, d)
            if action == "status":
                return status(path, d, h)
            if action == "preview":
                result = view_spec(d)
                if not browser and not args.get("geometry"):
                    result.pop("frames", None)
                    if "meshes" in result:
                        result["mesh_count"] = len(result.pop("meshes"))
                return summary(d, h) | result
            if action == "intake":
                attach(home, d, args)
            elif action == "video":
                d["video"] = video.analyze(args["transcript"], args.get("url", ""))
            elif action == "revise":
                edit(d, args)
            elif action == "restore":
                d = store.revision(path, args["revision"])
            elif action == "pose":
                require("assembly" in d, "Pose requires a linkage.")
                h["position"] = args["position"]
                if guard:
                    guard()
                store.publish(path, h)
                return summary(d, h)
            elif action == "study":
                from .motion import study

                require("assembly" in d, "Choose an assembly for motion analysis.")
                return summary(d, h) | {
                    "study": study(d["assembly"], args.get("samples", 181))
                }
            elif action == "promote":
                if config is None:
                    from .. import machine

                    config = machine.load()
                result = prepare(path, d, h, home, config, guard)
                return summary(d, h) | {
                    "proof": result["proof"],
                    "approval": "Review locally in Zen before saving a new project.",
                }
            elif action == "instructions":
                return summary(d, h) | {"guide": checked(path, d, h)["guide"]}
            elif action == "download" and browser:
                require("assembly" in d, "Select an assembly.")
                proof = checked(path, d, h)["proof"]
                label = args["pose"]
                where = store.directory(
                    store.directory(path / "checks" / h["prepared"] / name / "out")
                    / "motion"
                )
                blob = records.regular(where / (label + ".step")).read_bytes()
                require(
                    hashlib.sha256(blob).hexdigest()
                    == proof["exports"][label]["sha256"],
                    "STEP file changed.",
                )
                return blob
            elif action == "accept" and browser:
                if guard:
                    guard()
                return accept(path, d, h, home, guard)
            else:
                raise ValueError("Unsupported draft operation.")
        if guard:
            guard()
        h = store.save(path, d, previous, action)
        response = summary(d, h)
        if action == "video":
            response["video"] = d["video"]
        if action == "intake":
            group = d["references"][-1 - len(args.get("additional_references", [])) :]
            response["reference"] = group[0]
            response["intake_ids"] = [r["intake_id"] for r in group]
        return response
