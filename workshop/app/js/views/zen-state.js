// Shared state, constants, session cache, engine helpers, and formatting utilities for Zen Designer.

import {
  formatShortModelLabel,
  getCachedProbedModels,
  getRoleConfig,
} from "../agent.js";
import {
  hydrateEngineModels,
  isSubscriptionEngine,
  modelIdOf,
  normalizeImageModelId,
} from "../engines.js";
import { getSetting } from "../settings.js";
import { all, cloneJson, esc, fmtDims, icon, label } from "../ui.js";

export const STARTER_CHIPS = [
  "24 × 12 × 30 in wall cabinet, one right-hinged door and two adjustable shelves",
  "48 × 24 × 30 in desk with open knee space",
  "3 × 2 shelves for 27-gal black totes with yellow lids",
  "M6 mounting plate, 100 × 60 × 6 mm",
];

export const DEFAULT_FINISHES = [
  { id: "natural-birch", label: "Natural Birch", hex: "#d9be96" },
  { id: "warm-oak", label: "Warm Oak", hex: "#c49a6c" },
  { id: "walnut", label: "Walnut", hex: "#5c3d28" },
  { id: "pine", label: "Pine", hex: "#e0c292" },
  { id: "cedar", label: "Cedar", hex: "#b47548" },
  { id: "ash", label: "Ash", hex: "#d6bd94" },
  { id: "poplar", label: "Poplar", hex: "#d1c094" },
  { id: "maple", label: "Maple", hex: "#e3c698" },
  { id: "white", label: "White", hex: "#f2f1ed" },
  { id: "slate-blue", label: "Slate Blue", hex: "#4b6b88" },
  { id: "blue", label: "Blue", hex: "#2f5d8a" },
  { id: "navy", label: "Navy", hex: "#1f3a5c" },
  { id: "sage-green", label: "Sage Green", hex: "#6c8474" },
  { id: "matte-black", label: "Matte Black", hex: "#22252a" },
];

export const MAX_INTAKE_FILE_BYTES = 12 * 1024 * 1024;
export const ALLOWED_INTAKE_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "application/pdf",
  "image/svg+xml",
]);
export const EXT_TO_MIME = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  webp: "image/webp",
  pdf: "application/pdf",
  svg: "image/svg+xml",
};
export const DOMAIN_LABELS = {
  auto: "Auto-detect",
  wood: "Woodworking",
  part: "Mechanical Part",
  custom: "Custom 3D",
  profile: "2D Profile",
  plan: "Floor Plan",
};
export const DOMAIN_SELECT_OPTIONS = [
  ["auto", "Auto-detect"],
  ["wood", "Woodworking"],
  ["part", "Mechanical Part"],
  ["custom", "Custom 3D"],
  ["plan", "Floor Plan"],
];


export function zenIcon(kind) {
  const paths = {
    paperclip:
      "M21.44 11.05 12.25 20.24a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48",
    eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Zm10 3a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z",
    cube: "M12 2 3 7v10l9 5 9-5V7l-9-5Zm0 10L3 7m9 5 9-5m-9 5v10",
  };
  const d = paths[kind] || paths.cube;
  return `<svg width="16" height="16" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="${d}"/></svg>`;
}

export function resolveIntakeMime(file) {
  if (!file) return "";
  const rawType = String(file.type || "").trim().toLowerCase();
  const normType = rawType === "image/jpg" ? "image/jpeg" : rawType;
  if (ALLOWED_INTAKE_MIMES.has(normType)) return normType;
  const name = String(file.name || "").trim().toLowerCase();
  const dot = name.lastIndexOf(".");
  const ext = dot >= 0 ? name.slice(dot + 1) : "";
  return EXT_TO_MIME[ext] || "";
}

export function formatFileSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function formatDimInputVal(valueMm, units) {
  const n = Number(valueMm);
  if (!Number.isFinite(n)) return "";
  if (units === "in") return String(+Number(n / 25.4).toFixed(3));
  return String(+Number(n).toFixed(2));
}

export function parseDimInputToMm(rawVal, units) {
  const n = Number(rawVal);
  if (!Number.isFinite(n) || n <= 0) return null;
  return units === "in" ? n * 25.4 : n;
}

