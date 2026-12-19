// Zen Visual Designer view: 4-stage calm workflow
// (1. Design -> 2. Form · Fit · Function -> 3. Instructions -> 4. Build).

import { api, ensureAuth, geo, isAbortError, token } from "../api.js";
import { getSetting, onSettingsChange } from "../settings.js";
import {
  cacheProbedModels,
  formatShortModelLabel,
  getCachedProbedModels,
  getRoleConfig,
  renderModelOptionsHtml,
  setRoleConfig,
} from "../agent.js";
import { showMesh } from "../shared.js";
import {
  $,
  all,
  btn,
  click,
  closeDialog,
  download,
  esc,
  fmtDims,
  fmtLen,
  getUnits,
  icon,
  label,
  note,
  openDialog,
  svgURL,
  tiny,
  toast,
} from "../ui.js";
import { renderPacket } from "./packet.js";
import { openMotion } from "./motion.js";

const STARTER_CHIPS = [
  "Shelves for 27-gal black totes with yellow lids",
  "Paint it blue",
  "Make it 4 wide and 2 tall",
  "Add heavy-duty casters",
];

const DEFAULT_FINISHES = [
  { id: "natural-birch", label: "Natural Birch", hex: "#d9be96" },
  { id: "warm-oak", label: "Warm Oak", hex: "#c49a6c" },
  { id: "walnut", label: "Walnut", hex: "#5c3d28" },
  { id: "pine", label: "Pine", hex: "#e0c292" },
  { id: "white", label: "White", hex: "#f2f1ed" },
  { id: "slate-blue", label: "Slate Blue", hex: "#4b6b88" },
  { id: "blue", label: "Blue", hex: "#2f5d8a" },
  { id: "navy", label: "Navy", hex: "#1f3a5c" },
  { id: "sage-green", label: "Sage Green", hex: "#6c8474" },
  { id: "matte-black", label: "Matte Black", hex: "#22252a" },
];

const MAX_INTAKE_FILE_BYTES = 12 * 1024 * 1024;
const ALLOWED_INTAKE_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "application/pdf",
  "image/svg+xml",
]);
const EXT_TO_MIME = {
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  webp: "image/webp",
  pdf: "application/pdf",
  svg: "image/svg+xml",
};
const DOMAIN_LABELS = {
  auto: "Auto-detect",
  wood: "Woodworking",
  part: "Mechanical Part",
  custom: "Custom 3D",
  profile: "2D Profile",
  plan: "Floor Plan",
};
const DOMAIN_SELECT_OPTIONS = [
  ["auto", "Auto-detect"],
  ["wood", "Woodworking"],
  ["part", "Mechanical Part"],
  ["custom", "Custom 3D"],
  ["plan", "Floor Plan"],
];

let intakeAbortCtrl = null;

function zenIcon(kind) {
  const paths = {
    paperclip:
      "M21.44 11.05 12.25 20.24a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48",
    eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Zm10 3a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z",
    cube: "M12 2 3 7v10l9 5 9-5V7l-9-5Zm0 10L3 7m9 5 9-5m-9 5v10",
  };
  const d = paths[kind] || paths.cube;
  return `<svg width="16" height="16" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="${d}"/></svg>`;
}

function resolveIntakeMime(file) {
  if (!file) return "";
  const rawType = String(file.type || "").trim().toLowerCase();
  const normType = rawType === "image/jpg" ? "image/jpeg" : rawType;
  if (ALLOWED_INTAKE_MIMES.has(normType)) return normType;
  const name = String(file.name || "").trim().toLowerCase();
  const dot = name.lastIndexOf(".");
  const ext = dot >= 0 ? name.slice(dot + 1) : "";
  return EXT_TO_MIME[ext] || "";
}

function formatFileSize(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDimInputVal(valueMm, units) {
  const n = Number(valueMm);
  if (!Number.isFinite(n)) return "";
  if (units === "in") return String(+Number(n / 25.4).toFixed(3));
  return String(+Number(n).toFixed(2));
}

function parseDimInputToMm(rawVal, units) {
  const n = Number(rawVal);
  if (!Number.isFinite(n) || n <= 0) return null;
  return units === "in" ? n * 25.4 : n;
}

function safeReferenceUrl(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (!trimmed) return "";
  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) return trimmed;
  return safeImageUrl(trimmed);
}

function activeDomainOf(state, p) {
  return state?.spec?.domain || state?.intakeMeta?.domain || p?.kind || "wood";
}

async function postIntake(payload, opts = {}) {
  if (opts.abortKey) {
    intakeAbortCtrl?.abort();
  }
  const ctrl = new AbortController();
  if (opts.abortKey) intakeAbortCtrl = ctrl;
  const externalSignal = opts.signal;
  const onExternalAbort = () => ctrl.abort();
  if (externalSignal) {
    if (externalSignal.aborted) ctrl.abort();
    else externalSignal.addEventListener("abort", onExternalAbort, { once: true });
  }
  try {
    const auth = await ensureAuth();
    const headers = { "Content-Type": "application/json" };
    if (auth?.serve) {
      if (auth.csrf_token) headers["X-CAD-Token"] = auth.csrf_token;
    } else if (token) {
      headers.Authorization = "Bearer " + token;
    }
    const r = await fetch("/api/intake", {
      method: "POST",
      headers,
      credentials: auth?.serve ? "same-origin" : "omit",
      body: JSON.stringify(payload),
      signal: ctrl.signal,
    });
    if (!r.ok) {
      if (r.status === 401 && auth?.serve) {
        location.assign("/login");
        throw Error("Authentication required.");
      }
      let errMsg = auth?.serve
        ? "Request failed."
        : "Session expired. Restart cad app.";
      try {
        const body = await r.json();
        if (body?.error) errMsg = body.error;
      } catch {}
      throw Error(errMsg);
    }
    return await r.json();
  } finally {
    if (opts.abortKey && intakeAbortCtrl === ctrl) {
      intakeAbortCtrl = null;
    }
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }
}

