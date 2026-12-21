"""Zen Visual Designer backend: natural-language spec interpreter, 3D/photoreal concept generation, FFF checks, and build guide."""

from __future__ import annotations

from . import engines
from ._designer.compile import (
    _compile_plan_toml,
    compile_for_domain,
    compile_for_wood,
    compile_spec_to_toml,
    plan_preview_meshes,
    preview_spec,
    scaffold_project,
)
from ._designer.interpret import interpret_prompt, interpret_with_engine
from ._designer.layout import (
    _compute_layout,
    apply_dimension_overrides,
    format_dim_display,
    resolved_dimensions,
    spec_dimensions,
)
from ._designer.photoreal import (
    GEMINI_IMAGE_MODELS,
    MAX_CONCEPTS,
    MAX_REF_IMAGE_BYTES,
    OPENAI_IMAGE_MODELS,
    PHOTOREAL_READ_LIMIT,
    PHOTOREAL_TIMEOUT_S,
    _photoreal_prompt,
    generate_photoreal,
    provider_status,
)
from ._designer.review import (
    _concept_dir,
    build_guide,
    evaluate_fff,
    load_concepts,
    save_concepts,
    spec_from_project,
    suggest_project_name,
)
from ._designer.spec import (
    FINISH_PRESETS,
    PROP_PRESETS,
    SUPPORTED_DOMAINS,
    _CUSTOM_SHAPES,
    _PART_TYPES,
    _WOOD_FAMILIES,
    _apply_color_intent,
    _color_for_phrase,
    default_spec,
    normalize_spec,
    spec_domain,
    w_in_str,
)
from ._providers import (
    extract_api_error as _extract_api_error,
    extract_designer_json as _extract_designer_json,
)

__all__ = [
    "FINISH_PRESETS",
    "PROP_PRESETS",
    "GEMINI_IMAGE_MODELS",
    "OPENAI_IMAGE_MODELS",
    "SUPPORTED_DOMAINS",
    "PHOTOREAL_TIMEOUT_S",
    "PHOTOREAL_READ_LIMIT",
    "MAX_REF_IMAGE_BYTES",
    "MAX_CONCEPTS",
    "default_spec",
    "normalize_spec",
    "spec_domain",
    "spec_dimensions",
    "resolved_dimensions",
    "format_dim_display",
    "apply_dimension_overrides",
    "interpret_prompt",
    "interpret_with_engine",
    "compile_spec_to_toml",
    "compile_for_wood",
    "compile_for_domain",
    "plan_preview_meshes",
    "scaffold_project",
    "preview_spec",
    "generate_photoreal",
    "save_concepts",
    "load_concepts",
    "spec_from_project",
    "suggest_project_name",
    "evaluate_fff",
    "build_guide",
    "provider_status",
    "w_in_str",
    "engines",
    "_photoreal_prompt",
    "_concept_dir",
    "_compute_layout",
    "_compile_plan_toml",
    "_WOOD_FAMILIES",
    "_PART_TYPES",
    "_CUSTOM_SHAPES",
    "_apply_color_intent",
    "_color_for_phrase",
    "_extract_api_error",
    "_extract_designer_json",
]
