"""Zen Visual Designer and zen-draft route handlers for the local Web Studio."""

import copy
import re
import secrets
from datetime import datetime, timezone
from itertools import combinations

from .. import core
from ..parts.catalog import require
from .routes_agent import AGENT_IDENTITY, dispatch_turn_control, run_async_turn


def _handle_zen_draft(session, q):
    from ..zen import service

    args = {k: v for k, v in q.items() if k not in ("op", "action")}
    action = q.get("action")
    try:
        with session._project_lock(args.get("name") if action == "accept" else None):
            result = service.run(
                session.home,
                action,
                args,
                config=session.config,
                browser=True,
                guard=session.guard_workspace,
            )
        if action == "accept":
            session._publish_event(
                "project_updated", {"project": result["saved"], "op": "new"}
            )
        return result
    except (TypeError, KeyError, OSError, OverflowError, RecursionError) as exc:
        raise ValueError("Check the local draft, name and input fields.") from exc


def _new_designer_spec(session):
    """Read workspace preferences at the first prompt, without changing saved concepts."""
    from ..intelligence import designer
    from ..wood.params import STOCK_PRESETS
    from .routes_settings import _handle_settings

    prefs = _handle_settings(session, {"action": "get"})["settings"]
    spec = designer.default_spec()
    stock = STOCK_PRESETS[prefs["wood.default_stock_preset"]]
    for key in ("thickness_mm", "back_mm", "drawer_mm"):
        spec[key] = stock[key]
    spec["units"] = prefs["units.display_units"]
    finish = prefs["designer.default_finish"]
    if finish != "natural-birch":
        designer._apply_color_intent(finish.replace("-", " "), spec)
    return spec


def _check_draft_stock(job, size):
    """Check the rectangular stock in a generated sketch before showing it.

    The prompt compiler produces drilled boards, without interlocking cuts.
    Full STEP and machining checks still run separately on save.
    """
    require(job.pieces, "The draft contains no stock.")
    for axis, expected in enumerate(size):
        low = min(p.origin[axis] for p in job.pieces)
        high = max(p.origin[axis] + p.size[axis] for p in job.pieces)
        require(abs(low) <= 0.001 and abs(high - expected) <= 0.001,
                "The stock does not match the requested envelope. Check the layout.")
    for a, b in combinations([*job.pieces, *job.keepouts], 2):
        if all(min(x + w, y + d) - max(x, y) > 1e-5
               for x, w, y, d in zip(a.origin, a.size, b.origin, b.size)):
            raise ValueError(f"{a.id} overlaps {b.id}. Check the stock thickness and layout.")