export function safeReferenceUrl(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (!trimmed) return "";
  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) return trimmed;
  return safeImageUrl(trimmed);
}

export function activeDomainOf(state, p) {
  return state?.spec?.domain || state?.intakeMeta?.domain || p?.kind || "wood";
}

export const FINISH_HEX_OVERRIDES = {
  walnut: "#5c3d28",
  "off-white": "#ebe7dc",
  "light-gray": "#b8c0c4",
  charcoal: "#3a4046",
  "cobalt-blue": "#2457a6",
  teal: "#2a7b76",
  "forest-green": "#2c5545",
  terracotta: "#b85d43",
  red: "#9e3229",
  yellow: "#d4a22a",
};

export const sessionCache = new Map();
let cachedEngines = [];
let cachedProviders = [];
let promotedHandOff = null;


export function getCachedCatalog() {
  return { engines: cachedEngines, providers: cachedProviders };
}
export function setCachedCatalog({ engines, providers }) {
  if (Array.isArray(engines) && engines.length) cachedEngines = [...engines];
  if (Array.isArray(providers) && providers.length) cachedProviders = [...providers];
}
export function getPromotedHandOff(name) {
  if (promotedHandOff?.name === name) {
    const out = promotedHandOff;
    promotedHandOff = null;
    return out;
  }
  return null;
}
export function setPromotedHandOff(val) {
  promotedHandOff = val;
}
export function sessionKeyFor(p) {
  return p?.name ? `project:${p.name}` : "__new__";
}

export function getSessionState(key, isDemo = false) {
  if (!sessionCache.has(key)) {
    const chatRole = getRoleConfig("design_chat");
    const imgRole = getRoleConfig("design_image");
    const initEngine =
      !isDemo && chatRole?.engine && chatRole.engine !== "offline"
        ? chatRole.engine
        : "offline";
    const initModel =
      initEngine !== "offline" ? chatRole?.model || null : null;
    const initImageProvider =
      !isDemo &&
      (imgRole?.engine === "gemini" || imgRole?.engine === "openai")
        ? imgRole.engine
        : "grounded3d";
    const initImageModel = normalizeImageModelId(initImageProvider, imgRole?.model);

    const defaultStartMode = getSetting("designer.default_start_mode", "3d");
    sessionCache.set(key, {
      loaded: false,
      providers: [...cachedProviders],
      engines: [...cachedEngines],
      defaultMode: "auto",
      demo: Boolean(isDemo),
      finishes: DEFAULT_FINISHES,
      props: [],
      spec: null,
      previewMeshes: null,
      previewMetrics: null,
      concepts: [],
      activeConceptId: null,
      pendingThumbConceptId: null,
      undoStack: [],
      redoStack: [],
      originalProjectMeshes: null,
      originalProjectSpec: null,
      viewMode: "3d",
      visualMode: defaultStartMode === "photoreal" ? "photoreal" : "auto",
      providerId: "",
      engineId: initEngine,
      engineModel: initModel,
      imageProvider: initImageProvider,
      imageModel: initImageModel,
      engineInitialized: false,
      liveStatus: "",
      liveStreamText: "",
      liveAsync: false,
      activeTurnId: null,
      stopRequested: false,
      messages: [],
      busy: false,
      intakeBusy: false,
      stagedAttachment: null,
      intakeMeta: null,
      referencePreviewUrl: "",
      referenceViews: [],
      showReferenceCard: false,
    });
  }
  return sessionCache.get(key);
}


export function cloneSpec(spec) {
  if (!spec || typeof spec !== "object") return null;
  return cloneJson(spec, null);
}

export function cloneConceptList(list) {
  if (!Array.isArray(list)) return [];
  return list.map((c) => {
    if (!c || typeof c !== "object") return c;
    return {
      ...c,
      ...(c.spec ? { spec: cloneSpec(c.spec) } : {}),
      ...(c.preview_metrics
        ? { preview_metrics: cloneJson(c.preview_metrics, null) }
        : {}),
    };
  });
}

export function cloneMessageList(list) {
  if (!Array.isArray(list)) return [];
  return cloneJson(list, []);
}

