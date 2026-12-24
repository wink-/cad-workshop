"""Visual & technical drawing intake: PDF/raster/SVG decoding, calibration, vision AI, and multi-domain reconciliation."""

from __future__ import annotations

import base64
import copy
import secrets
from pathlib import Path

from ..parts.catalog import require
from . import agent, designer
from ._designer.measurements import read_dimensions
from ._designer.wood_evidence import apply_photo_tone
from ._designer.wood_prompt import check_program_request, needs_program
from ._intake_extract import (
    _classify_domain,
    _extract_callouts,
    _offline_build_part,
    _offline_build_plan,
    _offline_build_profile_or_custom,
    _offline_build_wood,
)
from ._intake_media import (
    ALLOWED_MIMES,
    DEMO_STORE_MAX,
    MAX_PIXELS,
    MAX_REFERENCES,
    MAX_UPLOAD_BYTES,
    _EXT_FOR_MIME,
    _decode_upload,
    _extract_pdf,
    _extract_svg,
    _parse_calibration,
    _reference_sheet,
    _save_private_reference,
    _try_trace_silhouette,
    _validate_raster_and_png,
    attach_intake_to_project,
    parse_image_mime_from_data_url,
    sha256_hex,
)
from ._intake_vision import (
    REMOTE_VISION_PROVIDERS,
    VISION_MODELS,
    VISION_PROVIDERS,
    VISION_READ_LIMIT,
    VISION_TIMEOUT_S,
    _call_vision_provider,
    _compute_missing_dimensions,
    _reconcile_vision_payload,
    _resolve_vision_config,
    _sanitize_wood_appearance,
    _vision_system_prompt,
)

__all__ = [
    "MAX_UPLOAD_BYTES",
    "MAX_REFERENCES",
    "MAX_PIXELS",
    "ALLOWED_MIMES",
    "VISION_PROVIDERS",
    "REMOTE_VISION_PROVIDERS",
    "VISION_MODELS",
    "VISION_TIMEOUT_S",
    "VISION_READ_LIMIT",
    "DEMO_STORE_MAX",
    "attach_intake_to_project",
    "process_intake",
    "build_from_photoreal",
    "_call_vision_provider",
    "_sanitize_wood_appearance",
    "_reconcile_vision_payload",
]


def _run_vision_pass(
    *,
    provider: str,
    model: str | None,
    vision_png: bytes,
    v_prompt: str,
    dom_ov: str,
    domain: str,
    confidence: float,
    spec: dict,
    summary: str,
    prov_seed: dict[str, dict],
    source_prompt: str = "",
    source_drawing: str = "",
    detailed: bool = False,
) -> tuple[dict, str, str, float, object]:
    """Invoke the configured vision provider and reconcile its payload into spec."""
    vision_obj = _call_vision_provider(provider, model, vision_png, v_prompt, detailed=detailed)
    spec, summary = _reconcile_vision_payload(
        vision_obj,
        domain_override=dom_ov,
        fallback_domain=domain,
        base_spec=spec,
        prov_seed=prov_seed,
        source_prompt=source_prompt,
        source_drawing=source_drawing,
    )
    domain = designer.spec_domain(spec)
    if isinstance(vision_obj.get("confidence"), (int, float)):
        confidence = round(min(1.0, max(0.0, float(vision_obj["confidence"]))), 2)
    vision_missing = vision_obj.get("missing_dimensions")
    return spec, summary, domain, confidence, vision_missing


