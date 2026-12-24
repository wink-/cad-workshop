"""Photoreal concept image generation (Gemini Nano Banana & OpenAI Image)."""

from __future__ import annotations

import base64
import json
import secrets

from ... import settings
from ...parts.catalog import require
from .. import keys, vault
from .._providers import (
    GEMINI_API_REVISION,
    decode_data_url,
    extract_api_error as _extract_api_error,
    post_https_json,
    provider_headers,
    sniff_image_mime,
)
from .layout import resolved_dimensions
from .spec import (
    FINISH_PRESETS,
    PROP_PRESETS,
    _default_caster_count,
    normalize_spec,
    spec_domain,
)

GEMINI_IMAGE_MODELS = ("gemini-nano-banana-3",)
OPENAI_IMAGE_MODELS = (
    "gpt-image-2.6-flare",
    "gpt-image-2.6-sunburst",
    "gpt-image-2.5-flare",
    "gpt-image-2.5-sunburst",
)
PHOTOREAL_TIMEOUT_S = 90
PHOTOREAL_READ_LIMIT = 12 * 1024 * 1024  # 12 MiB
MAX_REF_IMAGE_BYTES = 8 * 1024 * 1024
MAX_CONCEPTS = 12


def _decode_data_url(data_url: str) -> tuple[str, bytes]:
    return decode_data_url(
        data_url,
        max_url_bytes=12 * 1024 * 1024,
        max_bytes=MAX_REF_IMAGE_BYTES,
        allowed_mimes=("image/png", "image/jpeg", "image/webp"),
        strip_ws=False,
        sniff=True,
    )


def _photoreal_prompt(prompt_text: str, spec: dict, *, is_edit: bool) -> str:
    spec = normalize_spec(spec)
    domain = spec_domain(spec)
    dims = resolved_dimensions(spec)
    if is_edit:
        return (
            f"Edit this studio photograph according to the user's instructions: {prompt_text.strip()}. "
            "Preserve everything else in the image — keep the existing build geometry, camera angle, "
            "and workshop studio setting consistent unless the request asks to change them. "
            "Photorealistic materials and natural shadows, no text or labels."
        )
    if domain != "wood":
        w_mm, d_mm, h_mm = dims["width_mm"], dims["depth_mm"], dims["height_mm"]
        if domain == "part":
            subj = f"precision CNC/3D-printed {spec['part']} ({spec['hardware']} mounting)"
        elif domain == "profile":
            subj = "extruded mechanical profile bracket plate"
        elif domain == "custom":
            subj = f"custom {spec['shape_kind']} enclosure/solid part"
        else:
            subj = "architectural scale model of an interior floor plan"
        return (
            f"Photorealistic studio product photograph of a {subj} "
            f"measuring {w_mm:.1f} mm x {d_mm:.1f} mm x {h_mm:.1f} mm. "
            "Clean sunlit modern workshop bench background, crisp edges, natural soft shadows, no text or labels. "
            f"User focus: {prompt_text.strip()}"
        )
    app = spec["appearance"]
    frame_hex = FINISH_PRESETS.get(app["frame_color"], app["frame_color"])
    panel_hex = FINISH_PRESETS.get(app["panel_color"], app["panel_color"])
    w_in = dims["width_mm"] / 25.4
    d_in = dims["depth_mm"] / 25.4
    h_in = dims["height_mm"] / 25.4
    if "wood_program" in spec:
        import json

        return (
            f"Photograph a {spec['title']} in {spec['material']}, {w_in:g} x {d_in:g} x {h_in:g} inches. "
            f"Frame color {frame_hex}, panel color {panel_hex}. Preserve the individual pieces, open spaces "
            "and exact repeated counts. Coordinates are right, back, up from the front-left floor. "
            f"Board layout: {json.dumps(spec['wood_program'], separators=(',', ':'))}. "
            f"Natural light, no text or labels. User focus: {prompt_text.strip()}"
        )
    if spec["prop"]:
        prop_desc = (
            f"stocked with {spec['cols'] * spec['rows']} {PROP_PRESETS[spec['prop']]['label']}s "
            f"arranged {spec['cols']} wide by {spec['rows']} tall"
        )
    else:
        shelves = spec["rows"] - 1
        doors = "paired doors" if spec.get("case_doors") == 2 else f"one {spec.get('hinge_side', 'left')}-hinged door"
        styles = {
            "open": "empty knee space under the top with no cabinet, back or shelves",
            "lower-shelf": "one low shelf on support rails, open on all sides with no case",
            "drawers": f"a stack of {spec.get('case_drawers', 0)} drawers",
            "doors": f"{doors} with {shelves} internal shelves",
            "shelves": f"an open-front case with {shelves} shelves",
        }
        if spec.get("frame_bays"):
            prop_desc = "with these bays from left to right: " + ", ".join(styles[b] for b in spec["frame_bays"])
        elif spec.get("case_drawers"):
            prop_desc = "with " + styles["drawers"]
        elif spec.get("case_doors"):
            prop_desc = "with " + styles["doors"]
        else:
            prop_desc = f"with {spec['cols']} open bays across and {shelves} shelves per bay"
        if spec.get("wall_case"):
            prop_desc += ", mounted on the wall with no floor supports"
    caster_note = (
        f"mounted on {_default_caster_count(spec, dims['width_mm'])} heavy-duty locking swivel casters, "
        if spec["casters"]
        else ""
    )
    base_desc = (
        f"Photorealistic architectural studio photograph of a custom {spec['family']} unit "
        f'measuring {w_in:.1f}" W x {d_in:.1f}" D x {h_in:.1f}" H, '
        f"{prop_desc}, {caster_note}"
        f"with {app['frame_color']} ({frame_hex}) frame and {app['panel_color']} ({panel_hex}) panels "
        f"in a {app['finish']} {app['sheen']} finish. "
        "Clean sunlit modern garage/workshop background, crisp edges, natural soft shadows, no text or labels."
    )
    return f"{base_desc} User focus: {prompt_text.strip()}"