export function cloneSnapshotList(list) {
  if (!Array.isArray(list)) return [];
  return list.map((snap) =>
    snap && typeof snap === "object"
      ? {
          ...snap,
          spec: cloneSpec(snap.spec),
          previewMetrics: cloneJson(snap.previewMetrics, null),
          concepts: cloneConceptList(snap.concepts),
          messages: cloneMessageList(snap.messages),
          intakeMeta: cloneJson(snap.intakeMeta, null),
        }
      : snap,
  );
}

export function copyStateForPromotedProject(sourceState, targetState) {
  Object.assign(targetState, {
    loaded: true,
    providers: cloneJson(sourceState.providers, []),
    engines: cloneJson(sourceState.engines, []),
    defaultMode: sourceState.defaultMode || "auto",
    demo: Boolean(sourceState.demo),
    finishes: cloneJson(sourceState.finishes, DEFAULT_FINISHES),
    props: cloneJson(sourceState.props, []),
    spec: cloneSpec(sourceState.spec),
    previewMeshes: sourceState.previewMeshes || null,
    previewMetrics: cloneJson(sourceState.previewMetrics, null),
    concepts: cloneConceptList(sourceState.concepts),
    activeConceptId: sourceState.activeConceptId ?? null,
    pendingThumbConceptId: sourceState.pendingThumbConceptId ?? null,
    undoStack: cloneSnapshotList(sourceState.undoStack),
    redoStack: cloneSnapshotList(sourceState.redoStack),
    originalProjectMeshes: sourceState.originalProjectMeshes || null,
    originalProjectSpec: cloneSpec(sourceState.originalProjectSpec),
    viewMode: sourceState.viewMode || "3d",
    visualMode: sourceState.visualMode || "auto",
    providerId: sourceState.providerId || "",
    engineId: sourceState.engineId || "offline",
    engineModel: sourceState.engineModel ?? null,
    imageProvider: sourceState.imageProvider || "grounded3d",
    imageModel: sourceState.imageModel ?? null,
    engineInitialized: Boolean(sourceState.engineInitialized),
    liveStatus: "",
    liveStreamText: "",
    liveAsync: false,
    activeTurnId: null,
    stopRequested: false,
    messages: cloneMessageList(sourceState.messages),
    busy: false,
    intakeBusy: false,
    stagedAttachment: null,
    intakeMeta: cloneJson(sourceState.intakeMeta, null),
    referencePreviewUrl: sourceState.referencePreviewUrl || "",
    referenceViews: sourceState.referenceViews || [],
    showReferenceCard: Boolean(sourceState.showReferenceCard),
  });
}

export function resetBusyFlags(state) {
  if (!state) return;
  state.busy = false;
  state.intakeBusy = false;
  state.liveAsync = false;
  state.activeTurnId = null;
  state.stopRequested = false;
  state.liveStatus = "";
  state.liveStreamText = "";
}

export function captureSnapshot(state) {
  return {
    spec: cloneSpec(state.spec),
    previewMeshes: state.previewMeshes,
    previewMetrics: state.previewMetrics,
    concepts: cloneConceptList(state.concepts),
    activeConceptId: state.activeConceptId,
    viewMode: state.viewMode,
    visualMode: state.visualMode || "auto",
    messages: cloneMessageList(state.messages),
    intakeMeta: cloneJson(state.intakeMeta, null),
    referencePreviewUrl: state.referencePreviewUrl || "",
    referenceViews: state.referenceViews || [],
    showReferenceCard: Boolean(state.showReferenceCard),
  };
}

export function restoreSnapshot(state, snap) {
  if (!snap) return;
  state.spec = cloneSpec(snap.spec);
  state.previewMeshes = snap.previewMeshes ?? null;
  state.previewMetrics = snap.previewMetrics ?? null;
  state.concepts = cloneConceptList(snap.concepts);
  state.activeConceptId = snap.activeConceptId ?? null;
  state.viewMode = snap.viewMode === "photoreal" ? "photoreal" : "3d";
  state.visualMode =
    snap.visualMode || (state.viewMode === "photoreal" ? "photoreal" : "auto");
  state.messages = cloneMessageList(snap.messages);
  state.intakeMeta = cloneJson(snap.intakeMeta, null);
  state.referencePreviewUrl = snap.referencePreviewUrl || "";
  state.referenceViews = snap.referenceViews || [];
  state.showReferenceCard = Boolean(snap.showReferenceCard);
}