def process_intake(
    *,
    filename: str,
    mime_type: str,
    data_url: str,
    prompt: str | None = None,
    start_mode: str = "3d",
    domain_override: str = "auto",
    calibration: dict | None = None,
    vision_provider: str | None = None,
    vision_model: str | None = None,
    image_provider: str | None = None,
    image_model: str | None = None,
    page: int = 1,
    project_folder: Path | None = None,
    home: Path | None = None,
    demo: bool = False,
    demo_store: dict | None = None,
    cache_dir: Path | None = None,
    save_reference: bool = True,
    additional_references: list[dict] | None = None,
    wood_packet: bool = False,
) -> dict:
    """Validate an uploaded drawing/photo/PDF, classify domain, extract dimensions, and preview."""
    clean_name, mime, raw = _decode_upload(data_url, mime_type, filename)
    mode = "3d" if start_mode in ("3d", "grounded3d", None, "") else str(start_mode).strip().lower()
    require(mode in ("3d", "photoreal"), "start_mode must be '3d' or 'photoreal'.")
    dom_ov = str(domain_override or "auto").strip().lower()
    require(
        dom_ov == "auto" or dom_ov in designer.SUPPORTED_DOMAINS,
        f"domain_override must be 'auto' or one of {', '.join(designer.SUPPORTED_DOMAINS)}.",
    )
    if prompt is not None:
        require(isinstance(prompt, str) and len(prompt) <= 2000, "Prompt must be at most 2,000 characters.")
        prompt = prompt.strip() or None

    provider, v_model = _resolve_vision_config(vision_provider, vision_model, home, demo=demo)

    lines: list[str] = []
    require(type(wood_packet) is bool, "Invalid wood packet option.")
    if wood_packet:
        from . import _wood_packet

        require(mime == "application/pdf" and provider == "codex" and not demo and mode == "3d"
                and not additional_references and not calibration and dom_ov in ("wood", "auto"),
                "Use one wood PDF with Codex vision and Standard 3D in a personal session.")
        preview_png, pages = _wood_packet.read_packet(raw)
        dom_ov = "wood"
        img_w = img_h = 0
    elif mime == "application/pdf":
        preview_png, img_w, img_h, lines = _extract_pdf(raw, page)
    elif mime == "image/svg+xml":
        preview_png, img_w, img_h, lines = _extract_svg(raw)
    else:
        preview_png, img_w, img_h = _validate_raster_and_png(raw, mime)

    extras: list[tuple[str, str, bytes]] = []
    text_views = []
    vision_png = preview_png
    if additional_references:
        vision_png, extras = _reference_sheet(preview_png, additional_references, len(raw), text_views=text_views)
    ref_preview_data_url = "data:image/png;base64," + base64.b64encode(vision_png).decode("ascii")
    calib = _parse_calibration(calibration, img_w, img_h)

    warnings: list[str] = []
    traced: dict | None = None
    if calib is not None and img_w >= 16 and img_h >= 16 and mime != "application/pdf":
        traced, trace_warns = _try_trace_silhouette(preview_png, calib["mm_per_px"])
        warnings.extend(trace_warns)

    callouts = _extract_callouts(lines, prompt)
    domain, confidence, source_kind = _classify_domain(
        domain_override=dom_ov,
        filename=clean_name,
        mime=mime,
        prompt=prompt,
        lines=lines,
        callouts=callouts,
        traced=traced,
        calibration=calib,
    )
    drawing = "\n".join([*lines, *(line for _, view in text_views for line in view)])
    member_layout = needs_program("\n".join([clean_name.replace("-", " ").replace("_", " "), prompt or "", drawing]))
    if member_layout and dom_ov == "auto":
        domain = "wood"

    intake_id = f"intake-{secrets.token_hex(6)}"
    ext = _EXT_FOR_MIME[mime]
    if save_reference:
        _save_private_reference(
            intake_id,
            ext,
            mime,
            clean_name,
            raw,
            project_folder=project_folder,
            home=home,
            demo=demo,
            demo_store=demo_store,
        )

    intake_ids = [intake_id]
    reference_sha256s = [sha256_hex(raw)]
    for name, extra_mime, content in extras:
        ident = f"intake-{secrets.token_hex(6)}"
        intake_ids.append(ident)
        reference_sha256s.append(sha256_hex(content))
        if save_reference:
            _save_private_reference(
                ident,
                _EXT_FOR_MIME[extra_mime],
                extra_mime,
                name,
                content,
                project_folder=project_folder,
                home=home,
                demo=demo,
                demo_store=demo_store,
            )

    blob = " ".join([clean_name, prompt or "", *lines]).lower()
    if wood_packet:
        result = _call_vision_provider(
            provider, v_model, vision_png, _wood_packet.packet_prompt(prompt, pages), timeout=300,
        )
        spec, summary = _wood_packet.interpret(result, pages)
        source_kind = "wood-packet"
        domain = "wood"
    elif domain == "wood" and member_layout:
        require(provider != "offline", "This needs a board-by-board layout. Choose a vision engine or supply a wood program.")
        # Keep only explicitly named overall sizes. Running the cabinet solver
        # here could reject valid small builds or invent a measured rack.
        spec = designer.default_spec("wood")
        stated = read_dimensions(prompt or "", spec, components=True)
        prov_seed = {k: {"provenance": "measured", "evidence": "Specified in the prompt"}
                     for k in stated.values if k not in stated.assumed and k in ("width_mm", "depth_mm", "height_mm")}
        spec.update({k: stated.values[k] for k in prov_seed})
        summary = "Wood components"
    elif domain == "part":
        spec, prov_seed, summary = _offline_build_part(blob, lines, callouts, calib, img_w, img_h)
    elif domain in ("profile", "custom"):
        spec, prov_seed, summary = _offline_build_profile_or_custom(
            domain, blob, lines, callouts, calib, traced, img_w, img_h
        )
    elif domain == "plan":
        spec, prov_seed, summary = _offline_build_plan(blob, lines, calib, img_w, img_h)
    else:
        spec, prov_seed, summary = _offline_build_wood(prompt, clean_name, calib, img_w, img_h)

    vision_missing = None
    if provider != "offline" and not wood_packet:
        v_prompt = _vision_system_prompt(
            domain=domain,
            prompt=prompt,
            filename=clean_name,
            lines=lines,
            callouts=callouts,
            calibration=calib,
            text_views=text_views,
        )
        if extras:
            v_prompt += (
                f"\nThe sheet contains {len(intake_ids)} numbered views of one design. "
                "Use all views to reconcile the objects and their relationships. "
                "The first view is primary. Each view is independently resized. "
                "Inspect the small labels in every cut diagram and assembly note for stock lengths, "
                "material, joinery and fastener counts. Only printed sizes and calibration are measurements. "
                "Use same-view ratios for unmeasured placement and label them estimates. "
                "Do not apply a pixel scale across views. Report conflicts as unknowns."
            )
        if mode == "photoreal" and provider not in agent.SUBSCRIPTION_PROVIDERS:
            try:
                spec, summary, domain, confidence, vision_missing = _run_vision_pass(
                    provider=provider,
                    model=v_model,
                    vision_png=vision_png,
                    v_prompt=v_prompt,
                    dom_ov=dom_ov,
                    domain=domain,
                    confidence=confidence,
                    spec=spec,
                    summary=summary,
                    prov_seed=prov_seed,
                    source_prompt=prompt or "",
                    source_drawing=drawing,
                    detailed=member_layout or bool(extras),
                )
            except ValueError as exc:
                if member_layout:
                    raise
                warnings.append(f"Vision pre-pass skipped for Photoreal render ({exc})")
        else:
            spec, summary, domain, confidence, vision_missing = _run_vision_pass(
                provider=provider,
                model=v_model,
                vision_png=vision_png,
                v_prompt=v_prompt,
                dom_ov=dom_ov,
                domain=domain,
                confidence=confidence,
                spec=spec,
                summary=summary,
                prov_seed=prov_seed,
                source_prompt=prompt or "",
                source_drawing=drawing,
                detailed=member_layout or bool(extras),
            )

    if "wood_program" in spec and prompt:
        # A neutral filename may route first to a mechanical or custom preview.
        # Re-read the user's overall dimensions in the actual domain instead of
        # relying on that provisional template or an inferred image proportion.
        stated = read_dimensions(prompt, spec, components=True)
        for key, value in stated.values.items():
            if key in ("width_mm", "depth_mm", "height_mm") and key not in stated.assumed:
                require(abs(spec[key] - value) <= 0.001,
                        f"The layout spans {spec[key]:g} mm in {key[:-3]}. You specified {value:g} mm.")
                spec.setdefault("dimension_provenance", {})[key] = {
                    "provenance": "measured", "evidence": "Specified in the prompt",
                }
    if not wood_packet and (domain == "wood" or (member_layout and dom_ov == "auto")):
        # Only read explicit cut rows from embedded document text. Captions
        # and notes in a drawing cannot request additional features.
        check_program_request(spec, prompt or "", drawing=drawing)
        if member_layout:
            require("wood_program" in spec, "The references need individual wood pieces. Check the proposed layout.")
    if extras and provider == "offline":
        summary += f" Saved {len(intake_ids)} views. Offline dimensions use the main reference and your notes."
    spec["intake_id"] = intake_id
    spec = designer.normalize_spec(spec)
    if "wood_program" in spec:
        if mime in ("image/png", "image/jpeg", "image/webp"):
            apply_photo_tone(spec, preview_png, prompt or "")
        if spec["appearance"].get("color_source") == "photo":
            warnings.append("The photo color is an estimate. Confirm the actual finish.")
        if spec["material"] in ("wood", "timber", "lumber") and any(
                p.get("material", spec["material"]) in ("wood", "timber", "lumber")
                for p in spec["wood_program"]["parts"]):
            warnings.append("Wood species unspecified. Confirm the stock before purchasing.")
    preview = designer.preview_spec(spec, cache_dir=cache_dir)
    dimensions = designer.spec_dimensions(spec)
    missing_dimensions = _compute_missing_dimensions(dimensions, domain, vision_missing)
    all_warnings = list(dict.fromkeys([*warnings, *(preview.get("warnings") or [])]))

    photoreal = None
    if mode == "photoreal":
        chosen_img_prov = image_provider if image_provider in ("gemini", "openai") else None
        if chosen_img_prov is None:
            providers = designer.provider_status(demo=demo)
            chosen_img_prov = next((r["id"] for r in providers if r.get("remote") and r.get("ready")), None)
        require(
            chosen_img_prov in ("gemini", "openai"),
            "Save a Gemini or OpenAI API key in Settings → API keys first.",
        )
        photoreal = designer.generate_photoreal(
            chosen_img_prov,
            prompt or summary,
            spec,
            model=image_model,
            reference_png=ref_preview_data_url if len(ref_preview_data_url) <= 8_000_000 else None,
            demo=demo,
        )

    return {
        "ok": True,
        "intake_id": intake_id,
        "intake_ids": intake_ids,
        "reference_sha256s": reference_sha256s,
        "reference_preview_url": ref_preview_data_url,
        "start_mode": mode,
        "domain": domain,
        "domain_confidence": confidence,
        "source_kind": source_kind,
        "summary": summary,
        "units": spec.get("units", "mm"),
        "dimensions": dimensions,
        "missing_dimensions": missing_dimensions,
        "spec": spec,
        "preview_meshes": preview["meshes"],
        "preview_metrics": preview["metrics"],
        "photoreal": photoreal,
        "warnings": all_warnings,
    }