def _encode_multipart(
    fields: dict[str, str], files: list[tuple[str, str, str, bytes]]
) -> tuple[str, bytes]:
    boundary = "----CADWorkshopForm" + secrets.token_hex(12)
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode(
                "utf-8"
            )
        )
    for field_name, filename, mime, data in files:
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {mime}\r\n\r\n".encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def generate_photoreal(
    provider: str,
    prompt_text: str,
    spec: dict,
    *,
    model: str | None = None,
    previous_image_data_url: str | None = None,
    reference_png: str | None = None,
    demo: bool = False,
) -> dict:
    """Generate or edit a photoreal concept image using Gemini Nano Banana or OpenAI Image."""
    require(not demo, "Photoreal AI providers require a personal session without --demo.")
    require(
        isinstance(provider, str) and provider in ("gemini", "openai"),
        "Choose 'gemini' or 'openai' for photoreal image rendering.",
    )
    require(
        isinstance(prompt_text, str) and 1 <= len(prompt_text.strip()) <= 2000,
        "Enter a prompt of 1 to 2,000 characters.",
    )
    api_key = vault.get(provider)
    require(
        isinstance(api_key, str) and bool(api_key),
        f"Save a {provider} API key in Settings → API keys first.",
    )
    keys._validate(provider, api_key)

    source_image_url = previous_image_data_url or reference_png
    ref_img = _decode_data_url(source_image_url) if source_image_url else None
    full_prompt = _photoreal_prompt(prompt_text, spec, is_edit=bool(previous_image_data_url))

    if provider == "gemini":
        selected_model = (
            settings._IMAGE_MODEL_MIGRATIONS.get(("gemini", model), model)
            if model
            else GEMINI_IMAGE_MODELS[0]
        )
        require(
            selected_model in GEMINI_IMAGE_MODELS,
            f"Choose a Gemini image model from {', '.join(GEMINI_IMAGE_MODELS)}.",
        )
        input_items: list[dict] = [{"type": "text", "text": full_prompt}]
        if ref_img is not None:
            ref_mime, ref_bytes = ref_img
            input_items.append(
                {
                    "type": "image",
                    "mime_type": ref_mime,
                    "data": base64.b64encode(ref_bytes).decode("ascii"),
                }
            )
        body = {
            "model": selected_model,
            "store": False,
            "input": input_items,
            "response_modalities": ["text", "image"],
            "response_format": {
                "type": "image",
                "mime_type": "image/jpeg",
                "aspect_ratio": "16:9",
                "image_size": "1K",
            },
        }
        headers = provider_headers(
            "gemini", api_key, gemini_revision=GEMINI_API_REVISION
        )
        _status, raw = post_https_json(
            "generativelanguage.googleapis.com",
            "/v1beta/interactions",
            body,
            headers,
            timeout=PHOTOREAL_TIMEOUT_S,
            read_limit=PHOTOREAL_READ_LIMIT,
            error_prefix="Gemini image request",
            size_error="Gemini image response exceeded 12 MiB limit.",
            connect_error="Connection to Gemini image service failed.",
            extract_error=_extract_api_error,
        )
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ValueError("Gemini returned invalid JSON.") from None

        steps = data.get("steps")
        require(isinstance(steps, list) and steps, "Gemini returned no output steps.")
        model_steps = [s for s in steps if isinstance(s, dict) and s.get("type") == "model_output"]
        require(bool(model_steps), "Gemini returned no model_output step.")
        content = model_steps[-1].get("content")
        require(isinstance(content, list), "Gemini returned invalid model_output content.")
        img_item = next(
            (item for item in content if isinstance(item, dict) and item.get("type") == "image"),
            None,
        )
        require(
            isinstance(img_item, dict) and isinstance(img_item.get("data"), str) and img_item["data"],
            "Gemini response did not include an image.",
        )
        img_b64 = img_item["data"]
        img_mime = img_item.get("mime_type") or "image/jpeg"
        caption = next(
            (
                item.get("text", "")
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            ),
            "",
        )
        return {
            "image_data_url": f"data:{img_mime};base64,{img_b64}",
            "mime_type": img_mime,
            "provider": "gemini",
            "model": selected_model,
            "caption": str(caption)[:500],
        }

    # OpenAI Image (GPT Image 2.6 / 2.5)
    selected_model = (
        settings._IMAGE_MODEL_MIGRATIONS.get(("openai", model), model)
        if model
        else OPENAI_IMAGE_MODELS[0]
    )
    require(
        selected_model in OPENAI_IMAGE_MODELS,
        f"Choose an OpenAI image model from {', '.join(OPENAI_IMAGE_MODELS)}.",
    )

    def _post_openai(req_path: str, req_ctype: str, req_body: bytes) -> tuple[int, bytes]:
        return post_https_json(
            "api.openai.com",
            req_path,
            req_body,
            provider_headers("openai", api_key, content_type=req_ctype),
            timeout=PHOTOREAL_TIMEOUT_S,
            read_limit=PHOTOREAL_READ_LIMIT,
            error_prefix="OpenAI image request",
            size_error="OpenAI image response exceeded 12 MiB limit.",
            connect_error="Connection to OpenAI image service failed.",
            check_status=False,
        )

    if ref_img is not None:
        ref_mime, ref_bytes = ref_img
        ext = "jpg" if ref_mime == "image/jpeg" else ("webp" if ref_mime == "image/webp" else "png")
        ctype, payload_bytes = _encode_multipart(
            {
                "model": selected_model,
                "prompt": full_prompt,
                "size": "1536x1024",
                "output_format": "jpeg",
            },
            [("image", f"concept.{ext}", ref_mime, ref_bytes)],
        )
        status, raw = _post_openai("/v1/images/edits", ctype, payload_bytes)
        if status == 400:
            detail = _extract_api_error(raw)
            low_detail = detail.lower()
            if any(tok in low_detail for tok in ("output_format", "output_compression", "size")):
                ctype, payload_bytes = _encode_multipart(
                    {
                        "model": selected_model,
                        "prompt": full_prompt,
                        "size": "1536x1024",
                    },
                    [("image", f"concept.{ext}", ref_mime, ref_bytes)],
                )
                status, raw = _post_openai("/v1/images/edits", ctype, payload_bytes)
    else:
        payload_bytes = json.dumps(
            {
                "model": selected_model,
                "prompt": full_prompt,
                "n": 1,
                "size": "1536x1024",
                "output_format": "jpeg",
                "output_compression": 85,
            },
            allow_nan=False,
        ).encode("utf-8")
        status, raw = _post_openai("/v1/images/generations", "application/json", payload_bytes)

    if status != 200:
        detail = _extract_api_error(raw)
        raise ValueError(
            f"OpenAI image request failed (HTTP {status}): {detail}"
            if detail
            else f"OpenAI image request failed (HTTP {status})."
        )

    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ValueError("OpenAI returned invalid JSON.") from None

    items = data.get("data")
    require(isinstance(items, list) and items and isinstance(items[0], dict), "OpenAI returned no image data.")
    img_b64 = items[0].get("b64_json")
    require(isinstance(img_b64, str) and bool(img_b64), "OpenAI response did not include b64_json.")
    try:
        decoded = base64.b64decode(img_b64, validate=True)
    except ValueError as exc:
        raise ValueError("OpenAI returned invalid base64 image data.") from exc
    img_mime = sniff_image_mime(decoded, "image/png")
    return {
        "image_data_url": f"data:{img_mime};base64,{img_b64}",
        "mime_type": img_mime,
        "provider": "openai",
        "model": selected_model,
        "caption": str(items[0].get("revised_prompt") or "")[:500],
    }