export function pushUndoSnapshot(state, snap) {
  if (!snap) return;
  state.undoStack.push(snap);
  if (state.undoStack.length > 30) state.undoStack.shift();
  state.redoStack = [];
}

export function isPhotorealConcept(concept) {
  return Boolean(
    concept &&
      concept.mode === "photoreal" &&
      safeImageUrl(concept.image_data_url),
  );
}

export function cleanConceptsForPromote(concepts) {
  if (!Array.isArray(concepts)) return [];
  return concepts.map((item) => {
    if (!item || typeof item !== "object") return item;
    const {
      preview_meshes: _pm,
      preview_metrics: _pk,
      intake_meta: _im,
      reference_preview_url: _rp,
      reference_views: _rv,
      ...cleanItem
    } = item;
    return cleanItem;
  });
}


export function zenEngineOptions(state) {
  const byId = new Map();
  byId.set("offline", {
    id: "offline",
    name: "Offline",
    category: "local",
    auth_route: "Local",
    installed: true,
    ready: true,
    remote: false,
    models: [],
    default_model: null,
    detail: "Deterministic local CAD builder — no model or network calls.",
  });

  for (const eng of state.engines || []) {
    if (!eng?.id || eng.id === "offline") continue;
    const hydrated = hydrateEngineModels(eng, {
      demo: Boolean(state.demo),
      getCached: getCachedProbedModels,
    });
    byId.set(hydrated.id, hydrated);
  }

  for (const prov of state.providers || []) {
    if (!prov?.id || prov.id === "offline" || prov.id === "grounded3d") continue;
    if (byId.has(prov.id)) {
      const existing = byId.get(prov.id);
      byId.set(prov.id, {
        ...prov,
        ...existing,
        ...(prov.model_labels || existing.model_labels
          ? {
              model_labels: {
                ...(prov.model_labels || {}),
                ...(existing.model_labels || {}),
              },
            }
          : {}),
      });
      continue;
    }
    if (prov.ready || isSubscriptionEngine(prov)) {
      byId.set(prov.id, { ...prov });
    }
  }

  return [...byId.values()];
}


export function isZenEngineSelectable(eng, state) {
  if (!eng) return false;
  if (eng.id === "offline") return true;
  if (state.demo && eng.remote) return false;
  return Boolean(eng.ready);
}

export function engineRouteLabel(eng) {
  if (!eng || eng.id === "offline") return "Local";
  if (eng.id === "codex") return "ChatGPT Sub";
  if (eng.id === "opencode" || isSubscriptionEngine(eng)) return "Subscription";
  if (eng.id === "ollama") return "Local AI";
  return "API key";
}

export function engineDisplayName(eng, id) {
  if (id === "offline") return "Offline";
  if (id === "opencode") return "OpenCode";
  if (id === "codex") return "Codex";
  if (id === "ollama") return eng?.name || "Ollama";
  return eng?.name || label(id);
}

export function enginePillLabel(state) {
  const id = state.engineId || "offline";
  if (id === "offline") return "Offline";
  const opt = zenEngineOptions(state).find((x) => x.id === id);
  const name = engineDisplayName(opt, id);
  const cachedLabels = !state.demo ? getCachedProbedModels(id).labels : {};
  const labelsMap = {
    ...(cachedLabels || {}),
    ...(opt?.model_labels || {}),
  };
  const shortMod = state.engineModel
    ? formatShortModelLabel(state.engineModel, labelsMap)
    : "";
  if (shortMod) return `${name} · ${shortMod}`;
  if (id === "opencode") return "OpenCode · Subscription";
  if (id === "codex") return "Codex · ChatGPT Sub";
  if (id === "ollama") return `${name} · Local`;
  return `${name} · ${engineRouteLabel(opt)}`;
}