def build_from_photoreal(
    *,
    image_data_url: str,
    spec: dict | None = None,
    prompt: str | None = None,
    domain_override: str = "auto",
    vision_provider: str | None = None,
    vision_model: str | None = None,
    calibration: dict | None = None,
    home: Path | None = None,
    demo: bool = False,
    cache_dir: Path | None = None,
) -> dict:
    """Reconcile a photorealistic render + optional spec/prompt into a validated 3D CAD spec."""
    require(isinstance(image_data_url, str) and bool(image_data_url.strip()), "Supply image_data_url.")
    img_mime = parse_image_mime_from_data_url(image_data_url)

    dom_ov = str(domain_override or "auto").strip().lower()
    if dom_ov == "auto" and isinstance(spec, dict):
        dom_ov = designer.spec_domain(spec)

    intake_res = process_intake(
        filename="photoreal-concept.png",
        mime_type=img_mime,
        data_url=image_data_url,
        prompt=prompt,
        start_mode="3d",
        domain_override=dom_ov,
        calibration=calibration,
        vision_provider=vision_provider,
        vision_model=vision_model,
        home=home,
        demo=demo,
        cache_dir=cache_dir,
        save_reference=False,
    )

    reconciled = intake_res["spec"]
    if isinstance(spec, dict):
        base_norm = designer.normalize_spec(spec)
        if designer.spec_domain(base_norm) == designer.spec_domain(reconciled):
            merged = copy.deepcopy(base_norm)
            prov = dict(merged.get("dimension_provenance") or {})
            new_prov = reconciled.get("dimension_provenance") or {}
            for k, v in new_prov.items():
                if v.get("provenance") == "measured":
                    if k in reconciled:
                        merged[k] = reconciled[k]
                    elif merged.get("domain") == "part" and k in (reconciled.get("dimensions") or {}):
                        merged["dimensions"][k] = reconciled["dimensions"][k]
                    prov[k] = v
            if prov:
                merged["dimension_provenance"] = prov
            reconciled = designer.normalize_spec(merged)
            preview = designer.preview_spec(reconciled, cache_dir=cache_dir)
            dims = designer.spec_dimensions(reconciled)
            return {
                "ok": True,
                "domain": designer.spec_domain(reconciled),
                "source_kind": "photoreal_render",
                "summary": intake_res["summary"],
                "units": reconciled.get("units", "mm"),
                "dimensions": dims,
                "missing_dimensions": _compute_missing_dimensions(dims, designer.spec_domain(reconciled)),
                "spec": reconciled,
                "preview_meshes": preview["meshes"],
                "preview_metrics": preview["metrics"],
                "warnings": list(dict.fromkeys([*intake_res["warnings"], *(preview.get("warnings") or [])])),
            }

    return {
        "ok": True,
        "domain": intake_res["domain"],
        "source_kind": "photoreal_render",
        "summary": intake_res["summary"],
        "units": intake_res["units"],
        "dimensions": intake_res["dimensions"],
        "missing_dimensions": intake_res["missing_dimensions"],
        "spec": reconciled,
        "preview_meshes": intake_res["preview_meshes"],
        "preview_metrics": intake_res["preview_metrics"],
        "warnings": intake_res["warnings"],
    }