const FINISH_HEX_OVERRIDES = {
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

const sessionCache = new Map();
let cachedEngines = [];
let cachedProviders = [];
let promotedHandOff = null;

function sessionKeyFor(p) {
  return p?.name ? `project:${p.name}` : "__new__";
}

function getSessionState(key, isDemo = false) {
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
    const rawImgModel = imgRole?.model || null;
    const initImageModel =
      initImageProvider === "gemini" && rawImgModel === "gemini-nano-banana-2.1"
        ? "gemini-nano-banana-3"
        : initImageProvider === "openai" && rawImgModel === "gpt-image-1"
          ? "gpt-image-2.6-flare"
          : initImageProvider !== "grounded3d"
            ? rawImgModel
            : null;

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

function cloneJson(val, fallback = null) {
  if (val === null || val === undefined) return fallback;
  try {
    return JSON.parse(JSON.stringify(val));
  } catch {
    return fallback;
  }
}

function cloneSpec(spec) {
  if (!spec || typeof spec !== "object") return null;
  return cloneJson(spec, null);
}

function cloneConceptList(list) {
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

function cloneMessageList(list) {
  if (!Array.isArray(list)) return [];
  return cloneJson(list, []);
}

function cloneSnapshotList(list) {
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

function copyStateForPromotedProject(sourceState, targetState) {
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

function resetBusyFlags(state) {
  if (!state) return;
  state.busy = false;
  state.intakeBusy = false;
  state.liveAsync = false;
  state.activeTurnId = null;
  state.stopRequested = false;
  state.liveStatus = "";
  state.liveStreamText = "";
}

function captureSnapshot(state) {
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

function restoreSnapshot(state, snap) {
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

function pushUndoSnapshot(state, snap) {
  if (!snap) return;
  state.undoStack.push(snap);
  if (state.undoStack.length > 30) state.undoStack.shift();
  state.redoStack = [];
}

function isPhotorealConcept(concept) {
  return Boolean(
    concept &&
      concept.mode === "photoreal" &&
      safeImageUrl(concept.image_data_url),
  );
}

function modelIdOf(m) {
  return typeof m === "string" ? m : String(m?.id || m?.name || "");
}

function modelLabelOf(m) {
  return typeof m === "string" ? m : String(m?.name || m?.id || "");
}

function isSubEngine(eng) {
  const id = typeof eng === "string" ? eng : eng?.id;
  return (
    id === "opencode" ||
    id === "codex" ||
    eng?.category === "subscription" ||
    eng?.auth_route === "subscription"
  );
}

function zenEngineOptions(state) {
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
    const hydrated = { ...eng };
    if (
      !state.demo &&
      isSubEngine(hydrated) &&
      hydrated.installed &&
      hydrated.ready
    ) {
      const cached = getCachedProbedModels(hydrated.id);
      if (
        (!Array.isArray(hydrated.models) || !hydrated.models.length) &&
        cached.models.length
      ) {
        hydrated.models = cached.models;
        if (!hydrated.default_model) hydrated.default_model = cached.default_model;
      }
      if (Object.keys(cached.labels).length) {
        hydrated.model_labels = {
          ...cached.labels,
          ...(hydrated.model_labels || {}),
        };
      }
    }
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
    if (prov.ready || isSubEngine(prov)) {
      byId.set(prov.id, { ...prov });
    }
  }

  return [...byId.values()];
}

function isZenEngineSelectable(eng, state) {
  if (!eng) return false;
  if (eng.id === "offline") return true;
  if (state.demo && eng.remote) return false;
  return Boolean(eng.ready);
}

function engineRouteLabel(eng) {
  if (!eng || eng.id === "offline") return "Local";
  if (eng.id === "codex") return "ChatGPT Sub";
  if (eng.id === "opencode" || isSubEngine(eng)) return "Subscription";
  if (eng.id === "ollama") return "Local AI";
  return "API key";
}

function engineDisplayName(eng, id) {
  if (id === "offline") return "Offline";
  if (id === "opencode") return "OpenCode";
  if (id === "codex") return "Codex";
  if (id === "ollama") return eng?.name || "Ollama";
  return eng?.name || label(id);
}

function enginePillLabel(state) {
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

function syncZenRolesFromPrefs(state) {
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
      state.imageModel =
        imgRole.engine === "gemini" && imgRole.model === "gemini-nano-banana-2.1"
          ? "gemini-nano-banana-3"
          : imgRole.engine === "openai" && imgRole.model === "gpt-image-1"
            ? "gpt-image-2.6-flare"
            : imgRole.model || null;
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

function safeImageUrl(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (/^data:image\/(?:png|jpe?g|webp|gif|svg\+xml);/i.test(trimmed)) {
    return trimmed;
  }
  if (/^blob:/i.test(trimmed)) return trimmed;
  return "";
}

function safeInlineSvg(svgText) {
  if (!svgText || typeof svgText !== "string") return "";
  const cleaned = svgText
    .replace(/^\s*(?:<\?[^?]*\?>\s*|<!DOCTYPE[^>]*>\s*)+/gi, "")
    .trim();
  if (!cleaned.toLowerCase().includes("<svg")) return "";
  if (/<script\b/i.test(cleaned) || /\bon\w+\s*=/i.test(cleaned)) return "";
  return cleaned;
}

function normalizeFinishes(raw) {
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

function lookupSingleFinish(raw, hexExplicit = "", finishes = DEFAULT_FINISHES) {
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

function resolveFinishInfo(spec, finishes = DEFAULT_FINISHES, appearance = null) {
  const app = appearance || spec?.appearance || null;
  const frameRaw = app?.frame_color || "";
  const panelRaw = app?.panel_color || "";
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

function renderSwatchDotsHtml(finishInfo) {
  if (!finishInfo) return "";
  return `<span class="zenSwatchDot" data-swatch-hex="${esc(finishInfo.hex)}"></span>${
    finishInfo.secondaryHex
      ? `<span class="zenSwatchDot" data-swatch-hex="${esc(finishInfo.secondaryHex)}"></span>`
      : ""
  }`;
}

function applySwatchColors(root) {
  if (!root) return;
  for (const el of all("[data-swatch-hex]", root)) {
    const hex = el.dataset.swatchHex;
    if (hex && /^#[0-9a-f]{3,8}$/i.test(hex)) {
      el.style.setProperty("--swatch-color", hex);
    }
  }
}

function formatSummaryDims(spec, metrics, p, units) {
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

function formatToteSummary(spec, metrics) {
  const cols = spec?.cols || spec?.columns || spec?.bays_x || metrics?.cols;
  const rows = spec?.rows || spec?.tiers || spec?.bays_z || metrics?.rows;
  const toteCount = metrics?.tote_count ?? spec?.tote_count;
  if (cols && rows) return `${cols} wide × ${rows} tall`;
  if (toteCount) return `${toteCount} tote${toteCount === 1 ? "" : "s"}`;
  if (spec?.prop || spec?.tote) return String(spec.prop || spec.tote);
  return "";
}

function hasPhotorealProvider(state) {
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

function captureCanvasPng(canvas, viewer, units) {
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

function shrinkDataUrlForUpload(dataUrl, maxLen = 1_200_000) {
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

function isPhotorealChatActive(state, activePhotorealConcept) {
  return Boolean(
    state.viewMode === "photoreal" &&
      isPhotorealConcept(activePhotorealConcept) &&
      state.visualMode !== "grounded3d" &&
      state.visualMode !== "3d",
  );
}

function visibleLiveText(streamText, liveStatus) {
  const raw = String(streamText || "").trimStart();
  if (!raw || raw.startsWith("{") || raw.startsWith("```")) {
    return liveStatus || "Thinking…";
  }
  return streamText;
}

function formatRichText(text) {
  return esc(String(text || "")).replace(/\n/g, "<br>");
}

function renderMissingProjectCard(stageId, titleText, bodyText, actionHtml) {
  return `<div class="zenCenterWrap" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-${esc(stageId)}">
    <section class="zenEmptyCard">
      ${icon("zen")}
      <h1>${esc(titleText)}</h1>
      <p>${esc(bodyText)}</p>
      <div class="zenEmptyActions">${actionHtml}</div>
    </section>
  </div>`;
}

// ---------- Stage 1: Design ----------

async function renderDesignStage(p, ticket, ctx) {
  const { screen, views, getGeneration, removeView, setCurrentProject, setZenStage, go } = ctx;
  const key = sessionKeyFor(p);
  const state = getSessionState(key, Boolean(ctx.db?.demo));
  resetBusyFlags(state);
  let units = getUnits(p?.units || ctx.db?.units);
  let viewer = null;

  const updateZenLiveUi = () => {
    const statusEl = $("#zenComposerStatus", screen);
    if (statusEl && (state.liveStatus || state.busy)) {
      statusEl.textContent =
        state.liveStatus ||
        (state.busy ? "Updating design…" : "");
    }
    const liveEl = $("#zenLiveBubbleText", screen);
    if (liveEl) {
      liveEl.innerHTML = formatRichText(
        visibleLiveText(state.liveStreamText, state.liveStatus),
      );
      const threadEl = $("#zenThread", screen);
      if (threadEl) threadEl.scrollTop = threadEl.scrollHeight;
    }
    const stopBtn = $("#zenStopBtn", screen);
    if (stopBtn) {
      stopBtn.disabled = Boolean(state.stopRequested || !state.activeTurnId);
      stopBtn.textContent = state.stopRequested ? "Stopping…" : "Stop";
    }
  };

  // Build one ordered set. A later paste appends instead of replacing the
  // existing selection. Calibration belongs to a view, never to the set.
  const stagedViews = () => {
    if (!state.stagedAttachment) return [];
    const { others = [], ...main } = state.stagedAttachment;
    return [main, ...others];
  };
  const setViews = (views) => {
    const prev = state.stagedAttachment;
    state.stagedAttachment = views.length ? {
      ...views[0],
      others: views.slice(1),
      startMode: prev?.startMode || getSetting("designer.default_start_mode", "3d"),
      startModeCustomized: prev?.startModeCustomized || false,
      domainOverride: prev?.domainOverride || "auto",
      localOnly: prev?.localOnly || false,
    } : null;
    paintShell();
    $("#zenChatInput", screen)?.focus();
  };

  let pendingReads = 0;
  let readQueue = Promise.resolve();
  const stageFiles = (files) => {
    if (state.busy || !files.length) return;
    const batch = Array.from(files);
    pendingReads++;
    readQueue = readQueue.then(async () => {
      if (ticket !== getGeneration()) return;
      const current = stagedViews();
      if (current.length + batch.length > 12) throw Error("Choose up to 12 references.");
      const total = current.reduce((sum, v) => sum + v.sizeBytes, 0) +
        batch.reduce((sum, f) => sum + f.size, 0);
      if (total > MAX_INTAKE_FILE_BYTES) throw Error("Choose up to 12 MiB of references per build.");
      const additions = await Promise.all(batch.map((file) => new Promise((resolve, reject) => {
        const mimeType = resolveIntakeMime(file);
        if (!mimeType || !file.size) {
          reject(Error("Choose a PNG, JPG, WebP, SVG or PDF with content."));
          return;
        }
        const reader = new FileReader();
        reader.onload = () => resolve({
          filename: file.name || (mimeType === "application/pdf" ? "reference.pdf" : "pasted-image.png"),
          mimeType,
          dataUrl: reader.result,
          sizeBytes: file.size,
          isPdf: mimeType === "application/pdf",
          calibration: null,
        });
        reader.onerror = reader.onabort = () => reject(Error("Could not read the selected files."));
        reader.readAsDataURL(file);
      })));
      if (ticket !== getGeneration() || state.busy) return false;
      setViews([...stagedViews(), ...additions]);
      return true;
    }).catch((err) => {
      if (ticket === getGeneration()) toast(err.message);
    }).finally(() => { pendingReads--; });
  };
  const pasteReferences = (event) => {
    if (ticket !== getGeneration() || state.busy || event.defaultPrevented ||
        document.querySelector("dialog[open]")) return;
    const board = event.clipboardData;
    const files = board?.files?.length ? Array.from(board.files)
      : Array.from(board?.items || []).filter((item) => item.kind === "file")
          .map((item) => item.getAsFile()).filter(Boolean);
    if (!files.length) return; // Leave text and links to the normal editor.
    event.preventDefault();
    stageFiles(files);
  };

  const openCalibrationDialog = (att) => {
    if (!att || att.isPdf || !safeImageUrl(att.dataUrl)) return;
    let calibUnits = units === "in" ? "in" : "mm";
    let p1Norm = null;
    let p2Norm = null;
    let natW = 0;
    let natH = 0;
    let drawRect = { x: 0, y: 0, w: 1, h: 1 };

    const initDistVal = att.calibration?.span_mm
      ? formatDimInputVal(att.calibration.span_mm, calibUnits)
      : "";

    const html = `<div class="row">
      <h1 class="dialogTitle" id="zenCalibTitle">Calibrate scale</h1>
      <div class="grow"></div>
      ${tiny("zenCalibClose", "Close", "close")}
    </div>
    <p class="zenCalibLead">Click two points on the image that span a known real-world distance, then enter the distance.</p>
    <div class="zenCalibStage">
      <canvas id="zenCalibCanvas" class="zenCalibCanvas" aria-label="Image calibration canvas. Click two points to measure a known distance."></canvas>
    </div>
    <div class="zenCalibStatus" id="zenCalibStatus" role="status">Click Point 1 on the image.</div>
    <div class="zenCalibFormRow">
      <label class="zenCalibDistField">
        <span>Known distance</span>
        <input type="number" id="zenCalibDistance" min="0.001" step="any" value="${esc(initDistVal)}" placeholder="${calibUnits === "in" ? "e.g. 24" : "e.g. 610"}">
      </label>
      <label class="zenCalibUnitField">
        <span>Units</span>
        <select id="zenCalibUnits" aria-label="Calibration units">
          <option value="in" ${calibUnits === "in" ? "selected" : ""}>in</option>
          <option value="mm" ${calibUnits === "mm" ? "selected" : ""}>mm</option>
        </select>
      </label>
      <button type="button" id="zenCalibResetBtn" class="zenSecondaryBtn">Reset points</button>
    </div>
    <div class="row dialogActions">
      <span class="grow"></span>
      ${btn("zenCalibCancelBtn", "Cancel")}
      ${btn("zenCalibSaveBtn", "Save calibration", "check", "primary")}
    </div>`;

    const dlg = openDialog(html, {
      closedBy: "any",
      labelledBy: "zenCalibTitle",
      className: "zenCalibDialog",
      focusSelector: "#zenCalibDistance",
    });
    if (!dlg) return;

    const canvas = $("#zenCalibCanvas", dlg);
    const statusEl = $("#zenCalibStatus", dlg);
    const distInput = $("#zenCalibDistance", dlg);
    const unitSel = $("#zenCalibUnits", dlg);
    const img = new Image();

    const updateStatus = () => {
      if (!statusEl) return;
      if (!p1Norm) {
        statusEl.textContent = "Click Point 1 on the image.";
      } else if (!p2Norm) {
        statusEl.textContent = "Point 1 set. Click Point 2 to finish the segment.";
      } else {
        const dx = (p2Norm[0] - p1Norm[0]) * natW;
        const dy = (p2Norm[1] - p1Norm[1]) * natH;
        const pxSpan = Math.round(Math.hypot(dx, dy));
        statusEl.textContent = `2 points placed (${pxSpan} px span). Enter the known distance and save.`;
      }
    };

    const drawCalib = () => {
      if (!canvas || !img.complete || !natW || !natH) return;
      const stage = canvas.parentElement;
      const maxW = Math.max(280, Math.min(680, (stage?.clientWidth || 640) - 4));
      const maxH = 380;
      const scale = Math.min(maxW / natW, maxH / natH, 1);
      const cssW = Math.max(200, Math.round(natW * scale));
      const cssH = Math.max(150, Math.round(natH * scale));
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.round(cssW * dpr);
      canvas.height = Math.round(cssH * dpr);
      const ctx2d = canvas.getContext("2d");
      if (!ctx2d) return;
      ctx2d.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx2d.clearRect(0, 0, cssW, cssH);
      ctx2d.drawImage(img, 0, 0, cssW, cssH);
      drawRect = { x: 0, y: 0, w: cssW, h: cssH };

      const drawDot = (pt, tag) => {
        const cx = pt[0] * cssW;
        const cy = pt[1] * cssH;
        ctx2d.save();
        ctx2d.beginPath();
        ctx2d.arc(cx, cy, 7, 0, Math.PI * 2);
        ctx2d.fillStyle = "#1e5f56";
        ctx2d.fill();
        ctx2d.lineWidth = 2.5;
        ctx2d.strokeStyle = "#ffffff";
        ctx2d.stroke();
        ctx2d.font = "600 11px system-ui, sans-serif";
        ctx2d.fillStyle = "#ffffff";
        ctx2d.strokeStyle = "#1d2421";
        ctx2d.lineWidth = 3;
        ctx2d.strokeText(tag, cx + 10, cy - 8);
        ctx2d.fillText(tag, cx + 10, cy - 8);
        ctx2d.restore();
      };

      if (p1Norm && p2Norm) {
        const x1 = p1Norm[0] * cssW;
        const y1 = p1Norm[1] * cssH;
        const x2 = p2Norm[0] * cssW;
        const y2 = p2Norm[1] * cssH;
        ctx2d.save();
        ctx2d.beginPath();
        ctx2d.moveTo(x1, y1);
        ctx2d.lineTo(x2, y2);
        ctx2d.lineWidth = 4;
        ctx2d.strokeStyle = "#ffffff";
        ctx2d.stroke();
        ctx2d.lineWidth = 2;
        ctx2d.strokeStyle = "#1e5f56";
        ctx2d.stroke();
        ctx2d.restore();
      }
      if (p1Norm) drawDot(p1Norm, "P1");
      if (p2Norm) drawDot(p2Norm, "P2");
    };

    img.onload = () => {
      natW = img.naturalWidth || img.width || 1;
      natH = img.naturalHeight || img.height || 1;
      if (att.calibration && Array.isArray(att.calibration.p1) && Array.isArray(att.calibration.p2)) {
        p1Norm = [
          Math.max(0, Math.min(1, att.calibration.p1[0] / natW)),
          Math.max(0, Math.min(1, att.calibration.p1[1] / natH)),
        ];
        p2Norm = [
          Math.max(0, Math.min(1, att.calibration.p2[0] / natW)),
          Math.max(0, Math.min(1, att.calibration.p2[1] / natH)),
        ];
      }
      drawCalib();
      updateStatus();
    };
    img.src = att.dataUrl;

    canvas?.addEventListener("pointerdown", (e) => {
      if (!natW || !natH) return;
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const nx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      const ny = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
      if (!p1Norm || (p1Norm && p2Norm)) {
        p1Norm = [nx, ny];
        p2Norm = null;
      } else {
        p2Norm = [nx, ny];
        distInput?.focus();
      }
      drawCalib();
      updateStatus();
    });

    unitSel?.addEventListener("change", () => {
      const prevUnits = calibUnits;
      calibUnits = unitSel.value === "in" ? "in" : "mm";
      const raw = Number(distInput?.value);
      if (distInput && Number.isFinite(raw) && raw > 0 && prevUnits !== calibUnits) {
        const mmVal = prevUnits === "in" ? raw * 25.4 : raw;
        distInput.value = formatDimInputVal(mmVal, calibUnits);
      }
      if (distInput) {
        distInput.placeholder = calibUnits === "in" ? "e.g. 24" : "e.g. 610";
      }
    });

    $("#zenCalibResetBtn", dlg)?.addEventListener("click", () => {
      p1Norm = null;
      p2Norm = null;
      drawCalib();
      updateStatus();
    });
    $("#zenCalibClose", dlg)?.addEventListener("click", () => closeDialog("cancel"));
    $("#zenCalibCancelBtn", dlg)?.addEventListener("click", () => closeDialog("cancel"));
    $("#zenCalibSaveBtn", dlg)?.addEventListener("click", () => {
      if (!p1Norm || !p2Norm || !natW || !natH) {
        toast("Click two points on the image first.");
        return;
      }
      const p1 = [Math.round(p1Norm[0] * natW), Math.round(p1Norm[1] * natH)];
      const p2 = [Math.round(p2Norm[0] * natW), Math.round(p2Norm[1] * natH)];
      if (Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) < 3) {
        toast("Pick two distinct points further apart.");
        return;
      }
      const spanMm = parseDimInputToMm(distInput?.value, calibUnits);
      if (!spanMm) {
        toast("Enter a positive distance value.");
        distInput?.focus();
        return;
      }
      att.calibration = {
        p1,
        p2,
        span_mm: Number(spanMm.toFixed(3)),
      };
      closeDialog("save");
      paintShell();
      toast(`Scale calibrated (${fmtLen(att.calibration.span_mm, units)}).`);
    });
  };

  const wireDropZone = (el) => {
    if (!el) return;
    let dragDepth = 0;
    const hasFiles = (e) =>
      Array.from(e.dataTransfer?.types || []).includes("Files");
    el.addEventListener("dragenter", (e) => {
      if (!hasFiles(e) || state.busy) return;
      e.preventDefault();
      dragDepth += 1;
      el.classList.add("isDropTarget");
    });
    el.addEventListener("dragover", (e) => {
      if (!hasFiles(e) || state.busy) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    });
    el.addEventListener("dragleave", (e) => {
      if (!hasFiles(e)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) el.classList.remove("isDropTarget");
    });
    el.addEventListener("drop", (e) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      dragDepth = 0;
      el.classList.remove("isDropTarget");
      if (state.busy) return;
      stageFiles(e.dataTransfer?.files || []);
    });
  };

  const paintShell = () => {
    const prevInput = $("#zenChatInput", screen);
    const draftText = prevInput ? prevInput.value : "";
    const hadInputFocus = Boolean(prevInput && document.activeElement === prevInput);
    const activeDomain = activeDomainOf(state, p);
    const finishes = state.finishes || DEFAULT_FINISHES;
    const defaultFinishId = getSetting("designer.default_finish", "natural-birch");
    const explicitFinish = resolveFinishInfo(state.spec, finishes);
    const finishInfo =
      explicitFinish ||
      (activeDomain === "wood"
        ? lookupSingleFinish(defaultFinishId, "", finishes)
        : null);
    const dimsText = formatSummaryDims(state.spec, state.previewMetrics, p, units);
    const toteText = formatToteSummary(state.spec, state.previewMetrics);
    const activeConcept =
      state.concepts.find((c) => c.id === state.activeConceptId) ||
      state.concepts[state.concepts.length - 1] ||
      null;
    const activePhotorealConcept = isPhotorealConcept(activeConcept)
      ? activeConcept
      : [...state.concepts].reverse().find(isPhotorealConcept) || null;
    const activeImage = activePhotorealConcept
      ? safeImageUrl(activePhotorealConcept.image_data_url)
      : "";
    const canPhotorealView = Boolean(activeImage);
    const showPhotoreal = state.viewMode === "photoreal" && canPhotorealView;
    const editingPhotoreal = isPhotorealChatActive(state, activePhotorealConcept);
    const canUndo = state.undoStack.length > 0 && !state.busy;
    const canRedo = state.redoStack.length > 0 && !state.busy;
    const canReset3d = Boolean(
      state.originalProjectMeshes?.length &&
        state.previewMeshes &&
        state.previewMeshes !== state.originalProjectMeshes,
    );
    const photorealReady = hasPhotorealProvider(state);
    const activeImgProv =
      state.imageProvider && state.imageProvider !== "grounded3d"
        ? (state.providers || []).find((pr) => pr?.id === state.imageProvider)
        : null;
    const renderBtnText = showPhotoreal ? "Re-render from 3D" : "Render realistic";
    const photoBtnTitle = activeImgProv
      ? `${renderBtnText} using ${activeImgProv.name}${state.imageModel ? ` · ${state.imageModel}` : ""}`
      : renderBtnText;
    const att = state.stagedAttachment;
    const visionRole = getRoleConfig("design_vision");
    const configuredVision = state.demo ? "offline" : visionRole?.engine || "offline";
    const visionLabel = engineDisplayName(null, configuredVision) +
      (configuredVision !== "offline" && visionRole?.model ? " · " + visionRole.model : "");
    const viewsToBuild = stagedViews();
    const multi = viewsToBuild.length > 1;
    const composerPlaceholder = att
      ? "Add notes, dimensions or more pictures…"
      : editingPhotoreal
        ? "Describe what to fix or change in this photorealistic view…"
        : "Describe your build, or paste one or more pictures…";
    const idleHint = editingPhotoreal
      ? "Editing Photoreal view · switch to 3D Studio to edit CAD geometry"
      : "";
    const canPromote = Boolean(state.spec || p?.digest);
    const pillText = enginePillLabel(state);
    const pillTitle =
      state.engineModel &&
      !pillText.toLowerCase().includes(String(state.engineModel).toLowerCase())
        ? `${pillText} · ${state.engineModel}`
        : pillText;

    const hasMessages = Boolean(
      state.messages.length ||
        (state.busy &&
          (state.intakeBusy ||
            state.engineId !== "offline" ||
            state.liveAsync ||
            state.activeTurnId)),
    );

    const safeRefUrl = safeReferenceUrl(state.referencePreviewUrl);
    const intakeDims = Array.isArray(state.intakeMeta?.dimensions)
      ? state.intakeMeta.dimensions
      : [];
    const missingDims = Array.isArray(state.intakeMeta?.missing_dimensions)
      ? state.intakeMeta.missing_dimensions.map((item) =>
          typeof item === "string" ? item : item?.label || item?.key).filter(Boolean)
      : [];
    const showIntakeInsights = Boolean(
      safeRefUrl || state.intakeMeta || intakeDims.length,
    );
    const measuredCount = intakeDims.filter(
      (d) => d?.provenance === "measured",
    ).length;
    const estimatedCount = Math.max(0, intakeDims.length - measuredCount);

    const intakeBarHtml = att
      ? `<div id="zenIntakeBar" class="zenIntakeBar" aria-label="Staged visual attachment">
          ${multi ? `<div class="zenBatchHeader"><strong>${viewsToBuild.length} references</strong><span>Select the main view</span>
            <button type="button" id="zenIntakeClearBtn" ${state.busy ? "disabled" : ""}>Clear all</button></div>
            <div class="zenReferenceStrip" aria-label="Staged references">
              ${viewsToBuild.map((item, i) => `<div class="zenReferenceTile">
                <button type="button" data-primary-view="${i}" aria-label="Use view ${i+1} as main" aria-pressed="${i === 0}" title="${esc(item.filename)}" ${state.busy ? "disabled" : ""}>
                  ${item.isPdf ? '<span class="zenIntakePdfBadge">PDF</span>' : `<img src="${esc(safeImageUrl(item.dataUrl))}" alt="">`}
                  <span>${i === 0 ? "Main" : "View " + (i + 1)}</span>
                </button>
                <button type="button" data-remove-view="${i}" aria-label="Remove view ${i+1}" title="Remove ${esc(item.filename)}" ${state.busy ? "disabled" : ""}>×</button>
              </div>`).join("")}
            </div>
            <small class="zenBatchNote">${esc(att.filename)} · ${att.calibration ? "Calibrated main view" : "Scale applies to the main view"}</small>` : `
          <div class="zenIntakeFileRow">
            ${
              att.isPdf
                ? `<span class="zenIntakePdfBadge" aria-hidden="true">PDF</span>`
                : `<img class="zenIntakeThumb" src="${esc(safeImageUrl(att.dataUrl))}" alt="Attachment preview">`
            }
            <div class="zenIntakeFileMeta">
              <strong class="zenIntakeFilename" title="${esc(att.filename)}">${esc(att.filename)}</strong>
              <small>${esc(formatFileSize(att.sizeBytes))}${
                att.calibration
                  ? ` · Calibrated ${esc(fmtLen(att.calibration.span_mm, units))}`
                  : ""
              }</small>
            </div>
            <button type="button" id="zenIntakeClearBtn" class="zenIntakeClearBtn" aria-label="Remove attachment" title="Remove attachment" ${state.busy ? "disabled" : ""}>×</button>
          </div>`}
          <div class="zenIntakeControls">
            ${configuredVision !== "offline" || att.localOnly ? `<label class="zenIntakeDomainWrap">
              <span class="zenIntakeFieldLabel">Vision</span>
              <select id="zenVisionChoice" aria-label="Reference processing" title="${esc(att.localOnly ? "Offline only" : visionLabel)}">
                <option value="settings" ${!att.localOnly ? "selected" : ""}>${esc(visionLabel)}</option>
                <option value="local" ${att.localOnly ? "selected" : ""}>Offline only</option>
              </select>
            </label>` : ""}
            <div class="zenIntakeToggleWrap">
              <span class="zenIntakeFieldLabel">Start with</span>
              <div class="zenSegmented" role="group" aria-label="Start with">
                <button type="button" data-intake-start="3d" aria-pressed="${att.startMode === "3d"}" ${state.busy ? "disabled" : ""}>Standard 3D CAD</button>
                <button type="button" data-intake-start="photoreal" aria-pressed="${att.startMode === "photoreal"}" ${state.busy || att.localOnly ? "disabled" : ""}>Photoreal First</button>
              </div>
            </div>
            <div class="zenIntakeSelectRow">
              <label class="zenIntakeDomainWrap">
                <span class="zenIntakeFieldLabel">Domain</span>
                <select id="zenIntakeDomain" aria-label="Intake domain" ${state.busy ? "disabled" : ""}>
                  ${DOMAIN_SELECT_OPTIONS.map(
                    ([val, text]) =>
                      `<option value="${esc(val)}" ${att.domainOverride === val ? "selected" : ""}>${esc(text)}</option>`,
                  ).join("")}
                </select>
              </label>
              ${
                att.isPdf
                  ? `<span class="zenIntakePdfHint" title="PDF blueprints extract dimension callouts automatically">PDF callouts auto-read</span>`
                  : `<button type="button" id="zenCalibrateBtn" class="zenCalibrateBtn${att.calibration ? " isCalibrated" : ""}" ${state.busy ? "disabled" : ""}>${icon("ruler")}<span>${att.calibration ? "Recalibrate" : "Calibrate scale"}</span></button>`
              }
            </div>
          </div>
        </div>`
      : "";

    const intakeInsightsHtml = showIntakeInsights
      ? `<div class="zenIntakeInsights" id="zenIntakeInsights">
          <div class="zenRefBar">
            <div class="zenRefMeta">
              <span class="zenDomainTag">${esc(DOMAIN_LABELS[activeDomain] || label(activeDomain))}</span>
              ${
                state.intakeMeta?.source_kind
                  ? `<span class="zenSourceBadge">${esc(label(state.intakeMeta.source_kind))}</span>`
                  : ""
              }
              ${
                missingDims.length
                  ? `<span class="zenMissingNote" title="${esc(missingDims.join(", "))}">${missingDims.length} dimension${missingDims.length === 1 ? "" : "s"} need review</span>`
                  : ""
              }
            </div>
            ${
              safeRefUrl
                ? `<button type="button" id="zenToggleRefBtn" class="zenRefToggleBtn" aria-expanded="${Boolean(state.showReferenceCard)}">${zenIcon("eye")}<span>${state.intakeMeta?.intake_ids?.length > 1 ? (state.showReferenceCard ? "Hide views" : `Show ${state.intakeMeta.intake_ids.length} views`) : state.showReferenceCard ? "Hide original reference" : "Show original reference"}</span></button>`
                : ""
            }
          </div>
          ${
            state.showReferenceCard && safeRefUrl
              ? `<div class="zenReferenceCard" id="zenReferenceCard">
                  <button type="button" id="zenExpandViews" title="Inspect reference images" aria-label="Inspect reference images"><img src="${esc(safeRefUrl)}" alt="Original uploaded reference"></button>
                  ${
                    missingDims.length
                      ? `<p class="zenRefMissingList">Please verify ${esc(missingDims.join(", "))}.</p>`
                      : ""
                  }
                </div>`
              : ""
          }
          ${
            intakeDims.length
              ? `<section class="zenConfirmDims" id="zenConfirmDims" aria-label="Confirm dimensions">
                  <div class="zenConfirmHead">
                    <div class="zenConfirmTitleRow">
                      <strong>Confirm dimensions</strong>
                      <span class="zenConfirmCounts">${measuredCount} measured · ${estimatedCount} estimated</span>
                    </div>
                    <button type="button" id="zenApplyDimsBtn" class="zenApplyDimsBtn" ${state.busy ? "disabled" : ""}>Apply dims</button>
                  </div>
                  <div class="zenDimGrid">
                    ${intakeDims
                      .map((dim) => {
                        const isMeasured = dim?.provenance === "measured";
                        const evText =
                          dim?.evidence ||
                          (isMeasured
                            ? "Measured from drawing or calibration"
                            : "Estimated from proportions");
                        const valStr = formatDimInputVal(dim?.value_mm, units);
                        return `<div class="zenDimChip">
                          <div class="zenDimChipTop">
                            <span class="zenDimLabel">${esc(dim?.label || dim?.key || "Dimension")}</span>
                            <span class="zenProvBadge ${isMeasured ? "isMeasured" : "isEstimated"}" title="${esc(evText)}">${isMeasured ? "Measured" : "Estimated"}</span>
                          </div>
                          <div class="zenDimInputRow">
                            <input type="number" step="any" min="0.01" class="zenDimInput" data-dim-key="${esc(dim?.key || "")}" value="${esc(valStr)}" aria-label="${esc(dim?.label || dim?.key || "Dimension")} (${esc(units)})" ${state.busy ? "disabled" : ""}>
                            <span class="zenDimUnit">${esc(units)}</span>
                          </div>
                        </div>`;
                      })
                      .join("")}
                  </div>
                </section>`
              : ""
          }
        </div>`
      : "";

    screen.innerHTML = `<div class="zenWorkspace zenDesignMode" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-design">
      <div class="zenDesignGrid">
        <section class="zenStageCard" aria-label="Visual preview">
          <div class="zenViewportWrap" id="zenViewportWrap">
            <div class="zenViewportTopBar">
              <div class="zenSummaryPill" id="zenSummaryPill">
                <span class="zenPillTitle">${esc(p?.title || (p?.name ? label(p.name) : "New concept"))}</span>
                ${
                  activeDomain !== "wood" || state.intakeMeta
                    ? `<span class="zenDomainTag">${esc(DOMAIN_LABELS[activeDomain] || label(activeDomain))}</span>`
                    : ""
                }
                ${dimsText ? `<span class="zenPillMeta" id="zenPillDims">${esc(dimsText)}</span>` : `<span class="zenPillMeta" id="zenPillDims">Describe dimensions or drop a reference</span>`}
                ${toteText ? `<span class="zenPillMeta">${esc(toteText)}</span>` : ""}
                ${
                  finishInfo
                    ? `<span class="zenPillFinish">${renderSwatchDotsHtml(finishInfo)}${esc(finishInfo.label)}</span>`
                    : ""
                }
              </div>

              <div class="zenViewportTopRight">
                <div class="zenHistorySwitch" role="group" aria-label="Undo and redo">
                  <button type="button" id="zenUndoBtn" title="Undo (Ctrl+Z)" ${canUndo ? "" : "disabled"}>Undo</button>
                  <button type="button" id="zenRedoBtn" title="Redo (Ctrl+Y)" ${canRedo ? "" : "disabled"}>Redo</button>
                </div>
                ${
                  canReset3d
                    ? `<button type="button" id="zenReset3dBtn" class="zenResetBtn" title="Restore original built 3D model" ${state.busy ? "disabled" : ""}>Reset 3D</button>`
                    : ""
                }
                <button type="button" id="zenMotion" class="zenResetBtn" ${state.busy ? "disabled" : ""}>Motion &amp; live drafts</button>
                <div class="zenViewSwitch" role="group" aria-label="Preview mode">
                  <button type="button" id="zenMode3dBtn" aria-pressed="${!showPhotoreal}">3D Studio</button>
                  <button type="button" id="zenModePhotoBtn" aria-pressed="${showPhotoreal}" ${canPhotorealView ? "" : "disabled"}>Photoreal</button>
                </div>
                ${
                  showPhotoreal && activeImage
                    ? `<button type="button" id="zenBuild3dBtn" class="zenBuild3dBtn" title="Extract dimensions and build grounded 3D CAD from this render" ${state.busy ? "disabled" : ""}>${zenIcon("cube")}<span>Build 3D from this</span></button>`
                    : ""
                }
                ${
                  photorealReady
                    ? `<button type="button" id="zenRenderRealisticBtn" class="zenRenderBtn" title="${esc(photoBtnTitle)}" ${state.busy ? "disabled" : ""}>${icon("assistant")}<span>${esc(renderBtnText)}</span></button>`
                    : ""
                }
              </div>
            </div>

            <div class="zenCanvasHost" id="zenCanvasHost">
              ${
                showPhotoreal
                  ? `<img class="zenPhotorealImg" src="${esc(activeImage)}" alt="Photorealistic studio concept render">`
                  : state.previewMeshes?.length
                    ? `<canvas id="zenCanvas" aria-label="Interactive 3D concept model. Drag to rotate, scroll to zoom."></canvas>`
                    : `<div class="zenCanvasEmpty">
                        ${icon("design")}
                        <h2>Drop anything or describe your build</h2>
                        <p>Drop or paste photos, sketches, screenshots or PDF drawings here.</p>
                      </div>`
              }
            </div>

            ${
              !showPhotoreal && state.previewMeshes?.length
                ? `<div class="zenCanvasCamBar" role="group" aria-label="Camera shortcuts">
                    <button type="button" data-zen-cam="iso">Iso</button>
                    <button type="button" data-zen-cam="front">Front</button>
                    <button type="button" data-zen-cam="top">Top</button>
                    <button type="button" data-zen-cam="reset">Reset</button>
                  </div>`
                : ""
            }
          </div>

          <div class="cartHost" id="zenCartMotion"></div>
          ${intakeInsightsHtml}

          ${
            state.concepts.length
              ? `<div class="zenConceptStripWrap">
                  <div class="zenConceptStripHead">
                    <span>Concept history</span>
                    <small>${state.concepts.length} saved</small>
                  </div>
                  <div class="zenConceptStrip" id="zenConceptStrip" role="list">
                    ${state.concepts
                      .map((c, idx) => {
                        const imgUrl = safeImageUrl(c.image_data_url);
                        const isActive = c.id === activeConcept?.id;
                        const cFinish = resolveFinishInfo(c.spec, finishes);
                        return `<button type="button" role="listitem" class="zenConceptCard ${isActive ? "isActive" : ""}" data-concept-id="${esc(c.id)}">
                          <span class="zenConceptThumb">
                            ${
                              imgUrl
                                ? `<img src="${esc(imgUrl)}" alt="">`
                                : `<span class="zenConceptThumbIcon">${icon("design")}</span>`
                            }
                          </span>
                          <span class="zenConceptMeta">
                            <strong class="zenConceptTitle">${renderSwatchDotsHtml(cFinish)}<span>${esc(c.label || `Concept ${idx + 1}`)}</span></strong>
                            <small>${esc(c.mode === "photoreal" ? "Photoreal" : "3D Studio")}</small>
                          </span>
                        </button>`;
                      })
                      .join("")}
                  </div>
                </div>`
              : ""
          }
        </section>

        <section class="zenChatCard" aria-label="Design conversation">
          <div class="zenChatHeader">
            <div class="zenChatHeaderTop">
              <h1>Design your build</h1>
              ${
                !p?.name &&
                (state.messages.length ||
                  state.concepts.length ||
                  state.intakeMeta ||
                  state.referencePreviewUrl ||
                  state.stagedAttachment)
                  ? `<button type="button" id="zenClearDraftBtn" class="zenClearDraftBtn" ${state.busy ? "disabled" : ""}>New draft</button>`
                  : ""
              }
            </div>
            ${
              !hasMessages
                ? `<p>Shape proportions, storage capacity, hardware, and finish — or drop an image, sketch, or PDF.</p>`
                : ""
            }
          </div>

          <div class="zenThread" id="zenThread" aria-live="polite">
            ${
              hasMessages
                ? state.messages
                    .map((msg) => {
                      const isUser = msg.role === "user";
                      const swatch = msg.swatch;
                      const warns = Array.isArray(msg.warnings) ? msg.warnings : [];
                      const msgAttThumb = safeImageUrl(msg.attachmentThumb || "");
                      return `<article class="zenMsg ${isUser ? "isUser" : "isAssistant"}">
                        <div class="zenMsgBubble">
                          ${
                            msg.attachmentName
                              ? `<div class="zenMsgAttachment">
                                  ${
                                    msg.isPdf
                                      ? `<span class="zenIntakePdfBadge">PDF</span>`
                                      : msgAttThumb
                                        ? `<img class="zenMsgAttachmentThumb" src="${esc(msgAttThumb)}" alt="">`
                                        : ""
                                  }
                                  <span>${esc(msg.attachmentName)}</span>
                                </div>`
                              : ""
                          }
                          <div class="zenMsgText">${formatRichText(msg.text)}</div>
                          ${
                            swatch
                              ? `<div class="zenMsgSwatch">${renderSwatchDotsHtml(swatch)}<span>${esc(swatch.label)}</span></div>`
                              : ""
                          }
                          ${
                            warns.length
                              ? `<ul class="zenMsgWarnings">${warns.map((w) => `<li>${esc(w.action || w)}</li>`).join("")}</ul>`
                              : ""
                          }
                          ${
                            msg.toml
                              ? `<details class="zenTomlDetails"><summary>Generated parameters</summary><pre>${esc(msg.toml)}</pre></details>`
                              : ""
                          }
                        </div>
                      </article>`;
                    })
                    .join("") +
                  (state.busy &&
                  (state.intakeBusy ||
                    state.engineId !== "offline" ||
                    state.liveAsync ||
                    state.activeTurnId)
                    ? `<article class="zenMsg isAssistant isPending" id="zenLiveMsg">
                        <div class="zenMsgBubble">
                          <div class="zenMsgText" id="zenLiveBubbleText">${formatRichText(visibleLiveText(state.liveStreamText, state.liveStatus))}</div>
                        </div>
                      </article>`
                    : "")
                : `<div class="zenThreadEmpty">
                    <p>Tell me what you're making, or attach a photo, sketch, screenshot, or PDF drawing.</p>
                    <div class="zenStarterChips" aria-label="Starter ideas">
                      ${STARTER_CHIPS.map(
                        (chip) =>
                          `<button type="button" class="zenChip" data-zen-chip="${esc(chip)}" ${state.busy ? "disabled" : ""}>${esc(chip)}</button>`,
                      ).join("")}
                    </div>
                  </div>`
            }
          </div>

          <form id="zenChatForm" class="zenComposer">
            ${intakeBarHtml}
            <input type="file" multiple id="zenFileInput" class="visually-hidden" accept="image/png,image/jpeg,image/webp,application/pdf,image/svg+xml,.png,.jpg,.jpeg,.webp,.pdf,.svg">
            <label for="zenChatInput" class="visually-hidden">Describe your design or ask for a change</label>
            <textarea id="zenChatInput" rows="2" maxlength="2000" placeholder="${esc(composerPlaceholder)}" spellcheck="true" ${state.busy ? "disabled" : ""}></textarea>
            <span class="zenComposerHint" id="zenComposerStatus" role="status">${esc(state.liveStatus || (state.busy ? "Updating design…" : idleHint))}</span>
            <div class="zenComposerActions">
              <div class="zenComposerMeta">
                <button type="button" id="zenAttachBtn" class="zenAttachBtn" title="Attach up to 12 references (PNG, JPG, WebP, SVG, PDF · 12 MiB total)" ${state.busy ? "disabled" : ""}>${zenIcon("paperclip")}<span>Attach</span></button>
                <button type="button" id="zenEnginePill" class="zenEnginePill" aria-haspopup="dialog" aria-label="AI engine: ${esc(pillText)}" title="${esc(pillTitle)}" ${state.busy ? "disabled" : ""}>${icon("assistant")}<span>${esc(pillText)}</span></button>
                <div class="zenVisualModeWrap">
                  <label class="visually-hidden" for="zenVisualMode">Visual output mode</label>
                  <select id="zenVisualMode" aria-label="Visual mode">
                    <option value="auto" ${state.visualMode === "auto" ? "selected" : ""}>Auto</option>
                    <option value="grounded3d" ${state.visualMode === "grounded3d" || state.visualMode === "3d" ? "selected" : ""}>3D Studio</option>
                    <option value="photoreal" ${state.visualMode === "photoreal" ? "selected" : ""}>Photoreal AI</option>
                  </select>
                </div>
              </div>
              <div class="row">
                ${
                  state.busy && (state.engineId !== "offline" || state.liveAsync || state.activeTurnId)
                    ? `<button type="button" id="zenStopBtn" class="zenStopBtn" ${state.stopRequested || !state.activeTurnId ? "disabled" : ""}>${state.stopRequested ? "Stopping…" : "Stop"}</button>`
                    : ""
                }
                <button type="submit" id="zenSendBtn" class="zenSendBtn" ${state.busy ? "disabled" : ""}>${icon("send")}<span>${state.intakeBusy ? "Analyzing…" : att ? (multi ? `Build from ${viewsToBuild.length}` : "Build") : editingPhotoreal ? "Edit photo" : "Send"}</span></button>
              </div>
            </div>
          </form>

          <div class="zenStageFooter">
            <button type="button" id="zenPromoteBtn" class="zenPrimaryCta" ${!canPromote || state.busy ? "disabled" : ""}>Form · Fit · Function →</button>
          </div>
        </section>
      </div>
    </div>`;

    applySwatchColors(screen);

    const restoredInput = $("#zenChatInput", screen);
    if (restoredInput) {
      if (draftText && !restoredInput.value) restoredInput.value = draftText;
      if (hadInputFocus) restoredInput.focus();
    }

    const threadEl = $("#zenThread", screen);
    if (threadEl) threadEl.scrollTop = threadEl.scrollHeight;

    const mount3d = () => {
      viewer?.dispose?.();
      if (viewer) removeView(viewer);
      viewer = null;
      const canvas = $("#zenCanvas", screen);
      if (canvas && state.previewMeshes?.length && !showPhotoreal) {
        viewer = showMesh(canvas, state.previewMeshes, activeDomain || "wood", true, views, {
          motionHost: $("#zenCartMotion", screen),
          units,
          zen: true,
          preserveDrawingBuffer: true,
        });
        if (viewer) {
          viewer.act?.("edges", Boolean(getSetting("viewer.show_edges", true)));
          viewer.act?.("keepouts", Boolean(getSetting("viewer.show_keepouts", true)));
          viewer.act?.("hardware", Boolean(getSetting("viewer.show_hardware", true)));
          const defCam = getSetting("viewer.default_camera", "iso");
          if (defCam && defCam !== "iso") viewer.act?.(defCam);
        }
      }
    };
    mount3d();

    const thumbConceptId = state.pendingThumbConceptId;
    if (
      thumbConceptId &&
      !showPhotoreal &&
      viewer &&
      $("#zenCanvas", screen) &&
      state.concepts.some((c) => c.id === thumbConceptId)
    ) {
      state.pendingThumbConceptId = null;
      requestAnimationFrame(() => {
        if (ticket !== getGeneration() || !viewer) return;
        const cEl = $("#zenCanvas", screen);
        if (!cEl || !cEl.isConnected) return;
        let thumbUrl = "";
        try {
          viewer.act?.("units", units);
          const png = viewer.snapshot?.("image/png") || "";
          if (png && png.length <= 1_200_000) {
            thumbUrl = png;
          } else {
            thumbUrl =
              viewer.snapshot?.("image/jpeg") ||
              captureCanvasPng(cEl, viewer, units) ||
              "";
          }
        } catch {
          thumbUrl = captureCanvasPng(cEl, viewer, units) || "";
        }
        const safeThumb = safeImageUrl(thumbUrl);
        if (!safeThumb) return;
        const targetConcept = state.concepts.find((c) => c.id === thumbConceptId);
        if (targetConcept) targetConcept.image_data_url = safeThumb;
        const cardThumb = $(
          `.zenConceptCard[data-concept-id="${CSS.escape(thumbConceptId)}"] .zenConceptThumb`,
          screen,
        );
        if (cardThumb) {
          cardThumb.innerHTML = `<img src="${esc(safeThumb)}" alt="">`;
        }
      });
    }

    const activeConceptCard = $(
      "#zenConceptStrip .zenConceptCard.isActive",
      screen,
    );
    if (activeConceptCard) {
      requestAnimationFrame(() => {
        activeConceptCard.scrollIntoView?.({
          behavior: "smooth",
          inline: "nearest",
          block: "nearest",
        });
      });
    }

    all("[data-zen-cam]", screen).forEach((b) => {
      b.onclick = () => viewer?.act?.(b.dataset.zenCam);
    });

    const performUndo = () => {
      if (state.busy || !state.undoStack.length) return;
      const snap = state.undoStack.pop();
      const redoSnap = captureSnapshot(state);
      const curConcept =
        state.concepts.find((c) => c.id === state.activeConceptId) ||
        state.concepts[state.concepts.length - 1] ||
        null;
      if (isPhotorealConcept(curConcept) && redoSnap.viewMode === "3d") {
        redoSnap.viewMode = "photoreal";
        redoSnap.visualMode = "photoreal";
      }
      state.redoStack.push(redoSnap);
      restoreSnapshot(state, snap);
      paintShell();
    };

    const performRedo = () => {
      if (state.busy || !state.redoStack.length) return;
      const snap = state.redoStack.pop();
      state.undoStack.push(captureSnapshot(state));
      if (state.undoStack.length > 30) state.undoStack.shift();
      restoreSnapshot(state, snap);
      paintShell();
    };

    click("#zenUndoBtn", performUndo, screen);
    click("#zenRedoBtn", performRedo, screen);
    click("#zenMotion", () => {
      openMotion(state.spec, (draft, preview) => {
        if (ticket !== getGeneration()) return;
        pushUndoSnapshot(state, captureSnapshot(state));
        state.spec = cloneSpec(draft.spec);
        state.previewMeshes = preview.meshes;
        state.previewMetrics = preview.metrics;
        state.viewMode = "3d";
        state.visualMode = "grounded3d";
        state.intakeMeta = null;
        state.referencePreviewUrl = "";
        state.referenceViews = [];
        state.stagedAttachment = null;
        state.messages.push({role: "assistant", text: "Loaded live draft " + draft.name});
        paintShell();
      });
    }, screen);
    click(
      "#zenClearDraftBtn",
      () => {
        if (state.busy || p?.name) return;
        sessionCache.delete("__new__");
        setZenStage("design");
      },
      screen,
    );
    click(
      "#zenReset3dBtn",
      () => {
        if (state.busy || !state.originalProjectMeshes?.length) return;
        pushUndoSnapshot(state, captureSnapshot(state));
        state.previewMeshes = state.originalProjectMeshes;
        state.spec = cloneSpec(state.originalProjectSpec) || state.spec;
        state.viewMode = "3d";
        if (state.visualMode === "photoreal") state.visualMode = "grounded3d";
        paintShell();
        toast("Restored original project 3D model.");
      },
      screen,
    );

    click(
      "#zenMode3dBtn",
      () => {
        state.viewMode = "3d";
        if (state.visualMode === "photoreal") state.visualMode = "grounded3d";
        paintShell();
      },
      screen,
    );

    click(
      "#zenModePhotoBtn",
      () => {
        if (!canPhotorealView || !activePhotorealConcept) return;
        state.viewMode = "photoreal";
        state.visualMode = "photoreal";
        state.activeConceptId = activePhotorealConcept.id;
        paintShell();
      },
      screen,
    );

    const openZenEngineDialog = () => {
      let options = zenEngineOptions(state);
      let draftEngine = options.some(
        (o) => o.id === state.engineId && isZenEngineSelectable(o, state),
      )
        ? state.engineId
        : "offline";
      let draftModel = state.engineModel || "";

      const imgProviders = [
        {
          id: "grounded3d",
          name: "3D Studio only (Off)",
          ready: true,
          models: [],
          default_model: "",
        },
        ...(state.providers || []).filter(
          (pr) => pr && (pr.id === "gemini" || pr.id === "openai"),
        ),
      ];
      let draftImageProvider = imgProviders.some(
        (pr) =>
          pr.id === state.imageProvider &&
          (pr.id === "grounded3d" || (!state.demo && pr.ready)),
      )
        ? state.imageProvider
        : "grounded3d";
      let draftImageModel = state.imageModel || "";
      let probingId = "";
      let probeNote = "";

      const renderDlgContent = () => {
        options = zenEngineOptions(state);
        const selectedOpt =
          options.find((o) => o.id === draftEngine) || options[0];
        const rawModels = Array.isArray(selectedOpt?.models)
          ? selectedOpt.models
          : [];
        const modelIds = rawModels.map(modelIdOf).filter(Boolean);
        if (modelIds.length && !modelIds.includes(draftModel)) {
          draftModel = selectedOpt?.default_model || modelIds[0] || "";
        } else if (!modelIds.length && selectedOpt?.id === "offline") {
          draftModel = "";
        }
        const canLoadSubModels =
          isSubEngine(selectedOpt) &&
          !state.demo &&
          selectedOpt?.ready &&
          !modelIds.length;

        const selectedImgOpt =
          imgProviders.find((x) => x.id === draftImageProvider) || imgProviders[0];
        const imgModels = Array.isArray(selectedImgOpt?.models)
          ? selectedImgOpt.models.filter((m) => m && m !== "grounded-3d")
          : [];
        if (imgModels.length && !imgModels.includes(draftImageModel)) {
          draftImageModel = selectedImgOpt?.default_model || imgModels[0] || "";
        } else if (!imgModels.length) {
          draftImageModel = "";
        }

        return `<div class="row">
          <h1 class="dialogTitle" id="zenEngineDlgTitle">AI models for Visual Designer</h1>
          <div class="grow"></div>
          ${tiny("zenEngineDlgClose", "Close", "close")}
        </div>
        <p>Pick one engine &amp; model for design chat and one for photoreal concept images.</p>
        <div class="engineDialogSection">
          <h2 class="engineDialogSectionTitle">Design chat &amp; 3D layout</h2>
          <div class="engineDialogList" role="radiogroup" aria-label="Design chat engine">
            ${options
              .map((opt) => {
                const selectable = isZenEngineSelectable(opt, state);
                const isSelected = opt.id === draftEngine;
                const statusText =
                  opt.id === "offline"
                    ? "Ready"
                    : state.demo && opt.remote
                      ? "Personal only"
                      : opt.ready
                        ? "Ready"
                        : opt.installed
                          ? "Sign in required"
                          : "Not detected";
                return `<button type="button" class="engineDialogOption${isSelected ? " isSelected" : ""}" role="radio" aria-checked="${isSelected}" data-pick-engine="${esc(opt.id)}" ${selectable ? "" : "disabled"}>
                  <div class="row">
                    <strong>${esc(opt.name || label(opt.id))}</strong>
                    <span class="routeTag">${esc(engineRouteLabel(opt))}</span>
                    ${opt.installed && opt.version ? `<span class="tag good">v${esc(opt.version)}</span>` : ""}
                    <span class="grow"></span>
                    <span class="tag ${selectable ? "good" : "emptyKey"}">${esc(statusText)}</span>
                  </div>
                  <p>${esc(opt.detail || opt.setup_hint || "")}</p>
                </button>`;
              })
              .join("")}
          </div>
          ${
            canLoadSubModels
              ? `<div class="engineDialogInlineRow">
                  <button type="button" id="zenDlgLoadModels" class="loadModelsBtn" ${probingId ? "disabled" : ""}>${icon("refresh")}<span>${probingId ? "Loading models…" : `Connect &amp; list ${engineDisplayName(selectedOpt, selectedOpt.id)} models`}</span></button>
                </div>`
              : ""
          }
          ${probeNote ? `<p class="keyResult" role="status">${esc(probeNote)}</p>` : ""}
          ${
            modelIds.length
              ? `<label class="engineDialogModel">Chat model
                  <select id="zenEngineModelSelect" aria-label="Engine model">${renderModelOptionsHtml(
                    selectedOpt.id,
                    rawModels,
                    draftModel,
                    {
                      ...(!state.demo ? getCachedProbedModels(selectedOpt.id).labels : {}),
                      ...(selectedOpt.model_labels || {}),
                    },
                  )}</select>
                </label>`
              : ""
          }
        </div>
        <div class="engineDialogSection">
          <h2 class="engineDialogSectionTitle">Photoreal concept images</h2>
          <div class="engineDialogInlineRow">
            <select id="zenImageProviderSelect" aria-label="Photoreal image provider">
              ${imgProviders
                .map((pr) => {
                  const selectable =
                    pr.id === "grounded3d" || (!state.demo && Boolean(pr.ready));
                  const suffix =
                    pr.id === "grounded3d"
                      ? "Off"
                      : state.demo
                        ? "Personal only"
                        : pr.ready
                          ? "Key saved"
                          : "No key";
                  return `<option value="${esc(pr.id)}" ${pr.id === draftImageProvider ? "selected" : ""} ${selectable ? "" : "disabled"}>${esc(pr.name)} · ${esc(suffix)}</option>`;
                })
                .join("")}
            </select>
            ${
              imgModels.length
                ? `<select id="zenImageModelSelect" aria-label="Photoreal image model">${renderModelOptionsHtml(
                    draftImageProvider,
                    imgModels,
                    draftImageModel,
                    selectedImgOpt?.model_labels || {},
                  )}</select>`
                : ""
            }
          </div>
        </div>
        <div class="row dialogActions">
          <button type="button" id="zenEngineKeysBtn" class="jumpBtn">${icon("settings")}<span>Settings</span></button>
          <span class="grow"></span>
          ${btn("zenEngineCancelBtn", "Cancel")}
          ${btn("zenEngineApplyBtn", "Apply", "check", "primary")}
        </div>`;
      };

      const dlg = openDialog(renderDlgContent(), {
        closedBy: "any",
        labelledBy: "zenEngineDlgTitle",
        focusSelector: ".engineDialogOption.isSelected, .engineDialogOption",
      });
      if (!dlg) return;

      const wireDlg = () => {
        $("#zenEngineDlgClose", dlg)?.addEventListener("click", () =>
          closeDialog("cancel"),
        );
        $("#zenEngineCancelBtn", dlg)?.addEventListener("click", () =>
          closeDialog("cancel"),
        );
        $("#zenEngineKeysBtn", dlg)?.addEventListener("click", () => {
          closeDialog("keys");
          go?.("keys", null, "modelRolesCard");
        });
        $("#zenEngineApplyBtn", dlg)?.addEventListener("click", () => {
          const finalChatModel =
            draftEngine === "offline" ? null : draftModel || null;
          const finalImgModel =
            draftImageProvider === "grounded3d" ? null : draftImageModel || null;
          setRoleConfig("design_chat", draftEngine, finalChatModel);
          setRoleConfig("design_image", draftImageProvider, finalImgModel);
          state.engineId = draftEngine;
          state.engineModel = finalChatModel;
          state.imageProvider = draftImageProvider;
          state.imageModel = finalImgModel;
          closeDialog("apply");
          paintShell();
        });
        $("#zenEngineModelSelect", dlg)?.addEventListener("change", (e) => {
          draftModel = e.target.value;
        });
        $("#zenImageProviderSelect", dlg)?.addEventListener("change", (e) => {
          draftImageProvider = e.target.value;
          const nextImgOpt = imgProviders.find((x) => x.id === draftImageProvider);
          draftImageModel =
            draftImageProvider === "grounded3d"
              ? ""
              : nextImgOpt?.default_model || nextImgOpt?.models?.[0] || "";
          dlg.innerHTML = renderDlgContent();
          wireDlg();
          $("#zenImageProviderSelect", dlg)?.focus();
        });
        $("#zenImageModelSelect", dlg)?.addEventListener("change", (e) => {
          draftImageModel = e.target.value;
        });
        $("#zenDlgLoadModels", dlg)?.addEventListener("click", async () => {
          if (probingId) return;
          probingId = draftEngine;
          probeNote = "Loading models…";
          dlg.innerHTML = renderDlgContent();
          wireDlg();
          try {
            const res = await api("agent", {
              action: "models",
              provider: probingId,
            });
            if (res?.ok) {
              cacheProbedModels(probingId, res);
              const row = (state.engines || []).find((x) => x && x.id === probingId);
              if (row) {
                row.models = Array.isArray(res.models) ? res.models : [];
                row.model_labels = res.model_labels || {};
                row.default_model = res.default_model || row.models[0] || "";
                row.ready = true;
              }
              draftModel =
                res.default_model || modelIdOf(res.models?.[0]) || draftModel;
              probeNote =
                res.detail || `Loaded ${res.models?.length || 0} models.`;
            } else {
              probeNote = res?.detail || "Could not load models.";
            }
          } catch (err) {
            probeNote = err.message || "Could not load models.";
          } finally {
            probingId = "";
            if (dlg.isConnected) {
              dlg.innerHTML = renderDlgContent();
              wireDlg();
              $("#zenEngineModelSelect", dlg)?.focus();
            }
          }
        });
        all("[data-pick-engine]", dlg).forEach((optBtn) => {
          optBtn.addEventListener("click", () => {
            const nextId = optBtn.dataset.pickEngine;
            const nextOpt = options.find((o) => o.id === nextId);
            if (!nextOpt || !isZenEngineSelectable(nextOpt, state)) return;
            draftEngine = nextId;
            probeNote = "";
            draftModel =
              nextOpt.default_model || modelIdOf(nextOpt.models?.[0]) || "";
            dlg.innerHTML = renderDlgContent();
            wireDlg();
            $(`[data-pick-engine="${nextId}"]`, dlg)?.focus();
          });
        });
      };
      wireDlg();
    };

    click("#zenEnginePill", openZenEngineDialog, screen);

    click(
      "#zenStopBtn",
      async () => {
        if (!state.activeTurnId || state.stopRequested) return;
        state.stopRequested = true;
        state.liveStatus = "Stopping…";
        updateZenLiveUi();
        try {
          await api(
            "designer",
            { action: "interrupt", turn_id: state.activeTurnId },
            null,
            { global: true },
          );
        } catch (err) {
          if (!isAbortError(err)) toast(err.message);
        }
      },
      screen,
    );

    const modeSelect = $("#zenVisualMode", screen);
    if (modeSelect) {
      modeSelect.onchange = () => {
        state.visualMode = modeSelect.value;
        paintShell();
      };
    }

    const applyDesignerRes = (
      res,
      effectiveMode,
      fallbackText = "",
      beforeSnap = null,
    ) => {
      if (beforeSnap) pushUndoSnapshot(state, beforeSnap);
      if (res?.spec) state.spec = res.spec;
      if (Array.isArray(res?.preview_meshes) && res.preview_meshes.length) {
        state.previewMeshes = res.preview_meshes;
      }
      if (res?.preview_metrics) state.previewMetrics = res.preview_metrics;

      if (res?.concept) {
        const isPhotoRes =
          safeImageUrl(res.concept.image_data_url) &&
          (effectiveMode === "photoreal" || res.concept.mode === "photoreal");
        const storedConcept = {
          ...res.concept,
          ...(isPhotoRes ? {} : { image_data_url: "" }),
          spec: cloneSpec(state.spec),
          ...(Array.isArray(res?.preview_meshes) && res.preview_meshes.length
            ? {
                preview_meshes: res.preview_meshes,
                preview_metrics: res.preview_metrics || null,
              }
            : state.previewMeshes?.length
              ? {
                  preview_meshes: state.previewMeshes,
                  preview_metrics: state.previewMetrics || null,
                }
              : {}),
        };
        const existsIdx = state.concepts.findIndex(
          (c) => c.id === storedConcept.id,
        );
        if (existsIdx >= 0) state.concepts[existsIdx] = storedConcept;
        else state.concepts.push(storedConcept);
        state.activeConceptId = storedConcept.id;
        if (isPhotoRes) {
          state.viewMode = "photoreal";
          state.visualMode = "photoreal";
        } else if (state.previewMeshes?.length) {
          state.viewMode = "3d";
          state.pendingThumbConceptId = storedConcept.id;
        }
      }

      const swatch = resolveFinishInfo(res?.spec || state.spec, state.finishes);
      state.messages.push({
        role: "assistant",
        text:
          res?.reply ||
          res?.text ||
          res?.content ||
          fallbackText ||
          "Updated design preview.",
        swatch,
        toml: res?.toml_preview || "",
        warnings: res?.warnings || [],
      });
    };

    const runPrompt = async (
      message,
      modeOverride = null,
      { engineOverride = null, freshFrom3d = false } = {},
    ) => {
      const trimmed = String(message || "").trim();
      if (!trimmed || state.busy) return;
      const activeConceptNow =
        state.concepts.find((c) => c.id === state.activeConceptId) ||
        state.concepts[state.concepts.length - 1] ||
        null;
      const activePhotoNow = isPhotorealConcept(activeConceptNow)
        ? activeConceptNow
        : [...state.concepts].reverse().find(isPhotorealConcept) || null;
      const editingPhotoreal =
        !modeOverride &&
        !freshFrom3d &&
        isPhotorealChatActive(state, activePhotoNow);
      const rawMode =
        modeOverride ||
        (editingPhotoreal ? "photoreal" : state.visualMode || "auto");
      const effectiveMode = rawMode === "3d" ? "grounded3d" : rawMode;
      const canvas = $("#zenCanvas", screen);
      const referencePng = captureCanvasPng(canvas, viewer, units);
      const usePreviousImage =
        effectiveMode === "photoreal" &&
        !freshFrom3d &&
        Boolean(activePhotoNow && safeImageUrl(activePhotoNow.image_data_url));
      const activeEngine =
        engineOverride ||
        (editingPhotoreal ? "offline" : state.engineId || "offline");
      const activeModel =
        activeEngine !== state.engineId ? null : state.engineModel;
      const useAsync =
        activeEngine !== "offline" || effectiveMode === "photoreal";
      const chosenImageProvider =
        state.imageProvider === "gemini" || state.imageProvider === "openai"
          ? state.imageProvider
          : null;
      const photoParams =
        effectiveMode === "photoreal"
          ? {
              ...(chosenImageProvider ? { provider: chosenImageProvider } : {}),
              ...(chosenImageProvider && state.imageModel
                ? { model: state.imageModel }
                : {}),
            }
          : {};

      const beforeSnap = captureSnapshot(state);
      state.messages.push({ role: "user", text: trimmed });
      state.busy = true;
      state.liveAsync = useAsync;
      state.activeTurnId = null;
      state.stopRequested = false;
      state.liveStreamText = "";
      state.liveStatus = editingPhotoreal
        ? "Editing photorealistic view…"
        : effectiveMode === "photoreal"
          ? "Starting photoreal render…"
          : activeEngine === "offline"
            ? "Updating design…"
            : `Starting ${enginePillLabel(state)}…`;
      paintShell();

      try {
        const previousUploadUrl = usePreviousImage
          ? await shrinkDataUrlForUpload(activePhotoNow.image_data_url)
          : null;
        if (ticket !== getGeneration()) return;

        const defaultFinish = getSetting("designer.default_finish", "natural-birch");
        const initialSpec =
          !state.spec && !p?.name && defaultFinish && defaultFinish !== "natural-birch"
            ? { appearance: { frame_color: defaultFinish, panel_color: defaultFinish } }
            : state.spec;
        const payload = {
          action: useAsync ? "start_prompt" : "prompt",
          message: trimmed,
          ...(p?.name ? { name: p.name } : {}),
          ...(initialSpec ? { spec: initialSpec } : {}),
          mode: effectiveMode,
          ...(useAsync
            ? {
                engine: activeEngine,
                ...(activeModel ? { engine_model: activeModel } : {}),
              }
            : {}),
          ...photoParams,
          ...(usePreviousImage && activePhotoNow?.id
            ? { previous_concept_id: activePhotoNow.id }
            : {}),
          ...(previousUploadUrl
            ? { previous_image_data_url: previousUploadUrl }
            : {}),
          ...(!usePreviousImage && referencePng
            ? { reference_png: referencePng }
            : {}),
        };

        if (!useAsync) {
          const res = await api("designer", payload, null, {
            abortKey: "zen:prompt",
          });
          if (ticket !== getGeneration()) return;
          applyDesignerRes(res, effectiveMode, "", beforeSnap);
          return;
        }

        const startRes = await api("designer", payload, null, {
          abortKey: "zen:prompt",
        });
        if (ticket !== getGeneration()) {
          if (startRes?.turn_id) {
            api(
              "designer",
              { action: "interrupt", turn_id: startRes.turn_id },
              null,
              { global: true },
            ).catch(() => {});
          }
          return;
        }
        if (!startRes?.turn_id) {
          applyDesignerRes(startRes, effectiveMode, "", beforeSnap);
          return;
        }

        const turnId = startRes.turn_id;
        state.activeTurnId = turnId;
        state.liveStatus = `${enginePillLabel(state)} is working…`;
        updateZenLiveUi();

        let cursor = 0;
        while (ticket === getGeneration()) {
          await new Promise((resolve) => setTimeout(resolve, 250));
          if (ticket !== getGeneration()) {
            api(
              "designer",
              { action: "interrupt", turn_id: turnId },
              null,
              { global: true },
            ).catch(() => {});
            return;
          }
          const evRes = await api(
            "designer",
            { action: "events", turn_id: turnId, cursor },
            null,
            { abortKey: `zen:events:${turnId}` },
          );
          if (ticket !== getGeneration()) {
            api(
              "designer",
              { action: "interrupt", turn_id: turnId },
              null,
              { global: true },
            ).catch(() => {});
            return;
          }
          if (Number.isFinite(evRes?.cursor)) cursor = evRes.cursor;
          let changed = false;
          for (const ev of evRes?.events || []) {
            if (typeof ev === "string") {
              if (ev) {
                state.liveStreamText += ev;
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
              if (nextStatus && nextStatus !== state.liveStatus) {
                state.liveStatus = nextStatus;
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
                state.liveStreamText += chunk;
                changed = true;
              }
            } else if (typeof ev.text === "string" && ev.text) {
              state.liveStreamText += ev.text;
              changed = true;
            } else if (typeof ev.content === "string" && ev.content) {
              state.liveStreamText += ev.content;
              changed = true;
            } else if (typeof ev.message === "string" && ev.message) {
              if (ev.message !== state.liveStatus) {
                state.liveStatus = ev.message;
                changed = true;
              }
            }
          }
          if (changed) updateZenLiveUi();

          const st = evRes?.status || "running";
          if (st === "done") {
            applyDesignerRes(
              evRes.result || {},
              effectiveMode,
              state.liveStreamText,
              beforeSnap,
            );
            return;
          }
          if (st === "cancelled") {
            const partial = evRes.result || {};
            const partialText =
              partial.reply ||
              partial.text ||
              partial.content ||
              state.liveStreamText;
            if (
              partial.spec ||
              (Array.isArray(partial.preview_meshes) &&
                partial.preview_meshes.length) ||
              partial.concept
            ) {
              applyDesignerRes(
                {
                  ...partial,
                  reply: partialText
                    ? `${partialText}\n\n(Stopped.)`
                    : "Stopped.",
                },
                effectiveMode,
                "",
                beforeSnap,
              );
            } else {
              state.messages.push({
                role: "assistant",
                text: partialText ? `${partialText}\n\n(Stopped.)` : "Stopped.",
              });
            }
            return;
          }
          if (st === "error") {
            const errMsg =
              evRes.error ||
              evRes.result?.error ||
              "Could not update the design.";
            state.messages.push({
              role: "assistant",
              text: errMsg,
            });
            toast(errMsg);
            return;
          }
        }
      } catch (err) {
        if (!isAbortError(err)) {
          state.messages.push({
            role: "assistant",
            text: err.message || "Could not update the design.",
          });
          toast(err.message);
        }
      } finally {
        state.busy = false;
        state.intakeBusy = false;
        state.liveAsync = false;
        state.activeTurnId = null;
        state.stopRequested = false;
        state.liveStatus = "";
        state.liveStreamText = "";
        if (ticket === getGeneration()) {
          paintShell();
          $("#zenChatInput", screen)?.focus();
        }
      }
    };

    const activeVisionConfig = () => {
      const visionRole = getRoleConfig("design_vision");
      const visionProvider =
        !state.demo && visionRole?.engine ? visionRole.engine : "offline";
      const visionModel =
        visionProvider !== "offline" && visionRole?.model
          ? visionRole.model
          : null;
      return { visionProvider, visionModel };
    };

    const runIntake = async (att, promptText = "") => {
      if (!att || state.busy) return;
      const extras = att.others || [];
      const title = extras.length ? (extras.length + 1) + " references" : att.filename;
      const cleanPrompt = String(promptText || "").trim();
      const beforeSnap = captureSnapshot(state);
      const { visionProvider, visionModel } = att.localOnly
        ? { visionProvider: "offline", visionModel: null }
        : activeVisionConfig();
      const imgProvider =
        !att.localOnly && !state.demo &&
        (state.imageProvider === "gemini" || state.imageProvider === "openai")
          ? state.imageProvider
          : null;
      const imgModel = imgProvider && state.imageModel ? state.imageModel : null;

      state.stagedAttachment = null;
      state.messages.push({
        role: "user",
        text: cleanPrompt || `Attached ${title}`,
        attachmentName: title,
        attachmentThumb: att.isPdf ? "" : att.dataUrl,
        isPdf: att.isPdf,
      });
      state.busy = true;
      state.intakeBusy = true;
      state.liveStreamText = "";
      state.liveStatus =
        att.startMode === "photoreal"
          ? `Reading ${title} and rendering photoreal concept…`
          : `Analyzing ${title} for grounded 3D CAD…`;
      paintShell();

      try {
        const payload = {
          op: "designer",
          action: "intake",
          ...(p?.name ? { project: p.name } : {}),
          filename: att.filename,
          mime_type: att.mimeType,
          data_url: att.dataUrl,
          ...(extras.length ? { additional_references: extras.map((item) => ({
            filename: item.filename, mime_type: item.mimeType, data_url: item.dataUrl,
          })) } : {}),
          ...(cleanPrompt ? { prompt: cleanPrompt } : {}),
          start_mode: !att.localOnly && att.startMode === "photoreal" ? "photoreal" : "3d",
          domain_override: att.domainOverride || "auto",
          ...(att.calibration ? { calibration: att.calibration } : {}),
          vision_provider: visionProvider,
          ...(visionModel ? { vision_model: visionModel } : {}),
          ...(imgProvider ? { image_provider: imgProvider } : {}),
          ...(imgModel ? { image_model: imgModel } : {}),
        };
        const res = await postIntake(payload, { abortKey: "zen:intake" });
        if (ticket !== getGeneration()) return;

        pushUndoSnapshot(state, beforeSnap);
        if (extras.length) {
          const message = state.messages[state.messages.length - 1];
          message.attachmentThumb = res.reference_preview_url;
          message.isPdf = false;
        }
        state.referenceViews = [att, ...extras].map((item, i) => ({
          name: "View " + (i+1) + (i === 0 ? " · Main" : ""),
          url: item.isPdf ? "" : safeImageUrl(item.dataUrl),
        }));
        state.referencePreviewUrl =
          res?.reference_preview_url || (!att.isPdf ? att.dataUrl : "");
        state.intakeMeta = {
          intake_id: res?.intake_id || "",
          intake_ids: res?.intake_ids || [],
          domain: res?.domain || "wood",
          domain_confidence: res?.domain_confidence ?? null,
          source_kind: res?.source_kind || "",
          summary: res?.summary || "",
          units: res?.units || units,
          dimensions: Array.isArray(res?.dimensions) ? res.dimensions : [],
          missing_dimensions: Array.isArray(res?.missing_dimensions)
            ? res.missing_dimensions
            : [],
          calibration: att.calibration ? cloneJson(att.calibration, null) : null,
        };
        if (res?.spec) state.spec = res.spec;
        if (Array.isArray(res?.preview_meshes) && res.preview_meshes.length) {
          state.previewMeshes = res.preview_meshes;
        }
        if (res?.preview_metrics) state.previewMetrics = res.preview_metrics;

        const photoUrl = safeImageUrl(res?.photoreal?.image_data_url || "");
        if (res?.start_mode === "photoreal" && photoUrl) {
          const photoConcept = {
            id: `intake-photo-${Date.now()}`,
            mode: "photoreal",
            label: res.photoreal?.caption || att.filename || "Photoreal concept",
            image_data_url: photoUrl,
            provider: res.photoreal?.provider || "",
            model: res.photoreal?.model || "",
            spec: cloneSpec(state.spec),
            ...(state.previewMeshes?.length
              ? {
                  preview_meshes: state.previewMeshes,
                  preview_metrics: state.previewMetrics || null,
                }
              : {}),
          };
          state.concepts.push(photoConcept);
          state.activeConceptId = photoConcept.id;
          state.viewMode = "photoreal";
          state.visualMode = "photoreal";
        } else {
          const cadConcept = {
            id: `intake-3d-${Date.now()}`,
            mode: "3d",
            label: att.filename || "3D concept",
            image_data_url: "",
            spec: cloneSpec(state.spec),
            ...(state.previewMeshes?.length
              ? {
                  preview_meshes: state.previewMeshes,
                  preview_metrics: state.previewMetrics || null,
                }
              : {}),
          };
          state.concepts.push(cadConcept);
          state.activeConceptId = cadConcept.id;
          state.viewMode = "3d";
          if (state.visualMode === "photoreal") state.visualMode = "grounded3d";
          if (state.previewMeshes?.length) {
            state.pendingThumbConceptId = cadConcept.id;
          }
        }

        const swatch = resolveFinishInfo(state.spec, state.finishes);
        state.messages.push({
          role: "assistant",
          text:
            res?.summary ||
            `Extracted ${DOMAIN_LABELS[res?.domain] || "design"} concept from ${att.filename}.`,
          swatch:
            (res?.domain || "wood") === "wood" ? swatch : null,
          warnings: Array.isArray(res?.warnings) ? res.warnings : [],
        });
      } catch (err) {
        if (!isAbortError(err)) {
          state.stagedAttachment = att;
          const composer = $("#zenChatInput", screen);
          if (ticket === getGeneration() && composer) composer.value = promptText;
          state.messages.push({
            role: "assistant",
            text: err.message || "Visual intake failed.",
          });
          toast(err.message || "Visual intake failed.");
        }
      } finally {
        state.busy = false;
        state.intakeBusy = false;
        state.liveStatus = "";
        state.liveStreamText = "";
        if (ticket === getGeneration()) {
          paintShell();
          $("#zenChatInput", screen)?.focus();
        }
      }
    };

    const runBuildFromPhotoreal = async (photoUrl) => {
      if (!photoUrl || state.busy) return;
      const beforeSnap = captureSnapshot(state);
      const { visionProvider, visionModel } = activeVisionConfig();
      state.busy = true;
      state.intakeBusy = true;
      state.liveStreamText = "";
      state.liveStatus = "Building grounded 3D CAD from photoreal render…";
      paintShell();

      try {
        const res = await postIntake(
          {
            op: "designer",
            action: "build_from_photoreal",
            image_data_url: photoUrl,
            ...(state.spec ? { spec: state.spec } : {}),
            ...(state.intakeMeta?.domain
              ? { domain_override: state.intakeMeta.domain }
              : {}),
            vision_provider: visionProvider,
            ...(visionModel ? { vision_model: visionModel } : {}),
            ...(state.intakeMeta?.calibration
              ? { calibration: state.intakeMeta.calibration }
              : {}),
          },
          { abortKey: "zen:build_from_photoreal" },
        );
        if (ticket !== getGeneration()) return;

        pushUndoSnapshot(state, beforeSnap);
        if (res?.spec) state.spec = res.spec;
        if (Array.isArray(res?.preview_meshes) && res.preview_meshes.length) {
          state.previewMeshes = res.preview_meshes;
        }
        if (res?.preview_metrics) state.previewMetrics = res.preview_metrics;
        state.intakeMeta = {
          ...(state.intakeMeta || {}),
          domain: res?.domain || state.spec?.domain || state.intakeMeta?.domain || "wood",
          source_kind: res?.source_kind || state.intakeMeta?.source_kind || "photoreal",
          summary: res?.summary || "",
          units: res?.units || units,
          dimensions: Array.isArray(res?.dimensions)
            ? res.dimensions
            : state.intakeMeta?.dimensions || [],
          missing_dimensions: Array.isArray(res?.missing_dimensions)
            ? res.missing_dimensions
            : [],
        };

        const cadConcept = {
          id: `photoreal-3d-${Date.now()}`,
          mode: "3d",
          label: "3D from Photoreal",
          image_data_url: "",
          spec: cloneSpec(state.spec),
          ...(state.previewMeshes?.length
            ? {
                preview_meshes: state.previewMeshes,
                preview_metrics: state.previewMetrics || null,
              }
            : {}),
        };
        state.concepts.push(cadConcept);
        state.activeConceptId = cadConcept.id;
        state.viewMode = "3d";
        if (state.visualMode === "photoreal") state.visualMode = "grounded3d";
        if (state.previewMeshes?.length) {
          state.pendingThumbConceptId = cadConcept.id;
        }

        state.messages.push({
          role: "assistant",
          text: res?.summary || "Built grounded 3D CAD geometry from photoreal render.",
          warnings: Array.isArray(res?.warnings) ? res.warnings : [],
        });
        toast("Built 3D CAD model from photoreal render.");
      } catch (err) {
        if (!isAbortError(err)) {
          state.messages.push({
            role: "assistant",
            text: err.message || "Could not build 3D model from photoreal view.",
          });
          toast(err.message || "Could not build 3D model from photoreal view.");
        }
      } finally {
        state.busy = false;
        state.intakeBusy = false;
        state.liveStatus = "";
        state.liveStreamText = "";
        if (ticket === getGeneration()) paintShell();
      }
    };

    const runApplyDimensions = async () => {
      if (state.busy || !state.spec) return;
      const overrides = {};
      for (const inp of all("#zenConfirmDims .zenDimInput[data-dim-key]", screen)) {
        const k = inp.dataset.dimKey;
        if (!k) continue;
        const mmVal = parseDimInputToMm(inp.value, units);
        if (mmVal === null) {
          toast(`Enter a positive number for ${k}.`);
          inp.focus();
          return;
        }
        overrides[k] = Number(mmVal.toFixed(3));
      }
      if (!Object.keys(overrides).length) return;

      const beforeSnap = captureSnapshot(state);
      state.busy = true;
      state.intakeBusy = true;
      state.liveStatus = "Applying confirmed dimensions…";
      paintShell();

      try {
        const res = await api(
          "designer",
          {
            action: "apply_dimensions",
            spec: state.spec,
            overrides,
            units,
          },
          null,
          { abortKey: "zen:apply_dims" },
        );
        if (ticket !== getGeneration()) return;

        pushUndoSnapshot(state, beforeSnap);
        if (res?.spec) state.spec = res.spec;
        if (Array.isArray(res?.preview_meshes) && res.preview_meshes.length) {
          state.previewMeshes = res.preview_meshes;
        }
        if (res?.preview_metrics) state.previewMetrics = res.preview_metrics;
        if (state.intakeMeta || Array.isArray(res?.dimensions)) {
          const nextDims = Array.isArray(res?.dimensions)
            ? res.dimensions
            : state.intakeMeta?.dimensions || [];
          const nextMissing = Array.isArray(res?.missing_dimensions)
            ? res.missing_dimensions
            : nextDims.filter((d) => d && d.provenance === "estimated");
          state.intakeMeta = {
            ...(state.intakeMeta || {}),
            dimensions: nextDims,
            missing_dimensions: nextMissing,
            summary: res?.summary || state.intakeMeta?.summary || "",
          };
        }
        if (state.previewMeshes?.length) {
          state.viewMode = "3d";
          if (state.visualMode === "photoreal") state.visualMode = "grounded3d";
        }
        state.messages.push({
          role: "assistant",
          text: res?.summary || "Updated dimensions and rebuilt 3D model.",
          warnings: Array.isArray(res?.warnings) ? res.warnings : [],
        });
        toast("Dimensions applied and 3D rebuilt.");
      } catch (err) {
        if (!isAbortError(err)) {
          toast(err.message || "Could not apply dimensions.");
        }
      } finally {
        state.busy = false;
        state.intakeBusy = false;
        state.liveStatus = "";
        if (ticket === getGeneration()) paintShell();
      }
    };

    wireDropZone($("#zenViewportWrap", screen));
    wireDropZone($("#zenChatForm", screen));

    const fileInputEl = $("#zenFileInput", screen);
    click("#zenAttachBtn", () => fileInputEl?.click(), screen);
    if (fileInputEl) {
      fileInputEl.onchange = () => {
        const picked = Array.from(fileInputEl.files || []);
        fileInputEl.value = "";
        stageFiles(picked);
      };
    }

    click("#zenIntakeClearBtn", () => {
      if (!state.busy) setViews([]);
    }, screen);
    all("[data-primary-view]", screen).forEach((btn) => {
      btn.onclick = () => {
        if (state.busy) return;
        const views = stagedViews();
        const [view] = views.splice(Number(btn.dataset.primaryView), 1);
        setViews([view, ...views]);
      };
    });
    all("[data-remove-view]", screen).forEach((btn) => {
      btn.onclick = () => {
        if (state.busy) return;
        const views = stagedViews();
        views.splice(Number(btn.dataset.removeView), 1);
        setViews(views);
      };
    });

    all("[data-intake-start]", screen).forEach((btnEl) => {
      btnEl.onclick = () => {
        if (state.busy || !state.stagedAttachment) return;
        const modeVal = btnEl.dataset.intakeStart === "photoreal" ? "photoreal" : "3d";
        state.stagedAttachment.startMode = modeVal;
        state.stagedAttachment.startModeCustomized = true;
        paintShell();
      };
    });

    const processingEl = $("#zenVisionChoice", screen);
    if (processingEl) processingEl.onchange = () => {
      if (!att || state.busy) return;
      att.localOnly = processingEl.value === "local";
      if (att.localOnly) {
        att.startMode = "3d";
        att.startModeCustomized = true;
      }
      paintShell();
    };
    const domainSelEl = $("#zenIntakeDomain", screen);
    if (domainSelEl) {
      domainSelEl.onchange = () => {
        if (state.stagedAttachment) {
          state.stagedAttachment.domainOverride = domainSelEl.value || "auto";
        }
      };
    }

    click(
      "#zenCalibrateBtn",
      () => {
        if (!state.busy && state.stagedAttachment) {
          openCalibrationDialog(state.stagedAttachment);
        }
      },
      screen,
    );

    click(
      "#zenToggleRefBtn",
      () => {
        state.showReferenceCard = !state.showReferenceCard;
        paintShell();
      },
      screen,
    );

    click("#zenExpandViews", () => {
      const choices = [{ name: "Overview", url: safeRefUrl },
        ...(state.referenceViews?.length > 1 ? state.referenceViews.filter((item) => item.url) : [])];
      const dialog = openDialog(`
        <div class="row"><h1 class="dialogTitle" id="zenReviewViews">Reference images</h1>
          <span class="grow"></span><button type="button" id="zenCloseViews">Close</button></div>
        <div class="zenViewChoices">${choices.map((item,i) =>
          `<button type="button" data-ref-view="${i}">${esc(item.name)}</button>`).join("")}</div>
        <img id="zenLargeView" alt="Reference overview">`,
        {closedBy:"any", labelledBy:"zenReviewViews", className:"zenImageReview", focusSelector:"#zenCloseViews"});
      if (!dialog) return;
      const choose = (index) => {
        const image = $("#zenLargeView", dialog);
        image.src = choices[index].url;
        image.alt = choices[index].name;
        all("[data-ref-view]", dialog).forEach((button,i) => {
          button.setAttribute("aria-pressed", i === index);
          button.onclick = () => choose(i);
        });
      };
      choose(0);
      $("#zenCloseViews",dialog).onclick = () => dialog.close();
    }, screen);

    click("#zenApplyDimsBtn", runApplyDimensions, screen);

    click(
      "#zenBuild3dBtn",
      () => {
        const activePhoto =
          state.concepts.find((c) => c.id === state.activeConceptId && isPhotorealConcept(c)) ||
          [...state.concepts].reverse().find(isPhotorealConcept) ||
          null;
        const imgUrl = activePhoto ? safeImageUrl(activePhoto.image_data_url) : "";
        if (imgUrl) runBuildFromPhotoreal(imgUrl);
      },
      screen,
    );

    const formEl = $("#zenChatForm", screen);
    const inputEl = $("#zenChatInput", screen);
    if (inputEl && formEl) {
      inputEl.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey) {
          event.preventDefault();
          if (event.isComposing || event.keyCode === 229) return;
          formEl.requestSubmit();
        }
      });
      formEl.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (pendingReads) {
          const accepted = await readQueue;
          if (accepted && ticket === getGeneration() && !state.busy) $("#zenChatForm", screen)?.requestSubmit();
          return;
        }
        const text = inputEl.value;
        if (state.stagedAttachment) {
          const att = state.stagedAttachment;
          inputEl.value = "";
          await runIntake(att, text);
          return;
        }
        if (!text.trim()) return;
        inputEl.value = "";
        await runPrompt(text);
      });
    }

    all("[data-zen-chip]", screen).forEach((chipBtn) => {
      chipBtn.onclick = () => runPrompt(chipBtn.dataset.zenChip);
    });

    click(
      "#zenRenderRealisticBtn",
      () =>
        runPrompt("Render a photorealistic studio view of this design", "photoreal", {
          engineOverride: "offline",
          freshFrom3d: true,
        }),
      screen,
    );

    all("[data-concept-id]", screen).forEach((cardBtn) => {
      cardBtn.onclick = () => {
        if (state.busy) return;
        const concept = state.concepts.find((c) => c.id === cardBtn.dataset.conceptId);
        if (!concept) return;
        const targetViewMode = isPhotorealConcept(concept) ? "photoreal" : "3d";
        if (
          concept.id === state.activeConceptId &&
          state.viewMode === targetViewMode
        ) {
          return;
        }
        pushUndoSnapshot(state, captureSnapshot(state));
        state.activeConceptId = concept.id;
        if (concept.spec) state.spec = cloneSpec(concept.spec);
        if (Array.isArray(concept.preview_meshes) && concept.preview_meshes.length) {
          state.previewMeshes = concept.preview_meshes;
        }
        if (concept.preview_metrics) {
          state.previewMetrics = concept.preview_metrics;
        }
        state.viewMode = targetViewMode;
        if (targetViewMode === "photoreal") {
          state.visualMode = "photoreal";
        } else if (state.visualMode === "photoreal") {
          state.visualMode = "grounded3d";
        }
        paintShell();
      };
    });

    click(
      "#zenPromoteBtn",
      async () => {
        if (!state.spec && p?.digest) {
          setZenStage("fff");
          return;
        }
        if (!state.spec) {
          toast("Describe a design first before validating Form · Fit · Function.");
          return;
        }
        const statusEl = $("#zenComposerStatus", screen);
        if (statusEl) statusEl.textContent = "Building verified CAD model…";
        state.busy = true;
        const conceptsForPromote = state.concepts.map((item) => {
          const { preview_meshes: _pm, preview_metrics: _pk, ...cleanItem } = item || {};
          return cleanItem;
        });
        try {
          const res = await api(
            "designer",
            {
              action: "promote",
              spec: state.spec,
              ...(state.intakeMeta?.intake_id
                ? { intake_id: state.intakeMeta.intake_id,
                    ...(state.intakeMeta.intake_ids?.length ? {intake_ids: state.intakeMeta.intake_ids} : {}) }
                : {}),
              ...(p?.name ? { name: p.name } : {}),
              ...(conceptsForPromote.length ? { concepts: conceptsForPromote } : {}),
            },
            null,
            { abortKey: "zen:promote" },
          );
          if (ticket !== getGeneration()) return;
          if (res?.project) {
            const nextKey = sessionKeyFor(res.project);
            if (nextKey !== key) {
              const targetState = getSessionState(nextKey, Boolean(state.demo));
              copyStateForPromotedProject(state, targetState);
              if (key === "__new__") {
                sessionCache.delete("__new__");
              }
            }
            promotedHandOff = {
              name: res.project.name,
              mesh: res.mesh || null,
              fff: res.fff || null,
            };
            resetBusyFlags(state);
            setCurrentProject(res.project, { refreshNav: false });
            await setZenStage("fff");
          }
        } catch (err) {
          if (!isAbortError(err) && ticket === getGeneration()) {
            toast(err.message || "Could not verify design.");
          }
        } finally {
          resetBusyFlags(state);
          if (ticket === getGeneration()) {
            if (statusEl && statusEl.isConnected) statusEl.textContent = "";
            paintShell();
          }
        }
      },
      screen,
    );
  };

  paintShell();

  const onUnitsChange = (e) => {
    const prevUnits = units;
    const next = e?.detail?.units === "in" ? "in" : "mm";
    units = next;
    viewer?.act?.("units", units);
    const dimsEl = $("#zenPillDims", screen);
    if (dimsEl) {
      const dimsText = formatSummaryDims(state.spec, state.previewMetrics, p, units);
      if (dimsText) dimsEl.textContent = dimsText;
    }
    if (prevUnits !== units) {
      for (const inp of all("#zenConfirmDims .zenDimInput[data-dim-key]", screen)) {
        const mmVal = parseDimInputToMm(inp.value, prevUnits);
        if (mmVal !== null) {
          inp.value = formatDimInputVal(mmVal, units);
        }
        const unitSpan = inp.parentElement?.querySelector(".zenDimUnit");
        if (unitSpan) unitSpan.textContent = units;
      }
      if (state.stagedAttachment?.calibration?.span_mm) {
        const metaEl = $("#zenIntakeBar .zenIntakeFileMeta small", screen);
        if (metaEl) {
          metaEl.textContent = `${formatFileSize(state.stagedAttachment.sizeBytes)} · Calibrated ${fmtLen(state.stagedAttachment.calibration.span_mm, units)}`;
        }
      }
    }
  };
  const unsubSettings = onSettingsChange(({ changedKeys }) => {
    if (ticket !== getGeneration()) return;
    if (
      changedKeys.includes("ai_roles.design_chat") ||
      changedKeys.includes("ai_roles.design_image") ||
      (state.stagedAttachment && changedKeys.includes("ai_roles.design_vision"))
    ) {
      syncZenRolesFromPrefs(state);
      if (!state.busy) paintShell();
    }
    if (changedKeys.includes("designer.default_start_mode") && !state.busy) {
      const startMode = getSetting("designer.default_start_mode", "3d");
      let needsRepaint = false;
      if (
        state.stagedAttachment &&
        !state.stagedAttachment.startModeCustomized
      ) {
        state.stagedAttachment.startMode =
          startMode === "photoreal" ? "photoreal" : "3d";
        needsRepaint = true;
      }
      if (!state.messages.length && !state.concepts.length) {
        state.visualMode = startMode === "photoreal" ? "photoreal" : "auto";
        if (startMode !== "photoreal") state.viewMode = "3d";
        needsRepaint = true;
      }
      if (needsRepaint) paintShell();
    }
    if (
      changedKeys.includes("designer.default_finish") &&
      !state.busy &&
      !state.spec
    ) {
      paintShell();
    }
    if (viewer && changedKeys.some((k) => k.startsWith("viewer."))) {
      if (changedKeys.includes("viewer.show_edges")) {
        viewer.act?.("edges", Boolean(getSetting("viewer.show_edges", true)));
      }
      if (changedKeys.includes("viewer.show_keepouts")) {
        viewer.act?.("keepouts", Boolean(getSetting("viewer.show_keepouts", true)));
      }
      if (changedKeys.includes("viewer.show_hardware")) {
        viewer.act?.("hardware", Boolean(getSetting("viewer.show_hardware", true)));
      }
      if (changedKeys.includes("viewer.default_camera")) {
        viewer.act?.(getSetting("viewer.default_camera", "iso"));
      }
    }
  });
  const onUndoKeyDown = (e) => {
    if (ticket !== getGeneration() || state.busy) return;
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const active = document.activeElement;
    if (
      active &&
      (active.isContentEditable ||
        ((active.tagName === "INPUT" || active.tagName === "TEXTAREA") &&
          String(active.value || "").length > 0))
    ) {
      return;
    }
    const k = String(e.key || "").toLowerCase();
    if (k === "z" && !e.shiftKey && state.undoStack.length) {
      e.preventDefault();
      const snap = state.undoStack.pop();
      const redoSnap = captureSnapshot(state);
      const curConcept =
        state.concepts.find((c) => c.id === state.activeConceptId) ||
        state.concepts[state.concepts.length - 1] ||
        null;
      if (isPhotorealConcept(curConcept) && redoSnap.viewMode === "3d") {
        redoSnap.viewMode = "photoreal";
        redoSnap.visualMode = "photoreal";
      }
      state.redoStack.push(redoSnap);
      restoreSnapshot(state, snap);
      paintShell();
    } else if (((k === "z" && e.shiftKey) || k === "y") && state.redoStack.length) {
      e.preventDefault();
      const snap = state.redoStack.pop();
      state.undoStack.push(captureSnapshot(state));
      if (state.undoStack.length > 30) state.undoStack.shift();
      restoreSnapshot(state, snap);
      paintShell();
    }
  };
  window.addEventListener("cad-units-change", onUnitsChange);
  window.addEventListener("keydown", onUndoKeyDown);
  window.addEventListener("paste", pasteReferences);
  views.push({
    dispose() {
      unsubSettings();
      window.removeEventListener("cad-units-change", onUnitsChange);
      window.removeEventListener("keydown", onUndoKeyDown);
      window.removeEventListener("paste", pasteReferences);
      if (state.activeTurnId) {
        api(
          "designer",
          { action: "interrupt", turn_id: state.activeTurnId },
          null,
          { global: true },
        ).catch(() => {});
      }
      resetBusyFlags(state);
    },
  });

  try {
    const firstLoad = !state.loaded;
    const [statusRes, meshRes] = await Promise.all([
      api(
        "designer",
        { action: "status", ...(p?.name ? { name: p.name } : {}) },
        null,
        { abortKey: "zen:status" },
      ).catch(() => null),
      firstLoad && p?.digest && !state.previewMeshes?.length
        ? geo(p, false, { abortKey: "zen:mesh" }).catch(() => null)
        : Promise.resolve(null),
    ]);
    if (ticket !== getGeneration()) return;
    state.loaded = true;
    if (statusRes) {
      const sameProject =
        !p?.name ||
        !statusRes.project?.name ||
        statusRes.project.name === p.name;
      state.providers = Array.isArray(statusRes.providers) ? statusRes.providers : [];
      state.engines = Array.isArray(statusRes.engines) ? statusRes.engines : [];
      if (!statusRes.demo) {
        if (state.providers.length) cachedProviders = [...state.providers];
        if (state.engines.length) cachedEngines = [...state.engines];
      }
      state.defaultMode = statusRes.default_mode || "auto";
      state.demo = Boolean(statusRes.demo);
      state.finishes = normalizeFinishes(statusRes.finishes);
      state.props = Array.isArray(statusRes.props) ? statusRes.props : [];
      syncZenRolesFromPrefs(state);
      if (firstLoad && sameProject) {
        if (statusRes.spec && !state.spec) state.spec = statusRes.spec;
        if (
          p?.name &&
          Array.isArray(statusRes.concepts) &&
          statusRes.concepts.length &&
          !state.concepts.length
        ) {
          state.concepts = cloneConceptList(statusRes.concepts);
          state.activeConceptId =
            state.concepts[state.concepts.length - 1]?.id || null;
        }
        if (Array.isArray(statusRes.preview_meshes) && statusRes.preview_meshes.length) {
          state.previewMeshes = statusRes.preview_meshes;
        }
        if (
          getSetting("designer.default_start_mode", "3d") === "photoreal" &&
          !state.messages.length &&
          state.concepts.some(isPhotorealConcept)
        ) {
          state.viewMode = "photoreal";
          state.visualMode = "photoreal";
        }
      }
    } else {
      syncZenRolesFromPrefs(state);
    }
    if (Array.isArray(meshRes) && meshRes.length) {
      if (!state.originalProjectMeshes) {
        state.originalProjectMeshes = meshRes;
        state.originalProjectSpec = cloneSpec(state.spec);
      }
      if (!state.previewMeshes?.length) {
        state.previewMeshes = meshRes;
      }
    }
    paintShell();
  } catch (err) {
    if (!isAbortError(err) && ticket === getGeneration()) toast(err.message);
  }
}

// ---------- Stage 2: Form · Fit · Function ----------

function formatFffValue(item, units) {
  if (typeof item === "string") return { text: item, ok: null };
  if (!item || typeof item !== "object") return { text: String(item ?? ""), ok: null };
  const labelText = item.label || item.name || item.title || "";
  let valueText = "";
  if (Number.isFinite(item.value_mm)) {
    valueText = fmtLen(item.value_mm, units);
  } else if (Array.isArray(item.dims_mm)) {
    valueText = fmtDims(item.dims_mm, units);
  } else if (item.value !== undefined && item.value !== null) {
    valueText = String(item.value);
  } else if (item.detail) {
    valueText = String(item.detail);
  }
  const ok =
    typeof item.ok === "boolean"
      ? item.ok
      : typeof item.passed === "boolean"
        ? item.passed
        : item.status
          ? /^(pass|ok|good|ready)$/i.test(String(item.status))
          : null;
  return {
    label: labelText,
    value: valueText,
    detail: item.value !== undefined && item.detail ? String(item.detail) : "",
    ok,
  };
}

function fffBadgeInfo(status, overallOk) {
  const raw = String(status || (overallOk === false ? "check" : "pass")).toLowerCase();
  if (/(fail|error|block|miss)/.test(raw)) return { cls: "isFail", text: label(raw) };
  if (/(warn|check|review|caution)/.test(raw)) return { cls: "isWarn", text: label(raw) };
  return { cls: "isPass", text: raw === "ok" ? "Pass" : label(raw || "Pass") };
}

function formatFffMeasurement(m, units) {
  if (!m) return "";
  const parts = [];
  if (Number.isFinite(m.gap)) parts.push(`Gap ${fmtLen(m.gap, units)}`);
  if (Number.isFinite(m.c2c)) parts.push(`Center-to-center ${fmtLen(m.c2c, units)}`);
  if (Number.isFinite(m.dzTop)) parts.push(`Top ΔZ ${fmtLen(m.dzTop, units)}`);
  return parts.join(" · ") || "Measured";
}

async function renderFffStage(p, ticket, ctx) {
  const { screen, views, getGeneration, removeView, setCurrentProject, setZenStage, refresh } = ctx;

  if (!p?.name) {
    screen.innerHTML = renderMissingProjectCard(
      "fff",
      "Form · Fit · Function",
      "Start by describing your design in Stage 1, then click Form · Fit · Function to build and verify it.",
      btn("zenBackToDesign", "Back to Design", "zen", "primary"),
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  if (!p.digest) {
    screen.innerHTML = renderMissingProjectCard(
      "fff",
      label(p.name),
      "Build this project first to verify Form, Fit, and Function.",
      btn("zenBuildProject", "Build & verify", "check", "primary") +
        btn("zenBackToDesign", "Back to Design", "zen"),
    );
    click(
      "#zenBuildProject",
      async () => {
        await api("build", {}, p);
        await refresh(p.name, "zen", true);
      },
      screen,
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-fff">
    <div class="zenLoadingPanel"><p role="status">Checking Form, Fit, and Function…</p></div>
  </div>`;

  const state = getSessionState(sessionKeyFor(p));
  let handOff = promotedHandOff?.name === p.name ? promotedHandOff : null;
  if (handOff) promotedHandOff = null;

  let fffData = handOff?.fff || null;
  let baseMeshes = handOff?.mesh || null;

  try {
    const [fffRes, meshRes] = await Promise.all([
      fffData
        ? Promise.resolve(fffData)
        : api("designer", { action: "fff", name: p.name }, null, { abortKey: "zen:fff" }),
      baseMeshes
        ? Promise.resolve(baseMeshes)
        : geo(p, false, { abortKey: "zen:mesh" }),
    ]);
    if (ticket !== getGeneration()) return;
    fffData = fffRes;
    baseMeshes = meshRes;
  } catch (err) {
    if (isAbortError(err) || ticket !== getGeneration()) return;
    screen.innerHTML = renderMissingProjectCard(
      "fff",
      "Verification unavailable",
      err.message || "Could not load Form · Fit · Function report.",
      btn("zenRetryFff", "Retry", "refresh", "primary") +
        btn("zenBackToDesign", "Back to Design", "zen"),
    );
    click("#zenRetryFff", () => renderFffStage(p, ticket, ctx), screen);
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  let units = getUnits(p.units || ctx.db?.units);
  let viewer = null;
  let showProps = Boolean(getSetting("designer.show_props", true));
  let showHardware = Boolean(getSetting("viewer.show_hardware", true));
  let measureActive = false;
  let lastMeasurement = null;
  let cutAxis = -1;
  let cutPercent = 50;
  let explodePercent = 0;
  let activeCam = getSetting("viewer.default_camera", "iso");
  let swatchBusy = false;

  const finishes = state.finishes || DEFAULT_FINISHES;

  const activeFinish = () =>
    resolveFinishInfo(state.spec, finishes, fffData?.appearance);

  const visibleMeshes = () => {
    const list = Array.isArray(baseMeshes) ? baseMeshes : [];
    if (showProps || list[0]?.cartLayouts) return list;
    return list.filter((b) => {
      const role = String(b?.role || "").toLowerCase();
      return role !== "keepout" && role !== "prop" && role !== "tote" && role !== "props";
    });
  };

  const renderCardsHtml = () => {
    const sections = [
      ["Form", fffData?.form],
      ["Fit", fffData?.fit],
      ["Function", fffData?.function],
    ];
    return sections
      .map(([heading, sec]) => {
        const badge = fffBadgeInfo(sec?.status, fffData?.overall_ok);
        const items = Array.isArray(sec?.items) ? sec.items : [];
        return `<article class="zenVerifyCard">
          <div class="zenVerifyHead">
            <h2>${esc(heading)}</h2>
            <span class="zenVerifyBadge ${badge.cls}">${esc(badge.text)}</span>
          </div>
          ${sec?.summary ? `<p class="zenVerifySummary">${esc(sec.summary)}</p>` : ""}
          ${
            items.length
              ? `<ul class="zenVerifyList">${items
                  .map((it) => {
                    const row = formatFffValue(it, units);
                    if (row.text) {
                      return `<li${row.ok === false ? ' class="isItemWarn"' : ""}><span>${esc(row.text)}</span></li>`;
                    }
                    return `<li${row.ok === false ? ' class="isItemWarn"' : ""}>
                      <span class="zenVerifyItemLabel">${esc(row.label)}</span>
                      <span class="zenVerifyItemVal">${esc(row.value)}${row.detail ? ` <small>${esc(row.detail)}</small>` : ""}</span>
                    </li>`;
                  })
                  .join("")}</ul>`
              : ""
          }
        </article>`;
      })
      .join("");
  };

  const mountViewer = () => {
    viewer?.dispose?.();
    if (viewer) removeView(viewer);
    viewer = null;
    const host = $("#zenFffViewport", screen);
    if (!host) return;
    host.innerHTML = '<canvas id="zenFffCanvas" aria-label="Verified 3D project model"></canvas>';
    viewer = showMesh($("#zenFffCanvas", host), visibleMeshes(), p.kind || "wood", true, views, {
      motionHost: $("#zenFffMotion", screen),
      units,
      zen: true,
      preserveDrawingBuffer: true,
      onMeasure: (m) => {
        lastMeasurement = m || null;
        renderMeasureBanner();
      },
    });
    if (viewer) {
      viewer.act("edges", Boolean(getSetting("viewer.show_edges", true)));
      viewer.act(
        "keepouts",
        showProps && Boolean(getSetting("viewer.show_keepouts", true)),
      );
      viewer.act("hardware", showHardware);
      viewer.act("measure", measureActive);
      if (cutAxis >= 0) viewer.act("cut", { axis: cutAxis, percent: cutPercent });
      if (explodePercent > 0) viewer.act("explode", explodePercent);
      if (activeCam && activeCam !== "iso") viewer.act(activeCam);
    }
  };

  const renderMeasureBanner = () => {
    const bar = $("#zenFffMeasureBar", screen);
    const txt = $("#zenFffMeasureText", screen);
    if (!bar || !txt) return;
    if (lastMeasurement) {
      txt.textContent = formatFffMeasurement(lastMeasurement, units);
      bar.hidden = false;
    } else if (measureActive) {
      txt.textContent = "Measure mode: click two parts in the 3D view to check spacing.";
      bar.hidden = false;
    } else {
      bar.hidden = true;
      txt.textContent = "";
    }
  };

  const paintFff = () => {
    const domainKind = p.kind || state.spec?.domain || "wood";
    const isWood = domainKind === "wood";
    const hasCarts = Boolean(baseMeshes?.[0]?.cartLayouts);
    const hasPropMeshes = (Array.isArray(baseMeshes) ? baseMeshes : []).some((b) => {
      const role = String(b?.role || "").toLowerCase();
      return role === "keepout" || role === "prop" || role === "tote" || role === "props";
    });
    const curFinish = activeFinish();
    const overallBadge = fffBadgeInfo(
      fffData?.overall_ok === false ? "check" : "pass",
      fffData?.overall_ok,
    );

    screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-fff">
      <div class="zenFffGrid">
        <section class="zenFffViewerCol">
          <div class="zenStageCard">
            <div class="zenFffToolbar" role="toolbar" aria-label="3D inspection controls">
              <div class="zenToolGroup" role="group" aria-label="Camera views">
                ${["Iso", "Top", "Front", "Right"]
                  .map(
                    (cam) =>
                      `<button type="button" data-fff-cam="${cam.toLowerCase()}" aria-pressed="${activeCam === cam.toLowerCase()}">${cam}</button>`,
                  )
                  .join("")}
              </div>
              <div class="zenToolGroup" role="group" aria-label="Inspection tools">
                ${
                  (isWood && !hasCarts) || hasPropMeshes
                    ? `<button type="button" id="zenFffPropsBtn" aria-pressed="${showProps}">Props</button>`
                    : ""
                }
                ${hasCarts && baseMeshes.some((m) => m.role === "hardware")
                  ? `<button type="button" id="zenFffHardwareBtn" aria-pressed="${showHardware}">Hardware</button>`
                  : ""}
                <button type="button" id="zenFffMeasureBtn" aria-pressed="${measureActive}">${icon("ruler")}<span>Measure</span></button>
              </div>
            </div>

            <div class="zenFffCanvasWrap">
              <div class="zenFffViewport" id="zenFffViewport"></div>
              <div class="zenMeasureOverlay" id="zenFffMeasureBar" hidden>
                <span id="zenFffMeasureText"></span>
                <button type="button" id="zenFffClearMeasure" class="zenMiniClear">Clear</button>
              </div>
            </div>

            <div class="cartHost" id="zenFffMotion"></div>
            <div class="zenAdjustStrip">
              <div class="zenAdjustItem">
                <label for="zenCutAxis">${icon("cut")}<span>Cutaway</span></label>
                <select id="zenCutAxis" aria-label="Cutaway axis">
                  <option value="-1" ${cutAxis === -1 ? "selected" : ""}>Off</option>
                  <option value="0" ${cutAxis === 0 ? "selected" : ""}>X</option>
                  <option value="1" ${cutAxis === 1 ? "selected" : ""}>Y</option>
                  <option value="2" ${cutAxis === 2 ? "selected" : ""}>Z</option>
                </select>
                <input id="zenCutPercent" type="range" min="0" max="100" value="${cutPercent}" aria-label="Cutaway position" ${cutAxis < 0 ? "disabled" : ""}>
                <span id="zenCutReadout" class="zenReadout">${cutAxis < 0 ? "Off" : `${["X", "Y", "Z"][cutAxis]} ${cutPercent}%`}</span>
              </div>
              <div class="zenAdjustItem">
                <label for="zenExplodePercent">${icon("explode")}<span>Explode</span></label>
                <input id="zenExplodePercent" type="range" min="0" max="100" value="${explodePercent}" aria-label="Explode spread">
                <span id="zenExplodeReadout" class="zenReadout">${explodePercent}%</span>
              </div>
            </div>

            ${
              isWood
                ? `<div class="zenSwatchStrip" aria-label="Finish and paint options">
                    <span class="zenSwatchHeading">${hasCarts ? "Preview finish" : "Finish"}</span>
                    <div class="zenSwatchList">
                      ${hasCarts ? '<button type="button" class="zenSwatchBtn" data-finish-id="saved" aria-pressed="true">Saved finish</button>' : ""}
                      ${finishes
                        .map((fin) => {
                          const selected =
                            !hasCarts && curFinish &&
                            (curFinish.id === fin.id ||
                              curFinish.label.toLowerCase() === fin.label.toLowerCase());
                          return `<button type="button" class="zenSwatchBtn" data-finish-id="${esc(fin.id)}" data-finish-label="${esc(fin.label)}" aria-pressed="${Boolean(selected)}" ${swatchBusy ? "disabled" : ""}>
                            <span class="zenSwatchDot" data-swatch-hex="${esc(fin.hex)}"></span>
                            <span>${esc(fin.label)}</span>
                          </button>`;
                        })
                        .join("")}
                    </div>
                  </div>`
                : ""
            }
          </div>
        </section>

        <section class="zenFffCardsCol">
          <header class="zenFffHeader">
            <div>
              <div class="zenFffTitleRow">
                <h1>${esc(p.title || label(p.name))}</h1>
                ${!isWood ? `<span class="zenDomainTag">${esc(DOMAIN_LABELS[domainKind] || label(domainKind))}</span>` : ""}
              </div>
              <p>Rev ${esc((fffData?.revision || p.revision || "").slice(0, hasCarts ? undefined : 8))} · ${hasCarts ? "Checks cover the saved position only. Hardware is illustrative." : "Grounded CAD check"}${fffData?.summary ? ` · ${esc(fffData.summary)}` : ""}</p>
            </div>
            <span class="zenVerifyBadge ${overallBadge.cls}">${fffData?.overall_ok === false ? "Review notes" : hasCarts ? "Saved pose" : "Verified"}</span>
          </header>

          <div class="zenVerifyStack" id="zenVerifyStack">
            ${renderCardsHtml()}
          </div>

          <div class="zenStageFooter">
            <button type="button" id="zenBackDesignBtn" class="zenSecondaryBtn">← Back to Design</button>
            <button type="button" id="zenToInstructionsBtn" class="zenPrimaryCta">Continue to Instructions →</button>
          </div>
        </section>
      </div>
    </div>`;

    applySwatchColors(screen);
    mountViewer();
    renderMeasureBanner();

    all("[data-fff-cam]", screen).forEach((b) => {
      b.onclick = () => {
        activeCam = b.dataset.fffCam;
        all("[data-fff-cam]", screen).forEach((x) =>
          x.setAttribute("aria-pressed", String(x === b)),
        );
        viewer?.act?.(activeCam);
      };
    });

    click("#zenFffPropsBtn", () => setProps(!showProps), screen);
    click("#zenFffHardwareBtn", () => setHardware(!showHardware), screen);

    click(
      "#zenFffMeasureBtn",
      () => {
        measureActive = !measureActive;
        $("#zenFffMeasureBtn", screen)?.setAttribute("aria-pressed", String(measureActive));
        if (!measureActive) {
          lastMeasurement = null;
          viewer?.act?.("measure-clear");
        }
        viewer?.act?.("measure", measureActive);
        renderMeasureBanner();
      },
      screen,
    );

    click(
      "#zenFffClearMeasure",
      () => {
        lastMeasurement = null;
        measureActive = false;
        $("#zenFffMeasureBtn", screen)?.setAttribute("aria-pressed", "false");
        viewer?.act?.("measure-clear");
        viewer?.act?.("measure", false);
        renderMeasureBanner();
      },
      screen,
    );

    const cutAxisEl = $("#zenCutAxis", screen);
    const cutPctEl = $("#zenCutPercent", screen);
    const cutReadoutEl = $("#zenCutReadout", screen);
    const applyCut = () => {
      cutAxis = Number(cutAxisEl?.value ?? -1);
      cutPercent = Number(cutPctEl?.value ?? 50);
      if (cutPctEl) cutPctEl.disabled = cutAxis < 0;
      if (cutReadoutEl) {
        cutReadoutEl.textContent =
          cutAxis < 0 ? "Off" : `${["X", "Y", "Z"][cutAxis] || ""} ${cutPercent}%`;
      }
      viewer?.act?.("cut", { axis: cutAxis, percent: cutPercent });
    };
    if (cutAxisEl) cutAxisEl.onchange = applyCut;
    if (cutPctEl) cutPctEl.oninput = applyCut;

    const explodeEl = $("#zenExplodePercent", screen);
    const explodeReadoutEl = $("#zenExplodeReadout", screen);
    if (explodeEl) {
      explodeEl.oninput = () => {
        explodePercent = Number(explodeEl.value);
        if (explodeReadoutEl) explodeReadoutEl.textContent = `${explodePercent}%`;
        viewer?.act?.("explode", explodePercent);
      };
    }

    all("[data-finish-id]", screen).forEach((swBtn) => {
      swBtn.onclick = async () => {
        if (swatchBusy) return;
        // A stock-by-stock cart design cannot round-trip through the concept compiler.
        if (baseMeshes?.[0]?.cartLayouts) {
          const finish = finishes.find((f) => f.id === swBtn.dataset.finishId);
          viewer?.previewFinish(finish?.hex);
          all("[data-finish-id]", screen).forEach((b) =>
            b.setAttribute("aria-pressed", String(b === swBtn)),
          );
          return;
        }
        const finishLabel = swBtn.dataset.finishLabel || swBtn.dataset.finishId;
        swatchBusy = true;
        all("[data-finish-id]", screen).forEach((x) => (x.disabled = true));
        try {
          const promptRes = await api(
            "designer",
            {
              action: "prompt",
              message: `Paint it ${finishLabel}`,
              name: p.name,
              ...(state.spec ? { spec: state.spec } : {}),
              mode: "grounded3d",
            },
            null,
            { abortKey: "zen:prompt" },
          );
          if (ticket !== getGeneration()) return;
          if (promptRes?.spec) state.spec = promptRes.spec;
          const promoted = await api(
            "designer",
            {
              action: "promote",
              spec: promptRes?.spec || state.spec || { finish: finishLabel },
              name: p.name,
              ...(state.concepts.length ? { concepts: state.concepts } : {}),
            },
            null,
            { abortKey: "zen:promote" },
          );
          if (ticket !== getGeneration()) return;
          if (promoted?.project) {
            p = promoted.project;
            setCurrentProject(promoted.project, { refreshNav: false });
          }
          if (promoted?.mesh) baseMeshes = promoted.mesh;
          if (promoted?.fff) fffData = promoted.fff;
          toast(`Finish updated to ${finishLabel}.`);
        } catch (err) {
          if (!isAbortError(err)) toast(err.message);
        } finally {
          swatchBusy = false;
          if (ticket === getGeneration()) paintFff();
        }
      };
    });

    click("#zenBackDesignBtn", () => setZenStage("design"), screen);
    click("#zenToInstructionsBtn", () => setZenStage("instructions"), screen);
  };

  paintFff();

  const onUnitsChange = (e) => {
    const next = e?.detail?.units === "in" ? "in" : "mm";
    units = next;
    viewer?.act?.("units", units);
    const stack = $("#zenVerifyStack", screen);
    if (stack) stack.innerHTML = renderCardsHtml();
    renderMeasureBanner();
  };
  function setProps(visible) {
    showProps = visible;
    $("#zenFffPropsBtn", screen)?.setAttribute("aria-pressed", String(showProps));
    if (baseMeshes?.[0]?.cartLayouts) {
      viewer?.act("keepouts", showProps && Boolean(getSetting("viewer.show_keepouts", true)));
    } else mountViewer();
  }
  function setHardware(visible) {
    showHardware = visible;
    $("#zenFffHardwareBtn", screen)?.setAttribute("aria-pressed", String(showHardware));
    viewer?.act("hardware", showHardware);
  }
  const unsubFffSettings = onSettingsChange(({ changedKeys }) => {
    if (ticket !== getGeneration()) return;
    if (changedKeys.includes("designer.show_props")) {
      setProps(Boolean(getSetting("designer.show_props", true)));
    }
    if (viewer && changedKeys.some((k) => k.startsWith("viewer."))) {
      if (changedKeys.includes("viewer.show_edges")) {
        viewer.act("edges", Boolean(getSetting("viewer.show_edges", true)));
      }
      if (changedKeys.includes("viewer.show_keepouts")) {
        viewer.act(
          "keepouts",
          showProps && Boolean(getSetting("viewer.show_keepouts", true)),
        );
      }
      if (changedKeys.includes("viewer.show_hardware")) {
        setHardware(Boolean(getSetting("viewer.show_hardware", true)));
      }
      if (changedKeys.includes("viewer.default_camera")) {
        activeCam = getSetting("viewer.default_camera", "iso");
        all("[data-fff-cam]", screen).forEach((x) =>
          x.setAttribute("aria-pressed", String(x.dataset.fffCam === activeCam)),
        );
        viewer.act(activeCam);
      }
    }
  });
  window.addEventListener("cad-units-change", onUnitsChange);
  views.push({
    dispose() {
      unsubFffSettings();
      window.removeEventListener("cad-units-change", onUnitsChange);
    },
  });
}

// ---------- Stage 3: Instructions ----------

function formatPrepList(items) {
  if (!items || (Array.isArray(items) && !items.length)) {
    return `<p class="zenPrepEmpty">None required</p>`;
  }
  const list = Array.isArray(items) ? items : [items];
  return `<ul>${list
    .map((item) => {
      if (typeof item === "string") return `<li>${esc(item)}</li>`;
      if (item && typeof item === "object") {
        const name = item.label || item.name || item.title || item.item || "";
        const qty = item.qty ?? item.quantity ?? "";
        const detail = item.detail || item.size || item.notes || "";
        const head = [qty ? `${qty} ×` : "", name].filter(Boolean).join(" ");
        return `<li><strong>${esc(head || detail)}</strong>${head && detail ? `<small>${esc(detail)}</small>` : ""}</li>`;
      }
      return `<li>${esc(String(item))}</li>`;
    })
    .join("")}</ul>`;
}

async function renderInstructionsStage(p, ticket, ctx) {
  const { screen, getGeneration, setZenStage, refresh } = ctx;

  if (!p?.name) {
    screen.innerHTML = renderMissingProjectCard(
      "instructions",
      "Instructions",
      "Create and verify a design first to generate step-by-step workshop instructions.",
      btn("zenBackToDesign", "Back to Design", "zen", "primary"),
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  if (!p.digest) {
    screen.innerHTML = renderMissingProjectCard(
      "instructions",
      label(p.name),
      "Build this project first to generate its assembly manual.",
      btn("zenBuildProject", "Build & verify", "check", "primary") +
        btn("zenBackToDesign", "Back to Design", "zen"),
    );
    click(
      "#zenBuildProject",
      async () => {
        await api("build", {}, p);
        await refresh(p.name, "zen", true);
      },
      screen,
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-instructions">
    <div class="zenLoadingPanel"><p role="status">Preparing step-by-step build instructions…</p></div>
  </div>`;

  let data;
  try {
    data = await api("designer", { action: "instructions", name: p.name }, null, {
      abortKey: "zen:instructions",
    });
  } catch (err) {
    if (isAbortError(err) || ticket !== getGeneration()) return;
    screen.innerHTML = renderMissingProjectCard(
      "instructions",
      "Instructions unavailable",
      err.message || "Could not load instructions.",
      btn("zenRetryInstr", "Retry", "refresh", "primary") +
        btn("zenBackToFff", "Back to Form · Fit · Function", "arrow"),
    );
    click("#zenRetryInstr", () => renderInstructionsStage(p, ticket, ctx), screen);
    click("#zenBackToFff", () => setZenStage("fff"), screen);
    return;
  }

  if (ticket !== getGeneration()) return;

  const prep = data.prep || {};
  const steps = Array.isArray(data.steps) ? data.steps : [];
  const inlineSvg = safeInlineSvg(data.review_svg);
  const domainKind = p.kind || data.domain || "wood";
  const isWood = domainKind === "wood";
  const instrUnits = getUnits(p.units || ctx.db?.units);
  const extraDims = Array.isArray(data.dimensions) ? data.dimensions : [];
  const extraChecks = Array.isArray(data.checks) ? data.checks : [];

  screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-instructions">
    <article class="zenManual">
      <header class="zenManualHeader">
        <div>
          <span class="zenManualEyebrow">${esc(isWood ? "Assembly & Fabrication Manual" : `${DOMAIN_LABELS[domainKind] || label(domainKind)} Fabrication Guide`)} · Rev ${esc((data.revision || p.revision || "").slice(0, 8))}</span>
          <h1>${esc(data.title || p.title || label(p.name))}</h1>
          ${data.summary ? `<p class="zenManualSummary">${esc(data.summary)}</p>` : ""}
        </div>
        <div class="zenManualActions noPrint">
          ${
            data.has_assembly_html
              ? `<button type="button" id="zenInstrHtmlBtn">${icon("download")}<span>Assembly HTML</span></button>`
              : ""
          }
          ${
            data.has_assembly_pdf
              ? `<button type="button" id="zenInstrPdfBtn">${icon("download")}<span>Assembly PDF</span></button>`
              : ""
          }
          <button type="button" id="zenPrintManualBtn">${icon("print")}<span>Print Manual</span></button>
        </div>
      </header>

      <section class="zenManualSection" aria-labelledby="zenPrepHeading">
        <h2 id="zenPrepHeading">What You Need</h2>
        <div class="zenPrepGrid">
          <div class="zenPrepCard"><h3>Stock</h3>${formatPrepList(prep.stock)}</div>
          <div class="zenPrepCard"><h3>${isWood ? "Finish &amp; Paint" : "Material &amp; Notes"}</h3>${formatPrepList(prep.finish)}</div>
          <div class="zenPrepCard"><h3>Hardware</h3>${formatPrepList(prep.hardware)}</div>
          <div class="zenPrepCard"><h3>Tools</h3>${formatPrepList(prep.tools)}</div>
        </div>
      </section>

      ${
        extraDims.length || extraChecks.length
          ? `<section class="zenManualSection" aria-labelledby="zenInstrChecksHeading">
              <h2 id="zenInstrChecksHeading">Dimensions &amp; Checks</h2>
              ${
                extraDims.length
                  ? `<ul class="zenVerifyList">${extraDims
                      .map((it) => {
                        const row = formatFffValue(it, instrUnits);
                        if (row.text) return `<li><span>${esc(row.text)}</span></li>`;
                        return `<li><span class="zenVerifyItemLabel">${esc(row.label)}</span><span class="zenVerifyItemVal">${esc(row.value)}</span></li>`;
                      })
                      .join("")}</ul>`
                  : ""
              }
              ${
                extraChecks.length
                  ? `<ul class="zenVerifyList">${extraChecks
                      .map((it) => {
                        const row = formatFffValue(it, instrUnits);
                        if (row.text) return `<li><span>${esc(row.text)}</span></li>`;
                        return `<li${row.ok === false ? ' class="isItemWarn"' : ""}><span class="zenVerifyItemLabel">${esc(row.label)}</span><span class="zenVerifyItemVal">${esc(row.value || (row.ok === false ? "Check" : "Pass"))}</span></li>`;
                      })
                      .join("")}</ul>`
                  : ""
              }
            </section>`
          : ""
      }

      ${
        inlineSvg
          ? `<section class="zenManualSection" aria-labelledby="zenOverviewHeading">
              <div class="zenSectionRow">
                <h2 id="zenOverviewHeading">Orthographic Overview</h2>
                <button type="button" id="zenManualSvgDl" class="noPrint">${icon("download")}<span>Download SVG</span></button>
              </div>
              <div class="zenManualSvgWrap"><img class="zenManualSvgImg" src="${svgURL(inlineSvg)}" alt="Orthographic overview drawing"></div>
            </section>`
          : ""
      }

      <section class="zenManualSection" aria-labelledby="zenStepsHeading">
        <h2 id="zenStepsHeading">Step-by-Step Build</h2>
        <ol class="zenStepList">
          ${steps
            .map((s, idx) => {
              const num = String(s.step ?? idx + 1).padStart(2, "0");
              const parts = Array.isArray(s.parts) ? s.parts : [];
              const hw = Array.isArray(s.hardware) ? s.hardware : [];
              return `<li class="zenStepCard">
                <div class="zenStepNum" aria-hidden="true">${esc(num)}</div>
                <div class="zenStepBody">
                  <h3>${esc(s.title || `Step ${num}`)}</h3>
                  ${
                    parts.length || hw.length
                      ? `<div class="zenStepPills">
                          ${parts.map((pt) => `<span class="zenPartPill">${esc(typeof pt === "string" ? pt : pt.label || pt.name || JSON.stringify(pt))}</span>`).join("")}
                          ${hw.map((h) => `<span class="zenHardwarePill">${esc(typeof h === "string" ? h : h.label || h.name || JSON.stringify(h))}</span>`).join("")}
                        </div>`
                      : ""
                  }
                  ${s.action ? `<p class="zenStepAction">${esc(s.action)}</p>` : ""}
                  ${
                    s.check
                      ? `<div class="zenVerifyBox"><strong>Verify check:</strong> <span>${esc(s.check)}</span></div>`
                      : ""
                  }
                </div>
              </li>`;
            })
            .join("")}
        </ol>
      </section>

      <footer class="zenStageFooter noPrint">
        <button type="button" id="zenBackFffBtn" class="zenSecondaryBtn">← Back to Form · Fit · Function</button>
        <button type="button" id="zenStartBuildBtn" class="zenPrimaryCta">Start Build (Shop Floor) →</button>
      </footer>
    </article>
  </div>`;

  click("#zenPrintManualBtn", () => window.print(), screen);
  click("#zenBackFffBtn", () => setZenStage("fff"), screen);
  click("#zenStartBuildBtn", () => setZenStage("build"), screen);

  if (inlineSvg) {
    click(
      "#zenManualSvgDl",
      () => {
        download(
          `${p.name}-review.svg`,
          new Blob([data.review_svg], { type: "image/svg+xml;charset=utf-8" }),
        );
      },
      screen,
    );
  }

  if (data.has_assembly_html) {
    click(
      "#zenInstrHtmlBtn",
      async () => {
        const res = await api("packet-html", { file: "assembly.html" }, p);
        const blob =
          res instanceof Blob
            ? res
            : new Blob([res?.html ?? ""], { type: "text/html;charset=utf-8" });
        download(`${p.name}-assembly.html`, blob);
      },
      screen,
    );
  }

  if (data.has_assembly_pdf) {
    click(
      "#zenInstrPdfBtn",
      async () => {
        const res = await api("file", { file: "assembly.pdf" }, p);
        const blob =
          res instanceof Blob
            ? res
            : new Blob([res], { type: "application/pdf" });
        download(`${p.name}-assembly.pdf`, blob);
      },
      screen,
    );
  }
}

// ---------- Stage 4: Build ----------

async function renderBuildStage(p, ticket, ctx) {
  const { screen, views, getGeneration, setZenStage, refresh, go } = ctx;

  if (!p?.name) {
    screen.innerHTML = renderMissingProjectCard(
      "build",
      "Build",
      "Create and verify a design first to open its shop-floor build packet.",
      btn("zenBackToDesign", "Back to Design", "zen", "primary"),
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  screen.innerHTML = `<div class="zenWorkspace zenBuildStage" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-build">
    <div class="zenBuildTopBar noPrint">
      <button type="button" id="zenBackInstrBtn" class="zenSecondaryBtn">← Back to Instructions</button>
      <span class="zenBuildNote">Shop floor checklists, cut list, hardware schedule, and printable shop packet</span>
      <div class="zenBuildActions">
        <button type="button" id="zenBuildCutPlanBtn" class="zenSecondaryBtn">Cut plan &amp; nesting</button>
        <button type="button" id="zenBuildEditDimsBtn" class="zenSecondaryBtn">Edit dimensions</button>
      </div>
    </div>
    <div class="zenPacketHost" id="zenPacketHost"></div>
  </div>`;

  click("#zenBackInstrBtn", () => setZenStage("instructions"), screen);
  click("#zenBuildCutPlanBtn", () => go?.("materials", p.name), screen);
  click("#zenBuildEditDimsBtn", () => go?.("design", p.name), screen);

  const packetHost = $("#zenPacketHost", screen);
  const zenHostCtx = {
    ...ctx,
    screen: packetHost,
    refresh: async (projName = p.name, dest = "zen", force = false) =>
      refresh(projName, dest === "packet" ? "zen" : dest, force),
  };

  const hidePacketUnitBtn = () => {
    const pBtn = $("#packetUnitsBtn", packetHost);
    if (pBtn) pBtn.hidden = true;
  };

  await renderPacket(p, ticket, zenHostCtx);
  hidePacketUnitBtn();

  const onUnitsChange = () => {
    if (ticket !== getGeneration() || !packetHost.isConnected) return;
    renderPacket(p, ticket, zenHostCtx)
      .then(hidePacketUnitBtn)
      .catch((err) => {
        if (!isAbortError(err)) toast(err.message);
      });
  };
  window.addEventListener("cad-units-change", onUnitsChange);
  views.push({
    dispose() {
      window.removeEventListener("cad-units-change", onUnitsChange);
    },
  });
}

// ---------- Main entry & stage helper ----------

export function setZenStage(stage, ctx) {
  return ctx?.setZenStage?.(stage);
}

export async function renderZen(pOrCtx, ticketArg, ctxArg) {
  let p = pOrCtx;
  let ticket = ticketArg;
  let ctx = ctxArg;
  if (!ctx && pOrCtx && typeof pOrCtx === "object" && "screen" in pOrCtx) {
    ctx = pOrCtx;
    p = ctx.getCurrent?.() || null;
    ticket = ctx.getGeneration?.() ?? 0;
  }

  const stage = ctx?.getZenStage?.() || "design";
  if (stage === "fff") return renderFffStage(p, ticket, ctx);
  if (stage === "instructions") return renderInstructionsStage(p, ticket, ctx);
  if (stage === "build") return renderBuildStage(p, ticket, ctx);
  return renderDesignStage(p, ticket, ctx);
}