export function syncZenRolesFromPrefs(state) {
  state.engineInitialized = true;
  const chatRole = getRoleConfig("design_chat");
  if (!chatRole.engine || chatRole.engine === "offline" || state.demo) {
    state.engineId = "offline";
    state.engineModel = null;
  } else if (!Array.isArray(state.engines) || !state.engines.length) {
    state.engineId = chatRole.engine;
    state.engineModel = chatRole.model || null;
  } else {
    const match = zenEngineOptions(state).find((x) => x.id === chatRole.engine);
    if (match && isZenEngineSelectable(match, state)) {
      state.engineId = match.id;
      const ids = (match.models || []).map(modelIdOf).filter(Boolean);
      state.engineModel =
        chatRole.model && (!ids.length || ids.includes(chatRole.model))
          ? chatRole.model
          : match.default_model || ids[0] || chatRole.model || null;
    } else {
      state.engineId = "offline";
      state.engineModel = null;
    }
  }

  const imgRole = getRoleConfig("design_image");
  const imgProviders = Array.isArray(state.providers) ? state.providers : [];
  if ((imgRole.engine === "gemini" || imgRole.engine === "openai") && !state.demo) {
    const pMatch = imgProviders.find((pr) => pr && pr.id === imgRole.engine);
    if (!imgProviders.length) {
      state.imageProvider = imgRole.engine;
      state.imageModel = normalizeImageModelId(imgRole.engine, imgRole.model);
      return;
    }
    if (pMatch?.ready) {
      state.imageProvider = pMatch.id;
      const pModels = Array.isArray(pMatch.models) ? pMatch.models : [];
      state.imageModel =
        imgRole.model && (!pModels.length || pModels.includes(imgRole.model))
          ? imgRole.model
          : pMatch.default_model || pModels[0] || null;
      return;
    }
  }
  state.imageProvider = "grounded3d";
  state.imageModel = null;
}

export function safeImageUrl(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (/^data:image\/(?:png|jpe?g|webp|gif|svg\+xml);/i.test(trimmed)) {
    return trimmed;
  }
  if (/^blob:/i.test(trimmed)) return trimmed;
  return "";
}


export function normalizeFinishes(raw) {
  if (raw && !Array.isArray(raw) && typeof raw === "object") {
    const preferredIds = DEFAULT_FINISHES.map((f) => f.id);
    const out = [];
    for (const id of preferredIds) {
      if (typeof raw[id] === "string") {
        const match = DEFAULT_FINISHES.find((f) => f.id === id);
        out.push({
          id,
          label: match?.label || label(id),
          hex: FINISH_HEX_OVERRIDES[id] || raw[id],
        });
      }
    }
    return out.length ? out : DEFAULT_FINISHES;
  }
  if (!Array.isArray(raw) || !raw.length) return DEFAULT_FINISHES;
  return raw.map((item) => {
    if (typeof item === "string") {
      const low = item.toLowerCase();
      const match = DEFAULT_FINISHES.find(
        (f) => f.id === low || f.label.toLowerCase() === low,
      );
      return (
        match || {
          id: low.replace(/\s+/g, "-"),
          label: item,
          hex: FINISH_HEX_OVERRIDES[low] || "#9aa5a0",
        }
      );
    }
    const id = String(item.id || item.name || item.label || "").toLowerCase();
    const lbl = String(item.label || item.name || item.id || "Finish");
    const fallback = DEFAULT_FINISHES.find(
      (f) => f.id === id || f.label.toLowerCase() === lbl.toLowerCase(),
    );
    return {
      id: id || lbl.toLowerCase().replace(/\s+/g, "-"),
      label: lbl,
      hex: String(
        FINISH_HEX_OVERRIDES[id] ||
          item.hex ||
          item.color ||
          fallback?.hex ||
          "#9aa5a0",
      ),
    };
  });
}

