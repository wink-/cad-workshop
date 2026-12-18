// Studio AI assistant controls, prompt-review consent dialog, thread renderer,
// and create_project proposal cards.

import { api } from "./api.js";
import {
  getSetting,
  isSettingsHydrated,
  onSettingsChange,
  resetSettings,
  setSettingOptimistic,
} from "./settings.js";
import {
  $,
  btn,
  entries,
  esc,
  facts,
  icon,
  label,
  navNames,
  openDialog,
  task,
  tiny,
  toast,
} from "./ui.js";

export const agentPrefs = { provider: null, models: {}, review: false };
export const conversations = {};
export let homeChat = [];

const ENGINE_PREF_KEY = "cad_workshop_default_engine";
const MODEL_PREF_KEY = "cad_workshop_default_model";
const MODEL_ROLES_KEY = "cad_workshop_model_roles";
const PROBED_MODELS_KEY = "cad_workshop_probed_models";

const DEFAULT_ROLES = {
  design_chat: { engine: "offline", model: null },
  design_image: { engine: "grounded3d", model: null },
  studio_cad: { engine: "offline", model: null },
  design_vision: { engine: "offline", model: null },
};

const PREFIX_GROUP_LABELS = {
  openai: "OpenAI",
  google: "Google",
  anthropic: "Anthropic",
  openrouter: "OpenRouter",
  "opencode-go": "OpenCode Go",
  "console-google": "Console · Google",
  "console-openrouter": "Console · OpenRouter",
  "console-vercel-ai-gateway": "Vercel AI Gateway",
  opencode: "OpenCode",
};

let agentState = null;
const sessionConsentedProviders = new Set();

function hasSessionConsent(provider) {
  if (!provider || provider === "offline") return false;
  return (
    sessionConsentedProviders.has(provider) ||
    Boolean(agentState?.consented_providers?.includes(provider))
  );
}

function recordProviderConsent(provider) {
  if (!provider || provider === "offline") return;
  sessionConsentedProviders.add(provider);
  if (agentState) {
    const list = (agentState.consented_providers ??= []);
    if (!list.includes(provider)) list.push(provider);
  }
}

function readStorageJson(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : fallback;
  } catch {
    return fallback;
  }
}

function writeStorageJson(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {}
}

function normalizeRoleEntry(role, entry) {
  const def = DEFAULT_ROLES[role] || { engine: "offline", model: null };
  const eng =
    entry && typeof entry.engine === "string" && entry.engine.trim()
      ? entry.engine.trim()
      : def.engine;
  let mod =
    eng !== "offline" &&
    eng !== "grounded3d" &&
    entry &&
    typeof entry.model === "string" &&
    entry.model.trim()
      ? entry.model.trim()
      : null;
  if (role === "design_image" && eng === "gemini" && mod === "gemini-nano-banana-2.1") {
    mod = "gemini-nano-banana-3";
  } else if (role === "design_image" && eng === "openai" && mod === "gpt-image-1") {
    mod = "gpt-image-2.6-flare";
  }
  if (eng === "gemini" && role !== "design_image" && mod === "gemini-4-helium") {
    mod = "gemini-helium";
  }
  return { engine: eng, model: mod };
}

export function getModelRoles() {
  if (isSettingsHydrated()) {
    return {
      design_chat: normalizeRoleEntry("design_chat", getSetting("ai_roles.design_chat")),
      design_image: normalizeRoleEntry("design_image", getSetting("ai_roles.design_image")),
      studio_cad: normalizeRoleEntry("studio_cad", getSetting("ai_roles.studio_cad")),
      design_vision: normalizeRoleEntry("design_vision", getSetting("ai_roles.design_vision")),
    };
  }
  const stored = readStorageJson(MODEL_ROLES_KEY, null);
  if (stored) {
    return {
      design_chat: normalizeRoleEntry("design_chat", stored.design_chat),
      design_image: normalizeRoleEntry("design_image", stored.design_image),
      studio_cad: normalizeRoleEntry("studio_cad", stored.studio_cad),
      design_vision: normalizeRoleEntry("design_vision", stored.design_vision),
    };
  }
  let legacyEngine = "";
  let legacyModel = "";
  try {
    legacyEngine = localStorage.getItem(ENGINE_PREF_KEY) || "";
    legacyModel = localStorage.getItem(MODEL_PREF_KEY) || "";
  } catch {}
  const chatEntry = legacyEngine
    ? normalizeRoleEntry("design_chat", {
        engine: legacyEngine,
        model: legacyModel || null,
      })
    : { ...DEFAULT_ROLES.design_chat };
  const cadEntry = legacyEngine
    ? normalizeRoleEntry("studio_cad", {
        engine: legacyEngine,
        model: legacyModel || null,
      })
    : { ...DEFAULT_ROLES.studio_cad };
  return {
    design_chat: chatEntry,
    design_image: { ...DEFAULT_ROLES.design_image },
    studio_cad: cadEntry,
    design_vision: { ...DEFAULT_ROLES.design_vision },
  };
}

export function getRoleConfig(role) {
  const roles = getModelRoles();
  return roles[role] || { engine: "offline", model: null };
}

export function setRoleConfig(role, engine, model = null) {
  if (!Object.hasOwn(DEFAULT_ROLES, role)) {
    return { engine: "offline", model: null };
  }
  const roles = getModelRoles();
  const entry = normalizeRoleEntry(role, { engine, model });
  roles[role] = entry;
  writeStorageJson(MODEL_ROLES_KEY, roles);

  if (role === "studio_cad") {
    agentPrefs.provider = entry.engine;
    if (entry.model) agentPrefs.models[entry.engine] = entry.model;
  }
  if (role === "design_chat") {
    try {
      localStorage.setItem(ENGINE_PREF_KEY, entry.engine);
      if (entry.model) localStorage.setItem(MODEL_PREF_KEY, entry.model);
      else localStorage.removeItem(MODEL_PREF_KEY);
    } catch {}
  }
  if (isSettingsHydrated()) {
    setSettingOptimistic(`ai_roles.${role}`, entry);
  }
  return entry;
}