def _prepare_designer_prompt(session, q, projects_mod):
    from ..intelligence import agent, designer

    require(
        q.keys()
        <= (
            {
                "op",
                "action",
                "message",
                "name",
                "spec",
                "mode",
                "provider",
                "model",
                "engine",
                "engine_model",
                "previous_concept_id",
                "previous_image_data_url",
                "reference_png",
            }
            | AGENT_IDENTITY
        ),
        "Unexpected designer prompt options.",
    )
    message = q.get("message")
    require(
        isinstance(message, str) and 1 <= len(message.strip()) <= 2000,
        "Enter a prompt of 1 to 2,000 characters.",
    )
    raw_mode = q.get("mode")
    mode = "grounded3d" if raw_mode == "3d" else (raw_mode or "auto")
    require(
        isinstance(mode, str) and mode in ("auto", "grounded3d", "photoreal"),
        "Choose mode auto, grounded3d, or photoreal.",
    )
    req_provider = q.get("provider")
    if req_provider is not None:
        require(
            isinstance(req_provider, str)
            and req_provider in ("grounded3d", "gemini", "openai"),
            "Choose provider grounded3d, gemini, or openai.",
        )
    raw_req_model = q.get("model")
    if raw_req_model is not None:
        require(isinstance(raw_req_model, str), "Model must be a string.")
    req_model = (
        raw_req_model.strip()
        if isinstance(raw_req_model, str) and raw_req_model.strip()
        else None
    )
    req_engine = q.get("engine")
    if req_engine is not None:
        require(
            isinstance(req_engine, str) and bool(req_engine.strip()),
            "Choose a valid designer engine.",
        )
    engine_id = req_engine.strip().lower() if req_engine else "offline"
    require(
        engine_id == "offline"
        or engine_id == "ollama"
        or engine_id in agent.SUBSCRIPTION_PROVIDERS
        or engine_id in agent.CLOUD_PROVIDERS,
        "Choose a supported AI engine.",
    )
    req_engine_model = q.get("engine_model")
    if req_engine_model is not None:
        require(isinstance(req_engine_model, str), "Engine model must be a string.")
    engine_model = (
        req_engine_model.strip()
        if isinstance(req_engine_model, str) and req_engine_model.strip()
        else None
    )
    if session.demo and (
        engine_id in agent.SUBSCRIPTION_PROVIDERS
        or engine_id in agent.CLOUD_PROVIDERS
    ):
        raise ValueError(
            "Subscription and cloud AI engines require a personal session without --demo."
        )

    prev_cid = q.get("previous_concept_id")
    if prev_cid is not None:
        require(
            isinstance(prev_cid, str) and 1 <= len(prev_cid.strip()) <= 64,
            "Previous concept ID is invalid.",
        )
        prev_cid = prev_cid.strip()
    prev_img = q.get("previous_image_data_url")
    ref_png = q.get("reference_png")
    for img_val in (prev_img, ref_png):
        if img_val is not None:
            require(
                isinstance(img_val, str) and len(img_val) <= 16_000_000,
                "Reference image payload is invalid or too large.",
            )

    use_photoreal = mode == "photoreal" or (
        mode == "auto" and req_provider in ("gemini", "openai")
    )
    if use_photoreal:
        require(
            not session.demo,
            "Photoreal AI providers require a personal session without --demo.",
        )

    folder = None
    current_spec = None
    existing_concepts = []
    if q.get("name"):
        folder = projects_mod.folder_at(session.projects, q["name"])
        current_spec = designer.spec_from_project(folder)
        _, existing_concepts = designer.load_concepts(folder)
    if prev_img is None and prev_cid:
        cached = session.concept_images.get(prev_cid)
        if isinstance(cached, str) and cached:
            prev_img = cached
        else:
            for item in reversed(existing_concepts):
                if (
                    isinstance(item, dict)
                    and item.get("id") == prev_cid
                    and isinstance(item.get("image_data_url"), str)
                    and item["image_data_url"]
                ):
                    prev_img = item["image_data_url"]
                    break
    fresh = folder is None and q.get("spec") is None
    if isinstance(q.get("spec"), dict):
        current_spec = designer.normalize_spec(q["spec"])
        fresh = folder is None and current_spec == designer.default_spec()
    if fresh or current_spec is None:
        current_spec = _new_designer_spec(session)
    require(not current_spec.get("wood_packet"),
            "Save the wood packet and use the selected-piece assistant or edit its explicit boards.")

    return {
        "message": message,
        "mode": mode,
        "req_provider": req_provider,
        "req_model": req_model,
        "engine_id": engine_id,
        "engine_model": engine_model,
        "prev_img": prev_img,
        "ref_png": ref_png,
        "use_photoreal": use_photoreal,
        "folder": folder,
        "current_spec": current_spec,
        "fresh": fresh,
        "existing_concepts": existing_concepts,
    }


def _attach_wood_study(spec, meshes, *, source=None, concept_id=None, activity=None, milestone=None):
    """Give drawing, dimension and chat previews the same piece and motion data."""
    import tomllib
    from ..intelligence import designer
    from ..wood import instructions, parse
    from .inspection import model_info

    if not meshes or designer.spec_domain(spec) != "wood":
        return
    if source is None:
        source = designer.compile_spec_to_toml("concept-preview", spec, units=spec["units"])
    data = tomllib.loads(source)
    job = parse(data)
    info = model_info(job, meshes)
    if spec.get("wall_case"):
        info["questions"].append("What wall and attachment system will carry the cabinet? Mounting is unspecified. Have the supports and fasteners reviewed before installation.")
    study = meshes[0]["draftStudy"] = dict(id=concept_id or secrets.token_hex(6), **info)
    if milestone:
        milestone("sketch", f"Preview ready · {len(job.pieces)} stock pieces · {len(job.operations)} operations",
                  meshes=meshes)
    groups = [{"title": group.title, "ids": [p.id for p in group.pieces]}
              for group in instructions._groups(job, data)]
    if milestone:
        milestone("sequence", f"Grouped {len(groups)} draft assembly stages · save and verify for cut layouts")
    study.update(groups=groups, activity=activity or [])
    return job