export function lookupSingleFinish(raw, hexExplicit = "", finishes = DEFAULT_FINISHES) {
  if (!raw && !hexExplicit) return null;
  const key = String(raw || "").trim().toLowerCase();
  const exact = finishes.find(
    (f) => f.id === key || f.label.toLowerCase() === key,
  );
  if (exact) {
    return FINISH_HEX_OVERRIDES[exact.id]
      ? { ...exact, hex: FINISH_HEX_OVERRIDES[exact.id] }
      : exact;
  }
  const defExact = DEFAULT_FINISHES.find(
    (f) => f.id === key || f.label.toLowerCase() === key,
  );
  if (defExact) return defExact;
  const matched = finishes.find(
    (f) => key && f.label.toLowerCase().includes(key),
  );
  if (matched) return matched;
  if (FINISH_HEX_OVERRIDES[key]) {
    return {
      id: key,
      label: label(key),
      hex: FINISH_HEX_OVERRIDES[key],
    };
  }
  if (hexExplicit || raw) {
    return {
      id: key || "custom",
      label: raw ? label(String(raw)) : "Custom finish",
      hex: hexExplicit || (/^#[0-9a-f]{6}$/i.test(key) ? key : "#7d8c86"),
    };
  }
  return null;
}

export function resolveFinishInfo(spec, finishes = DEFAULT_FINISHES, appearance = null) {
  if (spec?.wood_packet) return null;
  const app = appearance || spec?.appearance || null;
  const frameRaw = app?.frame_color || "";
  const panelRaw = app?.panel_color || "";
  if (app?.color_source === "photo") {
    const tone = lookupSingleFinish(frameRaw || panelRaw, "", finishes);
    const panel = lookupSingleFinish(panelRaw, "", finishes);
    if (tone) return { ...tone, label: "Photo tone · estimated",
      ...(panel && panel.hex !== tone.hex ? {secondaryHex: panel.hex} : {}) };
  }
  if (app?.color_source === "material" && spec?.wood_program &&
      ["wood", "lumber", "timber"].includes(spec.material) &&
      !spec.wood_program.parts.some(p => p.material && !["wood", "lumber", "timber"].includes(p.material))) {
    const tone = lookupSingleFinish(frameRaw || panelRaw, "", finishes);
    if (tone) return { ...tone, label: "Wood · species unspecified" };
  }
  if (frameRaw && panelRaw) {
    const frameInfo = lookupSingleFinish(frameRaw, "", finishes);
    const panelInfo = lookupSingleFinish(panelRaw, "", finishes);
    if (frameInfo && panelInfo && frameInfo.id !== panelInfo.id) {
      return {
        id: `${frameInfo.id}--${panelInfo.id}`,
        label: `${frameInfo.label} · ${panelInfo.label}`,
        hex: frameInfo.hex,
        secondaryHex: panelInfo.hex,
      };
    }
  }
  const raw =
    frameRaw ||
    panelRaw ||
    app?.accent_color ||
    app?.color ||
    app?.label ||
    spec?.paint ||
    spec?.color ||
    "";
  const hexExplicit =
    app?.hex || spec?.finish_hex || spec?.color_hex || "";
  return lookupSingleFinish(raw, hexExplicit, finishes);
}

export function renderSwatchDotsHtml(finishInfo) {
  if (!finishInfo) return "";
  return `<span class="zenSwatchDot" data-swatch-hex="${esc(finishInfo.hex)}"></span>${
    finishInfo.secondaryHex
      ? `<span class="zenSwatchDot" data-swatch-hex="${esc(finishInfo.secondaryHex)}"></span>`
      : ""
  }`;
}

export function applySwatchColors(root) {
  if (!root) return;
  for (const el of all("[data-swatch-hex]", root)) {
    const hex = el.dataset.swatchHex;
    if (hex && /^#[0-9a-f]{3,8}$/i.test(hex)) {
      el.style.setProperty("--swatch-color", hex);
    }
  }
}

export function formatSummaryDims(spec, metrics, p, units) {
  const dims =
    metrics?.envelope_mm ||
    metrics?.size_mm ||
    (Number.isFinite(metrics?.width_mm) &&
    Number.isFinite(metrics?.depth_mm) &&
    Number.isFinite(metrics?.height_mm)
      ? [metrics.width_mm, metrics.depth_mm, metrics.height_mm]
      : null) ||
    p?.metrics?.envelope_mm ||
    p?.metrics?.size_mm;
  if (Array.isArray(dims) && dims.length) return fmtDims(dims, units);
  if (spec?.width_mm && spec?.depth_mm && spec?.height_mm) {
    return fmtDims([spec.width_mm, spec.depth_mm, spec.height_mm], units);
  }
  return "";
}

export function formatToteSummary(spec, metrics) {
  if (spec?.wood_program) {
    const n = metrics?.piece_count ?? spec.piece_count;
    return n ? `${n} wood piece${n === 1 ? "" : "s"}` : "";
  }
  const cols = spec?.cols || spec?.columns || spec?.bays_x || metrics?.cols;
  const rows = spec?.rows || spec?.tiers || spec?.bays_z || metrics?.rows;
  const toteCount = metrics?.tote_count ?? spec?.tote_count;
  if (cols && rows) return `${cols} wide × ${rows} tall`;
  if (toteCount) return `${toteCount} tote${toteCount === 1 ? "" : "s"}`;
  if (spec?.prop || spec?.tote) return String(spec.prop || spec.tote);
  return "";
}

export function hasPhotorealProvider(state) {
  if (state.demo) return false;
  return (state.providers || []).some(
    (pr) =>
      pr &&
      pr.ready &&
      (pr.supports_image ||
        pr.image ||
        pr.photoreal ||
        pr.id === "gemini" ||
        pr.id === "openai"),
  );
}

export function captureCanvasPng(canvas, viewer, units) {
  if (!canvas || !canvas.isConnected) return null;
  try {
    viewer?.act?.("units", units);
    const dataUrl = canvas.toDataURL("image/png");
    if (typeof dataUrl === "string" && dataUrl.startsWith("data:image/png")) {
      if (dataUrl.length <= 1_200_000) return dataUrl;
      const jpgUrl = canvas.toDataURL("image/jpeg", 0.9);
      if (typeof jpgUrl === "string" && jpgUrl.startsWith("data:image/jpeg")) {
        return jpgUrl;
      }
    }
  } catch {}
  return null;
}

export function shrinkDataUrlForUpload(dataUrl, maxLen = 1_200_000) {
  if (typeof dataUrl !== "string" || !dataUrl) return Promise.resolve(null);
  if (dataUrl.length <= maxLen) return Promise.resolve(dataUrl);
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      try {
        const w = img.naturalWidth || img.width || 1024;
        const h = img.naturalHeight || img.height || 768;
        const scale = Math.min(1, 1536 / Math.max(w, h));
        const cw = Math.max(1, Math.round(w * scale));
        const ch = Math.max(1, Math.round(h * scale));
        const c = document.createElement("canvas");
        c.width = cw;
        c.height = ch;
        const g = c.getContext("2d");
        if (!g) {
          resolve(null);
          return;
        }
        g.drawImage(img, 0, 0, cw, ch);
        const jpg = c.toDataURL("image/jpeg", 0.85);
        resolve(typeof jpg === "string" && jpg.length <= maxLen ? jpg : null);
      } catch {
        resolve(null);
      }
    };
    img.onerror = () => resolve(null);
    img.src = dataUrl;
  });
}

export function isPhotorealChatActive(state, activePhotorealConcept) {
  return Boolean(
    state.viewMode === "photoreal" &&
      isPhotorealConcept(activePhotorealConcept) &&
      state.visualMode !== "grounded3d" &&
      state.visualMode !== "3d",
  );
}

export function visibleLiveText(streamText, liveStatus) {
  const raw = String(streamText || "").trimStart();
  if (!raw || raw.startsWith("{") || raw.startsWith("```")) {
    return liveStatus || "Thinking…";
  }
  return streamText;
}

export function formatRichText(text) {
  return esc(String(text || "")).replace(/\n/g, "<br>");
}

export function renderMissingProjectCard(stageId, titleText, bodyText, actionHtml) {
  return `<div class="zenCenterWrap" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-${esc(stageId)}">
    <section class="zenEmptyCard">
      ${icon("zen")}
      <h1>${esc(titleText)}</h1>
      <p>${esc(bodyText)}</p>
      <div class="zenEmptyActions">${actionHtml}</div>
    </section>
  </div>`;
}