export function resetModelRoles() {
  const fresh = {
    design_chat: { ...DEFAULT_ROLES.design_chat },
    design_image: { ...DEFAULT_ROLES.design_image },
    studio_cad: { ...DEFAULT_ROLES.studio_cad },
    design_vision: { ...DEFAULT_ROLES.design_vision },
  };
  writeStorageJson(MODEL_ROLES_KEY, fresh);
  try {
    localStorage.setItem(ENGINE_PREF_KEY, "offline");
    localStorage.removeItem(MODEL_PREF_KEY);
  } catch {}
  agentPrefs.provider = "offline";
  if (isSettingsHydrated()) {
    resetSettings({ category: "ai_roles" }).catch(() => null);
  }
  return fresh;
}

export function getCachedProbedModels(engineId) {
  const allCached = readStorageJson(PROBED_MODELS_KEY, {});
  const rec = allCached && typeof allCached[engineId] === "object" ? allCached[engineId] : null;
  if (!rec) return { models: [], default_model: "", labels: {} };
  const models = Array.isArray(rec.models)
    ? rec.models.filter((m) => typeof m === "string" && m.trim())
    : [];
  const default_model =
    typeof rec.default_model === "string" ? rec.default_model.trim() : "";
  const labels =
    rec.labels && typeof rec.labels === "object" ? { ...rec.labels } : {};
  const vision_models = Array.isArray(rec.vision_models)
    ? rec.vision_models.filter((id) => models.includes(id))
    : null;
  return { models, default_model, labels, vision_models };
}

export function cacheProbedModels(engineId, probeRes) {
  if (!engineId || !probeRes?.ok) return;
  const models = Array.isArray(probeRes.models)
    ? probeRes.models
        .map((m) => (typeof m === "string" ? m : String(m?.id || m?.name || "")))
        .filter(Boolean)
    : [];
  const rawLabels = probeRes.model_labels;
  const labels = {};
  if (rawLabels && typeof rawLabels === "object") {
    for (const [k, v] of Object.entries(rawLabels)) {
      if (typeof k === "string" && k && typeof v === "string" && v.trim()) {
        labels[k] = v.trim().slice(0, 120);
      }
    }
  }
  if (Array.isArray(probeRes.models)) {
    for (const m of probeRes.models) {
      if (m && typeof m === "object" && typeof m.id === "string" && m.id && typeof m.name === "string" && m.name.trim() && !labels[m.id]) {
        labels[m.id] = m.name.trim().slice(0, 120);
      }
    }
  }
  const allCached = readStorageJson(PROBED_MODELS_KEY, {});
  allCached[engineId] = {
    models,
    default_model:
      typeof probeRes.default_model === "string"
        ? probeRes.default_model.trim()
        : models[0] || "",
    labels,
    vision_models: probeRes.vision_models ?? null,
    ts: Date.now(),
  };
  writeStorageJson(PROBED_MODELS_KEY, allCached);
}

function hasExplicitStudioPref() {
  if (isSettingsHydrated()) {
    const cadRole = getSetting("ai_roles.studio_cad");
    if (cadRole?.engine && cadRole.engine !== "offline") return true;
  }
  const stored = readStorageJson(MODEL_ROLES_KEY, null);
  if (stored?.studio_cad?.engine && stored.studio_cad.engine !== "offline") return true;
  try {
    return Boolean(localStorage.getItem(ENGINE_PREF_KEY));
  } catch {
    return false;
  }
}

onSettingsChange(({ changedKeys }) => {
  if (changedKeys.includes("ai_roles.studio_cad")) {
    const pref = getRoleConfig("studio_cad");
    agentPrefs.provider = pref.engine || "offline";
    if (pref.model) agentPrefs.models[pref.engine] = pref.model;
  }
});

export function getDefaultEnginePref() {
  return getRoleConfig("design_chat");
}

export function setDefaultEnginePref(engine, model = null) {
  if (!engine) {
    try {
      localStorage.removeItem(ENGINE_PREF_KEY);
      localStorage.removeItem(MODEL_PREF_KEY);
      localStorage.removeItem(MODEL_ROLES_KEY);
    } catch {}
    agentPrefs.provider = "offline";
    return { engine: "offline", model: null };
  }
  setRoleConfig("studio_cad", engine, model);
  return setRoleConfig("design_chat", engine, model);
}