def _execute_designer_prompt(
    session, ctx, projects_mod, *, emit=None, cancel_event=None
):
    from ..intelligence import designer

    message = ctx["message"]
    engine_id = ctx["engine_id"]
    engine_model = ctx["engine_model"]
    current_spec = ctx["current_spec"]
    folder = ctx["folder"]
    existing_concepts = ctx["existing_concepts"]
    use_photoreal = ctx["use_photoreal"]
    req_provider = ctx["req_provider"]
    req_model = ctx["req_model"]
    prev_img = ctx["prev_img"]
    ref_png = ctx["ref_png"]

    def _on_delta(chunk):
        if emit is not None and isinstance(chunk, str) and chunk:
            emit({"type": "delta", "text": chunk})

    is_photoreal_edit = bool(use_photoreal and prev_img)
    if emit is not None:
        emit(
            {
                "type": "status",
                "text": (
                    "Preparing photorealistic edit…"
                    if is_photoreal_edit
                    else "Interpreting design request…"
                ),
            }
        )

    if is_photoreal_edit:
        interpreted = {
            "spec": copy.deepcopy(current_spec),
            "reply": "",
            "warnings": [],
        }
    elif engine_id == "offline":
        interpreted = designer.interpret_prompt(
            message, current_spec, allow_domain_switch=(folder is None), fresh=ctx["fresh"]
        )
    else:
        interpreted = designer.interpret_with_engine(
            message,
            current_spec,
            engine=engine_id,
            model=engine_model,
            on_delta=_on_delta if emit is not None else None,
            cancel_event=cancel_event,
            demo=session.demo,
            allow_domain_switch=(folder is None),
            fresh=ctx["fresh"],
        )

    if (cancel_event is not None and cancel_event.is_set()) or interpreted.get(
        "cancelled"
    ):
        return None

    if interpreted.get("no_design"):
        result = {k: interpreted[k] for k in ("no_design", "reply", "warnings", "engine", "model", "spec")}
        result["warnings"] = [w for w in result["warnings"] if result["reply"] not in w]
        return result
    new_spec = interpreted["spec"]
    drawing_revision = bool(current_spec and current_spec.get("intake_id")
                            and current_spec.get("intake_id") == new_spec.get("intake_id"))
    if drawing_revision:
        previous = {d["key"]: d["value_mm"] for d in designer.spec_dimensions(current_spec)}
        for dim in designer.spec_dimensions(new_spec):
            key = dim["key"]
            if key in previous and previous[key] != dim["value_mm"]:
                new_spec.setdefault("dimension_provenance", {})[key] = {
                    "provenance": "revised",
                    "evidence": f"Changed in chat from {previous[key]:g} mm. Verify before fabrication.",
                }
    if (not use_photoreal and engine_id == "offline" and "case_doors" in new_spec
            and new_spec == current_spec and re.search(r"\bhinge[ds]?\b", message, re.I)):
        side = new_spec["hinge_side"]
        raise ValueError(f"No hinge change applied. The current single-door setting is {side}. "
                         "Try ‘move the hinge to the left’ or ‘move the hinge to the right’.")
    concept_id = secrets.token_hex(6)
    activity = []

    def milestone(phase, text, **detail):
        activity.append({"phase": phase, "text": text})
        if emit is not None:
            emit({"type": "status", "phase": phase, "text": text,
                  "result": {"draft_id": concept_id, "title": new_spec["title"], **detail}})

    if not use_photoreal:
        milestone("design", f"{new_spec['title']} · preparing a local geometry preview")
        if "wood_program" in new_spec:
            milestone("stock", f"{new_spec['piece_count']} wood pieces. Checking sizes and face contact.")
        elif designer.spec_domain(new_spec) == "wood":
            milestone("stock", f"Stock · {new_spec['material']} {new_spec['thickness_mm']:g} mm. "
                      "Verify actual thickness and tools.")
    if use_photoreal and new_spec == current_spec and (
        folder is not None or is_photoreal_edit
    ):
        preview_res = {
            "meshes": [],
            "metrics": None,
            "toml_preview": "",
            "warnings": [],
        }
    else:
        if emit is not None:
            emit({"type": "status", "text": "Building 3D preview…"})
        cache_dir = projects_mod._safe_cache_dir(folder) if folder else None
        preview_res = designer.preview_spec(new_spec, cache_dir=cache_dir)
        if ctx["fresh"] and not use_photoreal:
            # Read back the nominal envelope after compiling the source, before showing any mesh.
            metrics = preview_res["metrics"]
            actual = metrics.get("size_mm") or metrics.get("envelope_mm")
            expected = designer.resolved_dimensions(new_spec)
            axes = ("width_mm", "depth_mm") if designer.spec_domain(new_spec) == "plan" else (
                "width_mm", "depth_mm", "height_mm"
            )
            require(actual and len(actual) == len(axes)
                    and all(abs(actual[i] - expected[key]) <= 0.001 for i, key in enumerate(axes)),
                    "The preview bounds differ from the requested layout. Check the dimensions and units.")

    if cancel_event is not None and cancel_event.is_set():
        return None
    if not use_photoreal:
        job = _attach_wood_study(new_spec, preview_res["meshes"], source=preview_res["toml_preview"],
                           concept_id=concept_id, activity=activity, milestone=milestone)
        if job and ctx["fresh"]:
            _check_draft_stock(job, preview_res["metrics"]["size_mm"])
            counts = []
            for role, singular, plural in (("door", "door", "doors"), ("drawer-front", "drawer", "drawers"),
                                           ("shelf", "shelf", "shelves")):
                n = sum(p.role == role for p in job.pieces)
                if n:
                    counts.append(f"{n} {singular if n == 1 else plural}")
            pins = sum(op.kind == "pin-hole" for op in job.operations)
            if pins:
                counts.append(f"{pins} shelf-pin holes")
            if counts and new_spec.get("frame_bays"):
                interpreted["reply"] += "\n\nModeled " + ", ".join(counts) + "."
            elif pins:
                interpreted["reply"] += f" The drilling schedule includes {pins} shelf-pin holes."
    if cancel_event is not None and cancel_event.is_set():
        return None
    concept_mode = "grounded3d"
    concept_provider = "grounded3d"
    image_data_url = ref_png or ""
    reply_text = interpreted["reply"]
    concept_label = new_spec["title"]
    if folder is not None and new_spec == current_spec:
        concept_label = folder.name.replace("-", " ").replace("_", " ").title()

    if use_photoreal:
        require(
            not session.demo,
            "Photoreal AI providers require a personal session without --demo.",
        )
        chosen_provider = req_provider if req_provider in ("gemini", "openai") else None
        if chosen_provider is None:
            providers = designer.provider_status(demo=session.demo)
            chosen_provider = next(
                (
                    row["id"]
                    for row in providers
                    if row.get("remote") and row.get("ready")
                ),
                None,
            )
        require(
            chosen_provider in ("gemini", "openai"),
            "Save a Gemini or OpenAI API key in Settings → API keys first.",
        )
        if emit is not None:
            emit(
                {
                    "type": "status",
                    "text": (
                        "Editing photorealistic view…"
                        if is_photoreal_edit
                        else "Generating photoreal concept…"
                    ),
                }
            )
        photo = designer.generate_photoreal(
            chosen_provider,
            message,
            new_spec,
            model=req_model,
            previous_image_data_url=prev_img,
            reference_png=ref_png,
            demo=session.demo,
        )
        session.guard_workspace()
        if cancel_event is not None and cancel_event.is_set():
            return None
        concept_mode = "photoreal"
        concept_provider = photo["provider"]
        image_data_url = photo["image_data_url"]
        caption = (photo.get("caption") or "").strip()
        if caption:
            reply_text = caption
        elif is_photoreal_edit:
            reply_text = f"Updated the photorealistic view: {message.strip()}"
        else:
            reply_text = f"Rendered a photorealistic view of {concept_label}."

    concept = {
        "id": concept_id,
        "label": concept_label,
        "prompt": message.strip()[:500],
        "image_data_url": image_data_url,
        "mode": concept_mode,
        "provider": concept_provider,
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    if concept_mode == "photoreal" and image_data_url:
        while len(session.concept_images) >= 24:
            session.concept_images.pop(next(iter(session.concept_images)))
        session.concept_images[concept_id] = image_data_url
    if folder is not None:
        with session._project_lock(folder.name):
            designer.save_concepts(folder, new_spec, [*existing_concepts, concept])

    warnings = list(
        dict.fromkeys(
            w
            for w in (
                *(interpreted.get("warnings") or []),
                *(preview_res.get("warnings") or []),
            )
            if isinstance(w, str) and w
        )
    )
    return {
        "reply": reply_text,
        "spec": new_spec,
        **({"dimensions": designer.spec_dimensions(new_spec)} if drawing_revision else {}),
        "preview_meshes": preview_res["meshes"],
        "preview_metrics": preview_res["metrics"],
        "concept": concept,
        "toml_preview": preview_res["toml_preview"],
        "activity": activity,
        "readings": interpreted.get("readings", []) if ctx["fresh"] and not use_photoreal else [],
        "warnings": warnings,
        "engine": interpreted.get("engine", engine_id),
        "model": interpreted.get("model", engine_model),
    }


def _handle_designer(session, q, projects_mod):
    """Dispatch Zen Visual Designer actions for conversational 3D/photoreal CAD concepts and visual intake."""
    from ..intelligence import agent, designer, intake
    from ..review import records

    action = q.get("action")
    require(
        isinstance(action, str)
        and action
        in (
            "status",
            "prompt",
            "start_prompt",
            "events",
            "interrupt",
            "intake",
            "build_from_photoreal",
            "apply_dimensions",
            "promote",
            "fff",
            "instructions",
        ),
        "Choose a designer action.",
    )

    if action in ("events", "interrupt"):
        return dispatch_turn_control(session, q)

    if action == "status":
        require(
            q.keys() <= ({"op", "action", "name"} | AGENT_IDENTITY),
            "Unexpected designer status options.",
        )
        proj_info = None
        spec = designer.default_spec()
        concepts = []
        preview_meshes = []
        if q.get("name"):
            folder = projects_mod.folder_at(session.projects, q["name"])
            proj_info = projects_mod.describe(folder)
            spec = designer.spec_from_project(folder, allow_preview_only=bool(proj_info.get("digest")))
            _, concepts = designer.load_concepts(folder)
            if proj_info.get("kind") == "plan":
                try:
                    plan_data = (
                        records.read(folder).data
                        if proj_info.get("digest")
                        else core.read_toml(folder / "design.toml")
                    )
                    preview_meshes = designer.plan_preview_meshes(plan_data)
                except (ValueError, OSError):
                    preview_meshes = []
        providers = designer.provider_status(demo=session.demo)
        remote_ready = any(row.get("remote") and row.get("ready") for row in providers)
        engines_list = agent.options(
            demo=session.demo, default_ollama=session.model
        ).get("engines", [])
        payload = {
            "providers": providers,
            "engines": engines_list,
            "domains": list(designer.SUPPORTED_DOMAINS),
            "default_mode": "auto" if remote_ready else "grounded3d",
            "demo": bool(session.demo),
            "project": proj_info,
            "spec": spec,
            "concepts": concepts,
            "finishes": dict(designer.FINISH_PRESETS),
            "props": dict(designer.PROP_PRESETS),
        }
        if preview_meshes:
            payload["preview_meshes"] = preview_meshes
        return payload

    if action == "intake":
        require(
            q.keys()
            <= (
                {
                    "op",
                    "action",
                    "project",
                    "filename",
                    "mime_type",
                    "data_url",
                    "additional_references",
                    "prompt",
                    "start_mode",
                    "domain_override",
                    "calibration",
                    "vision_provider",
                    "vision_model",
                    "image_provider",
                    "image_model",
                    "page",
                    "wood_packet",
                }
                | AGENT_IDENTITY
            ),
            "Unexpected designer intake options.",
        )
        proj_name = q.get("project") or q.get("name")
        require(not (proj_name and q.get("wood_packet")), "Start a new draft to read a wood packet.")
        project_folder = None
        cache_dir = None
        if proj_name:
            project_folder = projects_mod.folder_at(session.projects, proj_name)
            cache_dir = projects_mod._safe_cache_dir(project_folder)
        res = intake.process_intake(
            filename=q.get("filename"),
            mime_type=q.get("mime_type"),
            data_url=q.get("data_url"),
            additional_references=q.get("additional_references"),
            prompt=q.get("prompt"),
            start_mode=q.get("start_mode", "3d"),
            domain_override=q.get("domain_override", "auto"),
            calibration=q.get("calibration"),
            vision_provider=q.get("vision_provider"),
            vision_model=q.get("vision_model"),
            image_provider=q.get("image_provider"),
            image_model=q.get("image_model"),
            page=q.get("page", 1),
            wood_packet=q.get("wood_packet", False),
            project_folder=project_folder,
            home=session.home,
            demo=session.demo,
            demo_store=session.demo_intake_files,
            cache_dir=cache_dir,
        )
        _attach_wood_study(res["spec"], res["preview_meshes"])
        session.guard_workspace()
        return res

    if action == "build_from_photoreal":
        require(
            q.keys()
            <= (
                {
                    "op",
                    "action",
                    "image_data_url",
                    "spec",
                    "prompt",
                    "domain_override",
                    "vision_provider",
                    "vision_model",
                    "calibration",
                }
                | AGENT_IDENTITY
            ),
            "Unexpected designer build_from_photoreal options.",
        )
        cache_dir = None
        if q.get("name"):
            folder = projects_mod.folder_at(session.projects, q["name"])
            cache_dir = projects_mod._safe_cache_dir(folder)
        res = intake.build_from_photoreal(
            image_data_url=q.get("image_data_url"),
            spec=q.get("spec"),
            prompt=q.get("prompt"),
            domain_override=q.get("domain_override", "auto"),
            vision_provider=q.get("vision_provider"),
            vision_model=q.get("vision_model"),
            calibration=q.get("calibration"),
            home=session.home,
            demo=session.demo,
            cache_dir=cache_dir,
        )
        session.guard_workspace()
        return res

    if action == "apply_dimensions":
        require(
            q.keys() <= ({"op", "action", "spec", "overrides", "units"} | AGENT_IDENTITY),
            "Unexpected designer apply_dimensions options.",
        )
        cache_dir = None
        if q.get("name"):
            folder = projects_mod.folder_at(session.projects, q["name"])
            cache_dir = projects_mod._safe_cache_dir(folder)
        res = designer.apply_dimension_overrides(
            q.get("spec"),
            q.get("overrides"),
            units=q.get("units"),
            cache_dir=cache_dir,
        )
        _attach_wood_study(res["spec"], res["preview_meshes"])
        return res

    if action == "prompt":
        ctx = _prepare_designer_prompt(session, q, projects_mod)
        return _execute_designer_prompt(session, ctx, projects_mod)

    if action == "start_prompt":
        ctx = _prepare_designer_prompt(session, q, projects_mod)
        scope_key = (
            f"designer:{ctx['folder'].name}"
            if ctx["folder"] is not None
            else "designer:concept"
        )

        def _run_designer_turn(emit, cancel_event):
            run_async_turn(
                emit,
                cancel_event,
                lambda e, c: _execute_designer_prompt(
                    session, ctx, projects_mod, emit=e, cancel_event=c
                ),
                value_error_default="Designer prompt failed.",
                fallback_error="Designer prompt failed. Check inputs and engine settings.",
            )

        turn_id = session.turns.start_turn(scope_key, _run_designer_turn)
        return {
            "turn_id": turn_id,
            "status": "running",
            "engine": ctx["engine_id"],
            "model": ctx["engine_model"],
        }

    if action == "promote":
        require(
            q.keys()
            <= (
                {
                    "op",
                    "action",
                    "spec",
                    "name",
                    "concepts",
                    "create_only",
                    "intake_id",
                    "intake_ids",
                    "units",
                }
                | AGENT_IDENTITY
            ),
            "Unexpected designer promote options.",
        )
        require(isinstance(q.get("spec"), dict), "Supply a designer spec to promote.")
        spec = designer.normalize_spec(q["spec"])
        domain = designer.spec_domain(spec)
        intake_id = q.get("intake_id") or spec.get("intake_id")
        intake_ids = q.get("intake_ids", [intake_id] if intake_id else [])
        require(
            isinstance(intake_ids, list)
            and len(intake_ids) <= intake.MAX_REFERENCES
            and (not intake_id or intake_ids[:1] == [intake_id])
            and all(
                isinstance(i, str) and re.fullmatch(r"[a-zA-Z0-9_-]{4,64}", i)
                for i in intake_ids
            )
            and len(set(intake_ids)) == len(intake_ids),
            "Check the main intake ID and list of reference IDs.",
        )
        concepts = q.get("concepts")
        if concepts is not None:
            require(isinstance(concepts, list), "Concepts must be a list.")
        raw_units = q.get("units")
        if raw_units is None:
            # Keep the same stock clearances used by the approved preview.
            req_units = spec["units"] if domain == "wood" else "mm"
        else:
            require(raw_units in ("in", "mm"), "Units must be 'in' or 'mm'.")
            req_units = raw_units

        session._ensure_projects_dir()

        req_name = q.get("name")
        if req_name is not None and req_name != "":
            require(isinstance(req_name, str), "Project name must be a string.")
            core.valid_name(req_name)
            name = req_name
        else:
            name = designer.suggest_project_name(spec, session.projects)

        with session._project_lock(name):
            target = session.projects / name
            if target.exists() or target.is_symlink() or target.is_junction():
                require("wood_packet" not in spec, "Save a wood packet as a new project.")
                require(not q.get("create_only"), "This project name is in use. Choose a new name.")
                folder = projects_mod.folder_at(session.projects, name)
                if q.get("digest"):
                    projects_mod.guard(folder, q)
                    require(records.read(folder).digest == q["digest"], "Refresh this project first.")
                records.regular(folder / "design.toml")
                require(
                    records.kind_of(folder) == domain,
                    f"Existing project kind must match {domain}.",
                )
                # A generated board layout can update only its own unchanged source.
                # Never replace manual stock, hardware or pivots.
                if domain == "wood":
                    from ..intelligence._designer.review import is_program_source

                    require(
                        core.read_toml(folder / "design.toml").get("frame") != "explicit"
                        or ("wood_program" in spec and q.get("digest") and is_program_source(folder)),
                        "This project has an explicit frame. Save the concept under a "
                        "new project name to preserve its custom stock and hardware.",
                    )
                toml_text = designer.compile_for_domain(name, spec, units=req_units)
                (folder / "design.toml").write_text(toml_text, encoding="utf-8")
            else:
                folder = designer.scaffold_project(
                    domain, name, session.projects, spec, units=req_units
                )
            for reference_id in intake_ids:
                intake.attach_intake_to_project(
                    reference_id,
                    folder,
                    home=session.home,
                    demo=session.demo,
                    demo_store=session.demo_intake_files,
                )
            designer.save_concepts(folder, spec, concepts)
            projects_mod.build(folder, session.config)
            info = projects_mod.describe(folder)
            rec = records.read(folder)
            if "wood_program" in spec:
                from ..intelligence._designer.review import record_program_source

                record_program_source(folder, rec)
            mesh = (
                designer.plan_preview_meshes(rec.data)
                if rec.kind == "plan"
                else projects_mod.mesh(rec)
            )
            fff = designer.evaluate_fff(folder, rec, rec.data)

        session._publish_event(
            "project_updated",
            {
                "project": info["name"],
                "op": "designer-promote",
                "revision": info.get("revision", ""),
                "sha": info.get("sha", ""),
                "status": info.get("status", ""),
            },
        )
        return {"project": info, "mesh": mesh, "fff": fff}

    # action in ("fff", "instructions")
    require(
        q.keys() <= ({"op", "action", "name"} | AGENT_IDENTITY),
        f"Unexpected designer {action} options.",
    )
    name = q.get("name")
    require(isinstance(name, str) and bool(name), "Select a project.")
    folder = projects_mod.folder_at(session.projects, name)
    rec = records.read(folder)
    if q.get("digest"):
        require(q["digest"] == rec.digest, "Refresh this project first.")
    if action == "fff":
        res = designer.evaluate_fff(folder, rec, rec.data)
        if rec.kind == "plan":
            res["preview_meshes"] = designer.plan_preview_meshes(rec.data)
        return res
    return designer.build_guide(folder, rec, rec.data)