def provider_status(*, demo: bool = False) -> list[dict]:
    """Return passive Zen Designer visual provider status without exposing secrets."""
    saved_map = {"gemini": False, "openai": False}
    if not demo:
        try:
            listed = keys.manage("list")
            for row in listed.get("providers", []):
                if isinstance(row, dict) and row.get("provider") in saved_map:
                    saved_map[row["provider"]] = bool(row.get("saved"))
        except (vault.Unavailable, OSError, ValueError):
            pass

    return [
        {
            "id": "grounded3d",
            "name": "3D CAD Studio",
            "remote": False,
            "ready": True,
            "saved": True,
            "models": ["grounded-3d"],
            "default_model": "grounded-3d",
        },
        {
            "id": "gemini",
            "name": "Gemini Nano Banana",
            "remote": True,
            "ready": (not demo) and saved_map["gemini"],
            "saved": saved_map["gemini"],
            "models": list(GEMINI_IMAGE_MODELS),
            "default_model": GEMINI_IMAGE_MODELS[0],
        },
        {
            "id": "openai",
            "name": "OpenAI Image",
            "remote": True,
            "ready": (not demo) and saved_map["openai"],
            "saved": saved_map["openai"],
            "models": list(OPENAI_IMAGE_MODELS),
            "default_model": OPENAI_IMAGE_MODELS[0],
        },
    ]