function isSubscriptionEngine(prov) {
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

function modelIdOf(m) {
  return typeof m === "string" ? m : String(m?.id || m?.name || "");
}

function modelLabelOf(m, labelsMap = null) {
  if (typeof m === "string") {
    return labelsMap?.[m] || m;
  }
  return String(m?.name || m?.id || "");
}

export function formatShortModelLabel(modelId, labelsMap = null) {
  if (!modelId || typeof modelId !== "string") return "";
  const rawLabel = labelsMap?.[modelId];
  if (rawLabel && typeof rawLabel === "string") {
    const parts = rawLabel.split(" / ");
    return parts.length >= 2 ? parts.slice(-1)[0].trim() : rawLabel.trim();
  }
  const slashIdx = modelId.lastIndexOf("/");
  return slashIdx >= 0 ? modelId.slice(slashIdx + 1) : modelId;
}

function groupNameForModelId(modelId) {
  const slashIdx = modelId.indexOf("/");
  if (slashIdx <= 0) return "Models";
  const prefix = modelId.slice(0, slashIdx);
  if (Object.hasOwn(PREFIX_GROUP_LABELS, prefix)) {
    return PREFIX_GROUP_LABELS[prefix];
  }
  return prefix
    .replace(/^console-/, "")
    .replace(/-/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function renderModelOptionsHtml(
  _engineId,
  models,
  selectedModel,
  labelsMap = {},
) {
  const list = Array.isArray(models) ? models : [];
  if (!list.length) return "";
  const hasSlashes = list.some((m) => modelIdOf(m).includes("/"));
  if (list.length <= 15 || !hasSlashes) {
    return list
      .map((m) => {
        const mid = modelIdOf(m);
        if (!mid) return "";
        const mlbl = modelLabelOf(m, labelsMap);
        return `<option value="${esc(mid)}" ${mid === selectedModel ? "selected" : ""}>${esc(mlbl)}</option>`;
      })
      .join("");
  }

  const groups = new Map();
  for (const m of list) {
    const mid = modelIdOf(m);
    if (!mid) continue;
    const grp = groupNameForModelId(mid);
    if (!groups.has(grp)) groups.set(grp, []);
    const rawLbl = modelLabelOf(m, labelsMap);
    const shortLbl =
      rawLbl && rawLbl !== mid
        ? rawLbl.replace(/^(?:Default\s*\/\s*)?(?:Google|OpenRouter|Vercel AI Gateway|OpenCode Go)\s*\/\s*/i, "")
        : formatShortModelLabel(mid);
    groups.get(grp).push({ id: mid, label: shortLbl || mid });
  }

  return [...groups.entries()]
    .map(
      ([grp, items]) =>
        `<optgroup label="${esc(grp)}">${items
          .map(
            (it) =>
              `<option value="${esc(it.id)}" ${it.id === selectedModel ? "selected" : ""}>${esc(it.label)}</option>`,
          )
          .join("")}</optgroup>`,
    )
    .join("");
}

function mergedEngines(state) {
  const base = Array.isArray(state?.providers) ? [...state.providers] : [];
  const engines = Array.isArray(state?.engines) ? state.engines : [];
  for (const eng of engines) {
    if (!eng?.id) continue;
    const hydrated = { ...eng };
    if (
      !state?.demo &&
      isSubscriptionEngine(hydrated) &&
      hydrated.installed &&
      hydrated.ready
    ) {
      const cached = getCachedProbedModels(hydrated.id);
      if ((!Array.isArray(hydrated.models) || !hydrated.models.length) && cached.models.length) {
        hydrated.models = cached.models;
        if (!hydrated.default_model) hydrated.default_model = cached.default_model;
      }
      if (
        (!hydrated.model_labels || !Object.keys(hydrated.model_labels).length) &&
        Object.keys(cached.labels).length
      ) {
        hydrated.model_labels = { ...cached.labels };
      }
    }
    const idx = base.findIndex((p) => p.id === hydrated.id);
    if (idx >= 0) {
      base[idx] = {
        ...base[idx],
        ...hydrated,
        ...(base[idx]?.model_labels || hydrated.model_labels
          ? {
              model_labels: {
                ...(base[idx]?.model_labels || {}),
                ...(hydrated.model_labels || {}),
              },
            }
          : {}),
      };
    } else {
      base.push(hydrated);
    }
  }
  return base;
}

function applyDefaultEnginePref(state) {
  if (!state || agentPrefs.provider !== null || !hasExplicitStudioPref()) return;
  const pref = getRoleConfig("studio_cad");
  if (pref.engine === "offline") {
    agentPrefs.provider = "offline";
    return;
  }
  const match = mergedEngines(state).find((x) => x.id === pref.engine);
  if (match && match.ready && (!state.demo || !match.remote)) {
    agentPrefs.provider = pref.engine;
    if (pref.model) agentPrefs.models[pref.engine] = pref.model;
  }
}

export function clearHomeChat() {
  homeChat = [];
}

export function setAgentState(next) {
  agentState = next;
  if (!next) {
    sessionConsentedProviders.clear();
  } else if (Array.isArray(next.consented_providers)) {
    for (const prov of next.consented_providers) {
      if (typeof prov === "string" && prov) sessionConsentedProviders.add(prov);
    }
  }
  applyDefaultEnginePref(next);
}

export function getAgentState() {
  return agentState;
}

export function fallbackAgentState(db) {
  const ollamaDefault = db?.model || "qwen3:4b";
  return {
    store_name: "Credential store",
    store_available: false,
    demo: Boolean(db?.demo),
    default_provider: db?.model ? "ollama" : "offline",
    consented_providers: [],
    providers: [
      {
        id: "offline",
        name: "Offline commands",
        remote: false,
        ready: true,
        saved: false,
        models: [],
        default_model: null,
        detail:
          "Runs deterministic local dimension, template, capability, and machine queries without sending text to any model.",
      },
      {
        id: "ollama",
        name: "Local Ollama",
        remote: false,
        ready: Boolean(db?.model),
        saved: false,
        models: [ollamaDefault],
        default_model: ollamaDefault,
        detail:
          "Runs locally against 127.0.0.1:11434 with a verified local model:tag.",
      },
    ],
  };
}

export const currentAgentState = (db) => agentState || fallbackAgentState(db);
export const providerList = (db) => mergedEngines(currentAgentState(db));
export const providerInfo = (id, db) =>
  providerList(db).find((x) => x.id === id) || providerList(db)[0];

export const activeProviderId = (preferred, db) => {
  const state = currentAgentState(db);
  const list = providerList(db);
  let chosen = preferred || agentPrefs.provider;
  if (!chosen && hasExplicitStudioPref()) {
    const pref = getRoleConfig("studio_cad");
    if (pref.engine === "offline") return "offline";
    const match = list.find((x) => x.id === pref.engine);
    if (match && match.ready && (!state.demo || !match.remote)) {
      chosen = pref.engine;
      if (pref.model && !agentPrefs.models[pref.engine]) {
        agentPrefs.models[pref.engine] = pref.model;
      }
    }
  }
  if (chosen && list.some((x) => x.id === chosen)) return chosen;
  const def = state.default_provider || "offline";
  return list.some((x) => x.id === def) ? def : "offline";
};

export const getProviderDefault = (id, db) => {
  const p = providerInfo(id, db);
  const first = p?.models?.length ? modelIdOf(p.models[0]) : "";
  return p?.default_model || first || (id === "ollama" ? "qwen3:4b" : "");
};

export const isKeyError = (msg) =>
  /\b(api keys?|save a key|credential store|provider failed|refused|unauthorized|denied|rejected|different provider|access)\b/i.test(
    String(msg || ""),
  );

export function agentControlsHtml(prefix) {
  const clearId = prefix === "design" ? "clearChat" : prefix + "Clear";
  return `<div class="agentControls">
    <select id="${prefix}Provider" aria-label="AI provider"></select>
    <select id="${prefix}Model" aria-label="AI model" hidden></select>
    <button type="button" id="${prefix}LoadModels" class="loadModelsBtn" hidden>Load models</button>
    <input id="${prefix}Ollama" type="text" list="${prefix}OllamaList" aria-label="Local Ollama model and tag" placeholder="qwen3:4b" spellcheck="false" autocomplete="off" hidden>
    <datalist id="${prefix}OllamaList"></datalist>
    <button type="button" id="${prefix}Keys" class="keysLink"></button>
    <label class="row agentToggle"><input type="checkbox" id="${prefix}Review" ${agentPrefs.review ? "checked" : ""}><span>Review prompt</span></label>
    <button type="button" id="${clearId}" class="clearBtn">Clear</button>
  </div>
  <p id="${prefix}AgentHint" class="agentHint" role="status"></p>`;
}

export function syncAgentControls(prefix, { db, go }) {
  const providerEl = $("#" + prefix + "Provider");
  const modelEl = $("#" + prefix + "Model");
  const loadModelsBtn = $("#" + prefix + "LoadModels");
  const ollamaEl = $("#" + prefix + "Ollama");
  const listEl = $("#" + prefix + "OllamaList");
  const keysBtn = $("#" + prefix + "Keys");
  const hintEl = $("#" + prefix + "AgentHint");
  const reviewEl = $("#" + prefix + "Review");
  if (!providerEl) return;

  const state = currentAgentState(db);
  const list = providerList(db);
  const selId = activeProviderId(agentPrefs.provider, db);
  providerEl.innerHTML = list
    .map((prov) => {
      let suffix = "";
      let displayName = prov.name || prov.id;
      if (prov.id === "offline") suffix = "Local";
      else if (prov.id === "ollama")
        suffix = prov.ready ? "Local AI" : "Not detected";
      else if (isSubscriptionEngine(prov)) {
        if (prov.id === "opencode") displayName = "OpenCode";
        else if (prov.id === "codex") displayName = "Codex";
        if (state.demo) suffix = "Personal only";
        else if (!prov.installed) suffix = "Not detected";
        else if (!prov.ready) suffix = "Sign in required";
        else suffix = prov.id === "codex" ? "ChatGPT Sub" : "Subscription";
      } else if (state.demo) suffix = "Personal only";
      else suffix = prov.saved ? "Key saved" : "No key";
      return `<option value="${esc(prov.id)}" ${prov.id === selId ? "selected" : ""}>${esc(displayName)} · ${esc(suffix)}</option>`;
    })
    .join("");
  providerEl.value = selId;

  const pInfo = providerInfo(selId, db);
  if (selId === "offline") {
    if (modelEl) modelEl.hidden = true;
    if (loadModelsBtn) loadModelsBtn.hidden = true;
    if (ollamaEl) ollamaEl.hidden = true;
  } else if (selId === "ollama") {
    if (modelEl) modelEl.hidden = true;
    if (loadModelsBtn) loadModelsBtn.hidden = true;
    if (ollamaEl) {
      ollamaEl.hidden = false;
      const models = pInfo?.models?.length
        ? pInfo.models.map(modelIdOf).filter(Boolean)
        : ["qwen3:4b"];
      if (listEl) {
        listEl.innerHTML = models
          .map((m) => `<option value="${esc(m)}">`)
          .join("");
      }
      if (!ollamaEl.value && document.activeElement !== ollamaEl) {
        ollamaEl.value =
          agentPrefs.models.ollama ||
          pInfo?.default_model ||
          models[0] ||
          "qwen3:4b";
      }
    }
  } else {
    if (ollamaEl) ollamaEl.hidden = true;
    const rawModels = Array.isArray(pInfo?.models) ? pInfo.models : [];
    const modelIds = rawModels.map(modelIdOf).filter(Boolean);
    if (modelEl) {
      modelEl.hidden = !rawModels.length;
      const chosenModel =
        agentPrefs.models[selId] && modelIds.includes(agentPrefs.models[selId])
          ? agentPrefs.models[selId]
          : pInfo?.default_model || modelIds[0] || "";
      modelEl.innerHTML = renderModelOptionsHtml(
        selId,
        rawModels,
        chosenModel,
        pInfo?.model_labels || {},
      );
      if (chosenModel) modelEl.value = chosenModel;
    }
    if (loadModelsBtn) {
      loadModelsBtn.hidden = !(
        isSubscriptionEngine(pInfo) &&
        !state.demo &&
        pInfo?.ready &&
        !modelIds.length
      );
    }
  }

  if (reviewEl) reviewEl.checked = Boolean(agentPrefs.review);

  if (keysBtn) {
    keysBtn.innerHTML = `${icon("settings")}<span>Settings</span>`;
  }

  if (hintEl) {
    if (selId === "offline") {
      hintEl.textContent = "Offline commands · No model or network calls.";
    } else if (selId === "ollama") {
      hintEl.textContent = pInfo?.ready
        ? "Local Ollama on 127.0.0.1:11434 · Review prompt before first send."
        : pInfo?.detail || "Install Ollama and pull a local model:tag.";
    } else if (isSubscriptionEngine(pInfo)) {
      const subName =
        pInfo?.id === "codex"
          ? "Codex"
          : pInfo?.id === "opencode"
            ? "OpenCode"
            : pInfo?.name || selId;
      if (state.demo) {
        hintEl.textContent =
          "Subscription AI engines require a personal session without --demo.";
      } else if (!pInfo?.ready) {
        const msg =
          pInfo?.detail ||
          pInfo?.setup_hint ||
          `${subName} is not connected on this computer.`;
        hintEl.innerHTML = `${esc(msg)} <button type="button" class="linkBtn" data-jump="keys" data-section="subEnginesCard">Open Subscriptions</button>`;
      } else if (!pInfo?.models?.length) {
        hintEl.innerHTML = `Subscription route · Click Load models to choose a ${esc(subName)} model, or manage defaults in <button type="button" class="linkBtn" data-jump="keys" data-section="modelRolesCard">Settings</button>`;
      } else {
        hintEl.innerHTML = `Subscription route · ${esc(pInfo.detail || "Isolated read-only turn via your local subscription login.")} <button type="button" class="linkBtn" data-jump="keys" data-section="subEnginesCard">Settings</button>`;
      }
    } else if (state.demo) {
      hintEl.textContent =
        "Cloud API keys require a personal session without --demo.";
    } else if (!pInfo?.saved) {
      hintEl.innerHTML = `No key saved for ${esc(pInfo?.name || selId)}. <button type="button" class="linkBtn" data-jump="keys" data-section="keyStore">Open API keys</button>`;
    } else {
      hintEl.textContent = `${pInfo.name} key saved · Requests require confirmation and may incur charges.`;
    }
    hintEl.querySelectorAll("[data-jump]").forEach((el) => {
      el.onclick = () => go(el.dataset.jump, null, el.dataset.section);
    });
  }
}

export function bindAgentControls(prefix, { onClear, db, go }) {
  const providerEl = $("#" + prefix + "Provider");
  const modelEl = $("#" + prefix + "Model");
  const loadModelsBtn = $("#" + prefix + "LoadModels");
  const ollamaEl = $("#" + prefix + "Ollama");
  const reviewEl = $("#" + prefix + "Review");
  const keysBtn = $("#" + prefix + "Keys");
  const clearBtn = $(
    "#" + (prefix === "design" ? "clearChat" : prefix + "Clear"),
  );

  if (providerEl) {
    providerEl.onchange = () => {
      const nextProv = providerEl.value;
      agentPrefs.provider = nextProv;
      if (ollamaEl && nextProv === "ollama") {
        const pInfo = providerInfo("ollama", db);
        ollamaEl.value =
          agentPrefs.models.ollama || pInfo?.default_model || "qwen3:4b";
      }
      const pInfo = providerInfo(nextProv, db);
      const chosenModel =
        nextProv === "offline"
          ? null
          : nextProv === "ollama"
            ? ollamaEl?.value || pInfo?.default_model || "qwen3:4b"
            : agentPrefs.models[nextProv] ||
              pInfo?.default_model ||
              modelIdOf(pInfo?.models?.[0]) ||
              null;
      setRoleConfig("studio_cad", nextProv, chosenModel);
      syncAgentControls(prefix, { db, go });
    };
  }
  if (modelEl) {
    modelEl.onchange = () => {
      if (providerEl) {
        agentPrefs.models[providerEl.value] = modelEl.value;
        setRoleConfig("studio_cad", providerEl.value, modelEl.value);
      }
    };
  }
  if (loadModelsBtn) {
    loadModelsBtn.onclick = async () => {
      const provId = providerEl?.value;
      if (!provId || loadModelsBtn.disabled) return;
      const orig = loadModelsBtn.textContent;
      loadModelsBtn.disabled = true;
      loadModelsBtn.textContent = "Loading…";
      try {
        const res = await api("agent", { action: "models", provider: provId });
        if (res?.ok) {
          cacheProbedModels(provId, res);
          if (agentState) {
            const targetList = Array.isArray(agentState.engines)
              ? agentState.engines
              : [];
            const row = targetList.find((x) => x && x.id === provId);
            if (row) {
              row.models = Array.isArray(res.models) ? res.models : [];
              row.default_model = res.default_model || row.models[0] || "";
              row.model_labels = res.model_labels || {};
              row.ready = true;
            }
          }
          const picked =
            agentPrefs.models[provId] ||
            res.default_model ||
            modelIdOf(res.models?.[0]) ||
            null;
          if (picked) {
            agentPrefs.models[provId] = picked;
            setRoleConfig("studio_cad", provId, picked);
          }
          toast(
            `Loaded ${res.models?.length || 0} model${res.models?.length === 1 ? "" : "s"} for ${provId}.`,
          );
        } else {
          toast(res?.detail || "Could not load models.");
        }
      } catch (err) {
        toast(err.message || "Could not load models.");
      } finally {
        if (loadModelsBtn.isConnected) {
          loadModelsBtn.disabled = false;
          loadModelsBtn.textContent = orig;
        }
        syncAgentControls(prefix, { db, go });
      }
    };
  }
  if (ollamaEl) {
    ollamaEl.oninput = () => {
      agentPrefs.models.ollama = ollamaEl.value;
      if (providerEl?.value === "ollama") {
        setRoleConfig("studio_cad", "ollama", ollamaEl.value);
      }
    };
  }
  if (reviewEl) {
    reviewEl.onchange = () => {
      agentPrefs.review = reviewEl.checked;
    };
  }
  if (keysBtn) keysBtn.onclick = () => go("keys", null, "modelRolesCard");
  if (clearBtn) clearBtn.onclick = onClear;
  syncAgentControls(prefix, { db, go });
}

export function renderThreadHtml(chat, emptyHtml, db) {
  if (!chat.length) return emptyHtml;
  return chat
    .map((r, idx) => {
      if (r.role === "user") return `<p class="user">${esc(r.content)}</p>`;
      if (r.pending) {
        const statusHtml = r.statusNote
          ? `<span class="msgMeta">${esc(r.statusNote)}</span>`
          : "";
        const stopHtml = r.canStop
          ? `<div class="msgActions"><button type="button" class="stopTurnBtn" data-stop-turn="${esc(r.turnId || "")}" ${r.stopRequested ? "disabled" : ""}>${r.stopRequested ? "Stopping…" : "Stop"}</button></div>`
          : "";
        return `<div class="msg pendingMsg">${statusHtml}<p>${esc(r.content)}</p>${stopHtml}</div>`;
      }
      const metaHtml =
        r.providerName && !r.error
          ? `<span class="msgMeta">${esc(r.providerName)}${r.model ? ` · ${esc(r.model)}` : ""}</span>`
          : "";
      const changesHtml =
        r.changes && entries(r.changes).length
          ? `<div class="cmdChips">${entries(r.changes)
              .map(([k, v]) => `<code class="cmdChip">${esc(k)} = ${esc(v)}</code>`)
              .join("")}</div>`
          : "";
      let proposalHtml = "";
      if (r.create_project) {
        const cp = r.create_project;
        const exists = db.projects.some((x) => x.name === cp.name);
        const specs = [
          `Template: ${label(cp.kind)}`,
          cp.part && `Part: ${label(cp.part)}`,
          cp.fastener && `Fastener: ${cp.fastener}`,
          cp.units && `Units: ${cp.units}`,
          cp.family && `Family: ${label(cp.family)}`,
        ].filter(Boolean);
        proposalHtml = `<div class="agentProposal">
          <div class="row">
            <strong>${esc(cp.name)}</strong>
            <span class="grow"></span>
            <span class="tag good">${label(cp.kind)}</span>
          </div>
          <p class="proposalMeta">${specs.map((s) => `<span>${esc(s)}</span>`).join(" · ")}</p>
          <div class="row proposalActions">
            ${
              exists
                ? `<button type="button" class="primary openProposalBtn" data-open-project="${esc(cp.name)}">${icon("design")}Open in Design</button>`
                : `<button type="button" class="primary createProposalBtn" data-proposal="${idx}">${icon("plus")}Create &amp; build</button>`
            }
          </div>
        </div>`;
      }
      const actionButtons = [
        r.keyHint
          ? `<button type="button" class="jumpBtn" data-jump="keys" data-section="keyStore">${icon("keys")}Open API keys</button>`
          : "",
        r.next_tab && Object.hasOwn(navNames, r.next_tab)
          ? `<button type="button" class="jumpBtn" data-jump="${esc(r.next_tab)}">Open ${esc(navNames[r.next_tab])}</button>`
          : "",
      ]
        .filter(Boolean)
        .join("");
      const cmdHtml =
        Array.isArray(r.commands) && r.commands.length
          ? `<div class="cmdChips">${r.commands.map((c) => `<code class="cmdChip">${esc(c)}</code>`).join("")}</div>`
          : "";
      const actionsHtml =
        actionButtons || cmdHtml
          ? `<div class="msgActions">${actionButtons ? `<div class="row">${actionButtons}</div>` : ""}${cmdHtml}</div>`
          : "";
      return `<div class="msg${r.error ? " notice errorMsg" : ""}">${metaHtml}<p>${esc(r.content)}</p>${changesHtml}${proposalHtml}${actionsHtml}</div>`;
    })
    .join("");
}

export function bindThreadActions(node, chat, { go, refresh }) {
  if (!node) return;
  node.querySelectorAll("[data-jump]").forEach((el) => {
    el.onclick = () => go(el.dataset.jump, null, el.dataset.section);
  });
  node.querySelectorAll("[data-open-project]").forEach((el) => {
    el.onclick = () => go("design", el.dataset.openProject);
  });
  node.querySelectorAll("[data-stop-turn]").forEach((el) => {
    el.onclick = () => {
      const targetId = el.dataset.stopTurn;
      const row = chat.find(
        (x) => x.pending && (!targetId || x.turnId === targetId),
      );
      row?.onStop?.();
    };
  });
  node.querySelectorAll("[data-proposal]").forEach((el) => {
    el.onclick = task(async () => {
      const cp = chat[Number(el.dataset.proposal)]?.create_project;
      if (!cp?.kind || !cp?.name) return;
      const spec = { kind: cp.kind, name: cp.name };
      for (const k of ["part", "fastener", "units", "family"]) {
        if (cp[k]) spec[k] = cp[k];
      }
      const orig = el.innerHTML;
      el.textContent = "Building…";
      try {
        const created = await api("new", spec);
        await api("build", {}, created);
        await refresh(created.name, "design", true);
        toast(`Created and built ${created.name}.`);
      } finally {
        if (el.isConnected) el.innerHTML = orig;
      }
    });
  });
}

export function reviewAgentDialog(r, p, { firstTime = false } = {}) {
  const cs = r.context_summary || {};
  const skillsList =
    Array.isArray(cs.skills) && cs.skills.length ? cs.skills.join(", ") : "None";
  const projectLabel = cs.project
    ? `${cs.project}${cs.kind ? ` (${cs.kind})` : ""}`
    : "Studio Home";
  const bytesText = Number.isFinite(cs.prompt_bytes)
    ? `${cs.prompt_bytes} bytes`
    : "Preview";
  const isSubscription = isSubscriptionEngine({
    id: r.provider,
    category: r.category,
    auth_route: r.auth_route,
  });
  const descText = isSubscription
    ? "Runs one isolated turn via your local OpenCode/Codex subscription login (read-only context, zero file/shell tool access)."
    : r.remote
      ? "Sends one bounded request using your saved API key. May incur provider charges."
      : "Runs one local request against 127.0.0.1:11434 with your installed Ollama model.";

  const html = `<div class="row">
    <h1 class="dialogTitle" id="reviewAgentTitle">Review AI request</h1>
    <div class="grow"></div>
    ${tiny("cancelAgentTop", "Close", "close")}
  </div>
  ${firstTime ? `<p class="minor"><strong>First-time confirmation for this session</strong></p>` : ""}
  <p><strong>${esc(r.provider_name || r.provider)} · ${esc(r.model || "")}</strong></p>
  <p>${esc(descText)}</p>
  ${facts({
    Mode: label(cs.mode || (p ? "design" : "home")),
    Context: projectLabel,
    Skills: skillsList,
    History: `${cs.history_turns ?? 0} turn${cs.history_turns === 1 ? "" : "s"}`,
    "Prompt size": bytesText,
  })}
  <details class="promptDetails">
    <summary>Prompt preview (${esc(bytesText)})</summary>
    <pre class="editPrompt">${esc(r.prompt_preview || "")}</pre>
  </details>
  <label class="row rememberRow">
    <input type="checkbox" id="rememberConsent">
    <span>Allow for this session</span>
  </label>
  <div class="row dialogActions">
    ${btn("cancelAgent", "Cancel")}
    ${btn("sendAgent", `Send to ${esc(r.provider_name || r.provider)}`, "send", "primary")}
  </div>`;

  return new Promise((resolve) => {
    let settled = false;
    const finish = (confirmed) => {
      if (settled) return;
      settled = true;
      const remember = Boolean($("#rememberConsent")?.checked);
      if (!confirmed) {
        api("agent", { action: "cancel", challenge: r.challenge }, p).catch(
          () => {},
        );
      }
      const dlg = $("#dialog");
      if (dlg?.open) dlg.close(confirmed ? "confirm" : "cancel");
      resolve({ confirmed, remember });
    };
    openDialog(html, {
      closedBy: "closerequest",
      labelledBy: "reviewAgentTitle",
      onClose: () => finish(false),
    });
    $("#cancelAgentTop").onclick = () => finish(false);
    $("#cancelAgent").onclick = () => finish(false);
    $("#sendAgent").onclick = () => finish(true);
  });
}

export async function submitAgent({
  p = null,
  chat,
  inputEl,
  submitBtn,
  providerEl,
  modelEl,
  ollamaEl,
  reviewEl,
  message,
  renderThread,
  onChanges,
  ticket,
  getGeneration,
  activeSkills,
  db,
}) {
  const cleanMsg = message.trim();
  if (!cleanMsg) return;
  const provider = providerEl?.value || "offline";
  const model =
    provider === "offline"
      ? null
      : provider === "ollama"
        ? (ollamaEl?.value || "").trim() || getProviderDefault("ollama", db)
        : (modelEl && !modelEl.hidden ? modelEl.value : "") ||
          agentPrefs.models[provider] ||
          getProviderDefault(provider, db);
  const review = Boolean(reviewEl?.checked);
  const history = chat
    .filter(
      (row) =>
        !row.local &&
        !row.error &&
        (row.role === "user" || row.role === "assistant"),
    )
    .slice(-8)
    .map((x) => ({
      role: x.role,
      content: String(x.content || "").slice(0, 4000),
    }));

  if (inputEl) {
    inputEl.disabled = true;
    inputEl.value = "";
  }
  if (submitBtn) submitBtn.disabled = true;

  const question = { role: "user", content: cleanMsg };
  chat.push(question);
  const alreadyConsented = provider === "offline" || (!review && hasSessionConsent(provider));
  const prepPending =
    provider !== "offline"
      ? {
          role: "assistant",
          content: !alreadyConsented && !review
            ? "Preparing first-time prompt review…"
            : review
              ? "Preparing prompt review…"
              : `Starting ${providerInfo(provider, db)?.name || provider}…`,
          local: true,
          pending: true,
        }
      : null;
  if (prepPending) chat.push(prepPending);
  renderThread();

  const removePrepPending = () => {
    if (!prepPending) return;
    const idx = chat.indexOf(prepPending);
    if (idx >= 0) chat.splice(idx, 1);
  };

  const applyResult = (r) => {
    if (r.local) question.local = true;
    chat.push({
      role: "assistant",
      content: r.reply ?? r.text ?? r.content ?? "",
      local: Boolean(r.local),
      provider: r.provider,
      providerName: r.provider_name,
      model: r.model,
      changes: r.changes,
      create_project: r.create_project,
      next_tab: r.next_tab,
      commands: r.commands,
    });
    if (ticket === getGeneration() && r.changes && onChanges) {
      onChanges(r.changes);
    }
  };

  const pushError = (err) => {
    question.local = true;
    const msg = err?.message || "Assistant request failed.";
    chat.push({
      role: "assistant",
      content: msg,
      local: true,
      error: true,
      keyHint: isKeyError(msg),
    });
  };

  const runAsyncTurn = async (turnMeta) => {
    const turnId = turnMeta.turn_id;
    let cursor = 0;
    let streamedText = "";
    let statusText = "";
    const pending = {
      role: "assistant",
      content: `Running ${turnMeta.provider_name || provider}…`,
      local: true,
      pending: true,
      turnId,
      canStop: true,
      stopRequested: false,
      statusNote: "",
      onStop: async () => {
        if (pending.stopRequested) return;
        pending.stopRequested = true;
        pending.statusNote = "Stopping…";
        renderThread();
        try {
          await api(
            "agent",
            { action: "interrupt", turn_id: turnId },
            null,
            { global: true },
          );
        } catch {}
      },
    };
    chat.push(pending);
    const alreadyConsented = provider === "offline" || (!review && hasSessionConsent(provider));
  const prepPending =
    provider !== "offline"
      ? {
          role: "assistant",
          content: !alreadyConsented && !review
            ? "Preparing first-time prompt review…"
            : review
              ? "Preparing prompt review…"
              : `Starting ${providerInfo(provider, db)?.name || provider}…`,
          local: true,
          pending: true,
        }
      : null;
  if (prepPending) chat.push(prepPending);
  renderThread();

  const removePrepPending = () => {
    if (!prepPending) return;
    const idx = chat.indexOf(prepPending);
    if (idx >= 0) chat.splice(idx, 1);
  };

    const removePending = () => {
      const idx = chat.indexOf(pending);
      if (idx >= 0) chat.splice(idx, 1);
    };

    try {
      while (ticket === getGeneration()) {
        await new Promise((resolve) => setTimeout(resolve, 250));
        if (ticket !== getGeneration()) {
          api("agent", { action: "interrupt", turn_id: turnId }, null, {
            global: true,
          }).catch(() => {});
          removePending();
          return;
        }
        const evRes = await api(
          "agent",
          { action: "events", turn_id: turnId, cursor },
          null,
          { abortKey: `agent:events:${turnId}` },
        );
        if (ticket !== getGeneration()) {
          api("agent", { action: "interrupt", turn_id: turnId }, null, {
            global: true,
          }).catch(() => {});
          removePending();
          return;
        }
        if (Number.isFinite(evRes?.cursor)) cursor = evRes.cursor;
        let changed = false;
        for (const ev of evRes?.events || []) {
          if (typeof ev === "string") {
            if (ev) {
              streamedText += ev;
              changed = true;
            }
            continue;
          }
          if (!ev || typeof ev !== "object") continue;
          const evType = String(ev.type || ev.kind || "").toLowerCase();
          if (
            evType === "status" ||
            evType === "progress" ||
            evType === "thinking" ||
            evType === "tool"
          ) {
            const nextStatus =
              ev.text || ev.message || ev.detail || ev.status || "";
            if (nextStatus && nextStatus !== statusText) {
              statusText = nextStatus;
              changed = true;
            }
          } else if (
            evType === "delta" ||
            evType === "text" ||
            evType === "chunk" ||
            evType === "assistant_delta" ||
            evType === "message_delta" ||
            typeof ev.delta === "string"
          ) {
            const chunk = ev.delta ?? ev.text ?? ev.content ?? "";
            if (chunk) {
              streamedText += chunk;
              changed = true;
            }
          } else if (typeof ev.text === "string" && ev.text) {
            streamedText += ev.text;
            changed = true;
          } else if (typeof ev.content === "string" && ev.content) {
            streamedText += ev.content;
            changed = true;
          } else if (typeof ev.message === "string" && ev.message) {
            if (ev.message !== statusText) {
              statusText = ev.message;
              changed = true;
            }
          }
        }
        if (changed) {
          pending.content =
            streamedText ||
            statusText ||
            `Running ${turnMeta.provider_name || provider}…`;
          pending.statusNote = streamedText && statusText ? statusText : "";
          renderThread();
        }
        const st = evRes?.status || "running";
        if (st === "done") {
          removePending();
          const finalRes = evRes.result || {};
          applyResult({
            provider: turnMeta.provider || provider,
            provider_name: turnMeta.provider_name,
            model: turnMeta.model || model,
            remote: turnMeta.remote,
            ...finalRes,
            content:
              finalRes.reply ??
              finalRes.text ??
              finalRes.content ??
              streamedText,
          });
          return;
        }
        if (st === "cancelled") {
          removePending();
          const partial = evRes.result || {};
          const text =
            partial.reply ??
            partial.text ??
            partial.content ??
            streamedText ??
            "";
          if (text || partial.changes || partial.create_project) {
            applyResult({
              provider: turnMeta.provider || provider,
              provider_name: turnMeta.provider_name,
              model: turnMeta.model || model,
              remote: turnMeta.remote,
              ...partial,
              reply: text ? `${text}\n\n(Stopped.)` : "Stopped.",
            });
          } else {
            chat.push({
              role: "assistant",
              content: "Stopped.",
              local: true,
              provider: turnMeta.provider || provider,
              providerName: turnMeta.provider_name,
              model: turnMeta.model || model,
            });
          }
          return;
        }
        if (st === "error") {
          removePending();
          if (
            evRes.result &&
            (evRes.result.reply || evRes.result.text || evRes.result.content)
          ) {
            applyResult({
              provider: turnMeta.provider || provider,
              provider_name: turnMeta.provider_name,
              model: turnMeta.model || model,
              remote: turnMeta.remote,
              ...evRes.result,
            });
          }
          pushError(
            new Error(
              evRes.error ||
                evRes.result?.error ||
                "Assistant request failed.",
            ),
          );
          return;
        }
      }
      removePending();
    } catch (err) {
      removePending();
      if (ticket === getGeneration()) pushError(err);
    }
  };

  try {
    const r = await api(
      "agent",
      {
        action: "prepare",
        provider,
        model,
        message: cleanMsg,
        history,
        skills: activeSkills,
        review,
      },
      p,
    );
    removePrepPending();
    if (ticket !== getGeneration()) return;
    if (r.turn_id) {
      await runAsyncTurn(r);
      return;
    }
    if (!r.challenge) {
      applyResult(r);
      return;
    }

    const challengedProvider = r.provider || provider;
    const skipDialog = !review && hasSessionConsent(challengedProvider);
    const choice = skipDialog
      ? { confirmed: true, remember: true }
      : await reviewAgentDialog(r, p, {
          firstTime: !review && !hasSessionConsent(challengedProvider),
        });
    if (ticket !== getGeneration()) return;
    if (!choice.confirmed) {
      if (chat[chat.length - 1] === question) chat.pop();
      if (inputEl && !inputEl.value) inputEl.value = cleanMsg;
      return;
    }

    const recordConsent = () => {
      if (choice.remember) {
        recordProviderConsent(challengedProvider);
      }
    };

    const useStartAction =
      isSubscriptionEngine({
        id: provider,
        category: r.category,
        auth_route: r.auth_route,
      }) || Boolean(r.supports_async);

    if (useStartAction) {
      const started = await api(
        "agent",
        {
          action: "start",
          challenge: r.challenge,
          remember: choice.remember,
        },
        p,
      );
      if (ticket !== getGeneration()) return;
      recordConsent();
      if (started?.turn_id) {
        await runAsyncTurn(started);
      } else {
        applyResult(started);
      }
      return;
    }

    const pending = {
      role: "assistant",
      content: `Waiting for ${r.provider_name || provider}…`,
      local: true,
      pending: true,
    };
    chat.push(pending);
    renderThread();

    try {
      const confirmed = await api(
        "agent",
        {
          action: "confirm",
          challenge: r.challenge,
          remember: choice.remember,
        },
        p,
      );
      if (chat[chat.length - 1] === pending) chat.pop();
      if (ticket !== getGeneration()) return;
      recordConsent();
      applyResult(confirmed);
    } catch (err) {
      if (chat[chat.length - 1] === pending) chat.pop();
      if (ticket === getGeneration()) pushError(err);
    }
  } catch (err) {
    removePrepPending();
    if (ticket === getGeneration()) pushError(err);
  } finally {
    if (inputEl) inputEl.disabled = false;
    if (submitBtn) submitBtn.disabled = false;
    if (ticket === getGeneration()) {
      renderThread();
      inputEl?.focus();
    }
  }
}
