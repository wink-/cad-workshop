// Shared engine/model helpers, legacy image model alias normalization,
// and provider model probing across Studio Agent, Settings, and Zen Designer.

import { api } from "./api.js";

const LEGACY_IMAGE_MODEL_ALIASES = {
  gemini: {
    "gemini-nano-banana-2.1": "gemini-nano-banana-3",
  },
  openai: {
    "gpt-image-1": "gpt-image-2.6-flare",
  },
};

export function modelIdOf(m) {
  return typeof m === "string" ? m : String(m?.id || m?.name || "");
}

export function modelLabelOf(m, labelsMap = null) {
  if (typeof m === "string") {
    return labelsMap?.[m] || m;
  }
  return String(m?.name || m?.id || "");
}

export function isSubscriptionEngine(prov) {
  const id = typeof prov === "string" ? prov : prov?.id;
  const cat = typeof prov === "object" ? prov?.category : "";
  const route = typeof prov === "object" ? prov?.auth_route : "";
  return (
    id === "opencode" ||
    id === "codex" ||
    cat === "subscription" ||
    route === "subscription"
  );
}

export function normalizeImageModelId(engine, model) {
  if (!engine || engine === "grounded3d" || engine === "offline") return null;
  if (typeof model !== "string") return null;
  const trimmed = model.trim();
  if (!trimmed) return null;
  return LEGACY_IMAGE_MODEL_ALIASES[engine]?.[trimmed] || trimmed;
}

export function hydrateEngineModels(eng, { demo = false, getCached } = {}) {
  if (!eng || typeof eng !== "object") return eng;
  const hydrated = { ...eng };
  if (
    !demo &&
    typeof getCached === "function" &&
    isSubscriptionEngine(hydrated) &&
    hydrated.installed &&
    hydrated.ready
  ) {
    const cached = getCached(hydrated.id) || {};
    if (
      (!Array.isArray(hydrated.models) || !hydrated.models.length) &&
      Array.isArray(cached.models) &&
      cached.models.length
    ) {
      hydrated.models = cached.models;
      if (!hydrated.default_model) hydrated.default_model = cached.default_model;
    }
    const cachedLabels = cached.labels;
    if (cachedLabels && Object.keys(cachedLabels).length) {
      hydrated.model_labels = {
        ...cachedLabels,
        ...(hydrated.model_labels || {}),
      };
    }
  }
  return hydrated;
}

export async function probeProviderModels(providerId) {
  return api("agent", { action: "models", provider: providerId });
}
