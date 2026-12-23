// Workspace settings client state, schema hydration, legacy localStorage migration,
// and live SSE snapshot application.

import { api } from "./api.js";
import { normalizeImageModelId } from "./engines.js";
import { cloneJson } from "./ui.js";

const LEGACY_UNITS_KEY = "cad_workshop_units";
const LEGACY_ROLES_KEY = "cad_workshop_model_roles";
const LEGACY_ENGINE_KEY = "cad_workshop_default_engine";
const LEGACY_MODEL_KEY = "cad_workshop_default_model";
const MIGRATED_KEY = "cad_workshop_settings_migrated_v1";

export const FALLBACK_DEFAULTS = {
  "units.display_units": "in",
  "units.imperial_precision": 16,
  "ai_roles.design_chat": { engine: "offline", model: null },
  "ai_roles.studio_cad": { engine: "offline", model: null },
  "ai_roles.enclosure_edit": { engine: "offline", model: null, models: {} },
  "ai_roles.design_image": { engine: "grounded3d", model: null },
  "ai_roles.design_vision": { engine: "offline", model: null },
  "designer.auto_connect": false,
  "designer.default_start_mode": "3d",
  "designer.default_finish": "natural-birch",
  "designer.show_props": true,
  "wood.default_stock_preset": "us-ply-23-32",
  "wood.default_kerf_mm": 3.175,
  "wood.default_trim_mm": 12.7,
  "printing.default_printer_profile": "generic-pla",
  "viewer.show_edges": true,
  "viewer.show_keepouts": true,
  "viewer.show_hardware": true,
  "viewer.default_camera": "iso",
};

const FINISH_ENUM = [
  "natural-birch",
  "warm-oak",
  "walnut",
  "pine",
  "white",
  "off-white",
  "light-gray",
  "charcoal",
  "matte-black",
  "blue",
  "slate-blue",
  "navy",
  "cobalt-blue",
  "teal",
  "sage-green",
  "forest-green",
  "terracotta",
  "red",
  "yellow",
];

export const FALLBACK_SCHEMA = [
  {
    key: "units.display_units",
    category: "units",
    type: "enum",
    enum: ["in", "mm"],
    default: "in",
    description: "Default display units across the Studio and shop packet.",
  },
  {
    key: "units.imperial_precision",
    category: "units",
    type: "enum",
    enum: [8, 16, 32],
    default: 16,
    description: "Fractional inch rounding denominator (1/8, 1/16, or 1/32).",
  },
  {
    key: "ai_roles.design_chat",
    category: "ai_roles",
    type: "object",
    default: { engine: "offline", model: null },
    description: "Engine and model for Zen Stage 1 design chat.",
  },
  {
    key: "ai_roles.studio_cad",
    category: "ai_roles",
    type: "object",
    default: { engine: "offline", model: null },
    description: "Engine and model for Advanced Studio CAD edits & Q&A.",
  },
  {
    key: "ai_roles.enclosure_edit",
    category: "ai_roles",
    type: "object",
    default: { engine: "offline", model: null, models: {} },
    description: "Default engine and model for prepared OpenSCAD enclosure edits.",
  },
  {
    key: "ai_roles.design_image",
    category: "ai_roles",
    type: "object",
    default: { engine: "grounded3d", model: null },
    description: "Provider and model for photorealistic concept renders.",
  },
  {
    key: "ai_roles.design_vision",
    category: "ai_roles",
    type: "object",
    default: { engine: "offline", model: null },
    description: "Engine and model for drawing & blueprint vision inspection.",
  },
  {
    key: "designer.auto_connect",
    category: "designer",
    type: "bool",
    default: false,
    description: "Load model lists for configured subscriptions at Studio startup. No prompts or designs are sent.",
  },
  {
    key: "designer.default_start_mode",
    category: "designer",
    type: "enum",
    enum: ["3d", "photoreal"],
    default: "3d",
    description: "Default visual mode when starting a new Zen Designer concept.",
  },
  {
    key: "designer.default_finish",
    category: "designer",
    type: "enum",
    enum: FINISH_ENUM,
    default: "natural-birch",
    description: "Default wood or paint finish for new Zen Designer concepts.",
  },
  {
    key: "designer.show_props",
    category: "designer",
    type: "bool",
    default: true,
    description: "Show tote and keep-out prop silhouettes in Form · Fit · Function.",
  },
  {
    key: "wood.default_stock_preset",
    category: "wood",
    type: "enum",
    enum: ["us-ply-23-32", "us-ply-nominal", "baltic-birch-18", "metric-18"],
    default: "us-ply-23-32",
    description: "Default plywood stock preset for new woodworking projects.",
  },
  {
    key: "wood.default_kerf_mm",
    category: "wood",
    type: "number",
    min: 0.5,
    max: 6.0,
    default: 3.175,
    description: "Default saw blade kerf allowance in millimeters.",
  },
  {
    key: "wood.default_trim_mm",
    category: "wood",
    type: "number",
    min: 0.0,
    max: 50.0,
    default: 12.7,
    description: "Default sheet edge trim margin in millimeters.",
  },
  {
    key: "printing.default_printer_profile",
    category: "printing",
    type: "string",
    default: "generic-pla",
    description: "Default printer/material profile slug for part builds.",
  },
  {
    key: "viewer.show_edges",
    category: "viewer",
    type: "bool",
    default: true,
    description: "Show sharp edge lines in the 3D viewport by default.",
  },
  {
    key: "viewer.show_keepouts",
    category: "viewer",
    type: "bool",
    default: true,
    description: "Show keep-out envelopes and props in the 3D viewport by default.",
  },
  {
    key: "viewer.show_hardware",
    category: "viewer",
    type: "bool",
    default: true,
    description: "Show fastener and hardware silhouettes in the 3D viewport by default.",
  },
  {
    key: "viewer.default_camera",
    category: "viewer",
    type: "enum",
    enum: ["iso", "front", "top", "right"],
    default: "iso",
    description: "Default 3D camera orientation when opening a model.",
  },
];

let currentSettings = cloneValue(FALLBACK_DEFAULTS);
let currentSchema = cloneValue(FALLBACK_SCHEMA);
let currentVersion = 0;
let hydrated = false;
const listeners = new Set();

function cloneValue(val) {
  if (val === null || val === undefined || typeof val !== "object") return val;
  return cloneJson(val, Array.isArray(val) ? [...val] : { ...val });
}

function valuesEqual(a, b) {
  if (a === b) return true;
  if (a && b && typeof a === "object" && typeof b === "object") {
    return JSON.stringify(a) === JSON.stringify(b);
  }
  return false;
}

function syncLegacyStorageMirror(settings) {
  try {
    const units = settings["units.display_units"];
    if (units === "in" || units === "mm") {
      localStorage.setItem(LEGACY_UNITS_KEY, units);
    }
    const roles = {
      design_chat: cloneValue(
        settings["ai_roles.design_chat"] || FALLBACK_DEFAULTS["ai_roles.design_chat"],
      ),
      design_image: cloneValue(
        settings["ai_roles.design_image"] || FALLBACK_DEFAULTS["ai_roles.design_image"],
      ),
      studio_cad: cloneValue(
        settings["ai_roles.studio_cad"] || FALLBACK_DEFAULTS["ai_roles.studio_cad"],
      ),
      design_vision: cloneValue(
        settings["ai_roles.design_vision"] || FALLBACK_DEFAULTS["ai_roles.design_vision"],
      ),
    };
    localStorage.setItem(LEGACY_ROLES_KEY, JSON.stringify(roles));
    if (roles.design_chat?.engine) {
      localStorage.setItem(LEGACY_ENGINE_KEY, roles.design_chat.engine);
      if (roles.design_chat.model) {
        localStorage.setItem(LEGACY_MODEL_KEY, roles.design_chat.model);
      } else {
        localStorage.removeItem(LEGACY_MODEL_KEY);
      }
    }
  } catch {}
}

function normalizeLegacyRole(role, raw) {
  const def = FALLBACK_DEFAULTS[`ai_roles.${role}`] || { engine: "offline", model: null };
  if (!raw || typeof raw !== "object") return cloneValue(def);
  const eng = typeof raw.engine === "string" && raw.engine.trim() ? raw.engine.trim() : def.engine;
  let mod =
    eng !== "offline" && eng !== "grounded3d" && typeof raw.model === "string" && raw.model.trim()
      ? raw.model.trim()
      : null;
  if (role === "design_image") {
    mod = normalizeImageModelId(eng, mod);
  }
  return { engine: eng, model: mod };
}

function buildLegacyMigrationPatch(serverSettings, serverVersion) {
  try {
    if (localStorage.getItem(MIGRATED_KEY) === "1") return null;
  } catch {
    return null;
  }

  // If settings.json already exists on disk (version > 0) or server already differs from defaults,
  // treat server settings as authoritative and do not overwrite MCP/CLI edits.
  if (Number(serverVersion) > 0) {
    return {};
  }
  for (const [k, defVal] of Object.entries(FALLBACK_DEFAULTS)) {
    if (Object.hasOwn(serverSettings, k) && !valuesEqual(serverSettings[k], defVal)) {
      return {};
    }
  }

  const patch = {};
  try {
    const legacyUnits = localStorage.getItem(LEGACY_UNITS_KEY);
    if (
      (legacyUnits === "in" || legacyUnits === "mm") &&
      legacyUnits !== serverSettings["units.display_units"]
    ) {
      patch["units.display_units"] = legacyUnits;
    }

    const rawRoles = localStorage.getItem(LEGACY_ROLES_KEY);
    if (rawRoles) {
      const parsed = JSON.parse(rawRoles);
      if (parsed && typeof parsed === "object") {
        for (const role of ["design_chat", "studio_cad", "design_image", "design_vision"]) {
          if (parsed[role] && typeof parsed[role] === "object") {
            const norm = normalizeLegacyRole(role, parsed[role]);
            const key = `ai_roles.${role}`;
            if (!valuesEqual(norm, serverSettings[key])) {
              patch[key] = norm;
            }
          }
        }
      }
    } else {
      const legacyEngine = localStorage.getItem(LEGACY_ENGINE_KEY) || "";
      const legacyModel = localStorage.getItem(LEGACY_MODEL_KEY) || "";
      if (legacyEngine) {
        const chatRole = normalizeLegacyRole("design_chat", {
          engine: legacyEngine,
          model: legacyModel || null,
        });
        const cadRole = normalizeLegacyRole("studio_cad", {
          engine: legacyEngine,
          model: legacyModel || null,
        });
        if (!valuesEqual(chatRole, serverSettings["ai_roles.design_chat"])) {
          patch["ai_roles.design_chat"] = chatRole;
        }
        if (!valuesEqual(cadRole, serverSettings["ai_roles.studio_cad"])) {
          patch["ai_roles.studio_cad"] = cadRole;
        }
      }
    }
  } catch {}
  return patch;
}

function notifyChange(changedKeys, changedMap = {}, { mirror = true } = {}) {
  if (mirror) syncLegacyStorageMirror(currentSettings);
  if (
    changedKeys.includes("units.display_units") ||
    changedKeys.includes("units.imperial_precision")
  ) {
    window.dispatchEvent(
      new CustomEvent("cad-units-change", {
        detail: {
          units: currentSettings["units.display_units"] === "mm" ? "mm" : "in",
          precision: Number(currentSettings["units.imperial_precision"]) || 16,
        },
      }),
    );
  }
  const detail = {
    settings: getAllSettings(),
    changed: cloneValue(changedMap) || {},
    changedKeys: [...changedKeys],
  };
  window.dispatchEvent(new CustomEvent("cad-settings-change", { detail }));
  for (const cb of [...listeners]) {
    try {
      cb(detail);
    } catch {}
  }
}

export function isSettingsHydrated() {
  return hydrated;
}

export function getSetting(key, fallback) {
  if (Object.hasOwn(currentSettings, key) && currentSettings[key] !== undefined) {
    return cloneValue(currentSettings[key]);
  }
  if (fallback !== undefined) return cloneValue(fallback);
  if (Object.hasOwn(FALLBACK_DEFAULTS, key)) return cloneValue(FALLBACK_DEFAULTS[key]);
  return undefined;
}

export function getAllSettings() {
  return cloneValue(currentSettings);
}

export function getSettingsSchema() {
  return cloneValue(currentSchema);
}

// The enclosure editor has a stricter provider catalog than Studio chat.
// Keep temporary choices on the form until the user explicitly saves a default.
export function bindEnclosurePlanner(host, providers, engine, onChange) {
  const provider = host.querySelector("[data-planner]");
  const model = host.querySelector("[data-planner-model]");
  const local = host.querySelector("[data-planner-local]");
  const choices = new Map(providers.map((p) => [p.id, p.model]));
  provider.replaceChildren(new Option("Offline commands", "offline"));
  for (const item of providers) {
    const option = new Option(item.name, item.id);
    if (item.ready === false) {
      option.text += " · Unavailable";
      option.disabled = true;
    }
    provider.add(option);
  }
  provider.value = engine;
  const read = () => {
    const item = providers.find((p) => p.id === provider.value);
    const id = item?.id === "ollama" ? local.value.trim() : model.value;
    const route = item?.routes?.[id];
    return {
      item,
      engine: provider.value,
      model: item ? id : null,
      destination: route ? "OpenRouter forwards this request to " + route + "." : "",
    };
  };
  const change = () => {
    const selection = read();
    if (selection.item) choices.set(selection.engine, selection.model);
    onChange(selection);
  };
  provider.onchange = () => {
    const item = providers.find((p) => p.id === provider.value);
    const models = item?.models || [];
    const isLocal = item?.id === "ollama";
    model.hidden = !item || isLocal;
    local.hidden = !isLocal;
    model.replaceChildren(...models.map((m) => new Option(m, m)));
    if (isLocal) {
      local.list.replaceChildren(...models.map((m) => new Option(m, m)));
      local.value = choices.get(item.id);
    } else if (item) {
      model.value = choices.get(item.id);
    }
    change();
  };
  model.onchange = local.oninput = change;
  provider.onchange();
  return read;
}

export function applySettingsSnapshot(data, opts = {}) {
  if (!data || typeof data !== "object") return [];
  const incoming =
    data.settings && typeof data.settings === "object" ? data.settings : null;
  if (Array.isArray(data.schema) && data.schema.length) {
    currentSchema = cloneValue(data.schema);
  }
  if (data.version !== undefined && data.version !== null) {
    currentVersion = Number(data.version) || 0;
  }
  if (!incoming) return [];

  const prev = currentSettings;
  const next = { ...cloneValue(FALLBACK_DEFAULTS), ...cloneValue(prev) };
  for (const [k, v] of Object.entries(incoming)) {
    next[k] = cloneValue(v);
  }
  const changedKeys = [];
  const keysToCheck = new Set([...Object.keys(prev), ...Object.keys(next)]);
  for (const k of keysToCheck) {
    if (!valuesEqual(prev[k], next[k])) {
      changedKeys.push(k);
    }
  }
  const wasHydrated = hydrated;
  currentSettings = next;
  hydrated = true;

  if (changedKeys.length || !wasHydrated) {
    notifyChange(changedKeys, data.changed || {}, { mirror: opts.mirror !== false });
  }
  return changedKeys;
}

export async function loadWorkspaceSettings({ demo = false } = {}) {
  const res = await api("settings", { action: "get" }, null, { global: true });
  const serverSettings = res?.settings || {};
  const serverVersion = res?.version ?? 0;

  if (!demo) {
    const patch = buildLegacyMigrationPatch(serverSettings, serverVersion);
    if (patch !== null) {
      if (Object.keys(patch).length > 0) {
        try {
          const migrated = await api(
            "settings",
            { action: "set", patch },
            null,
            { global: true },
          );
          try {
            localStorage.setItem(MIGRATED_KEY, "1");
          } catch {}
          applySettingsSnapshot({
            ...res,
            ...(migrated || {}),
          });
          return {
            settings: getAllSettings(),
            schema: getSettingsSchema(),
            version: currentVersion,
          };
        } catch {}
      }
      try {
        localStorage.setItem(MIGRATED_KEY, "1");
      } catch {}
    }
  }

  applySettingsSnapshot(res, { mirror: !demo });
  return {
    settings: getAllSettings(),
    schema: getSettingsSchema(),
    version: currentVersion,
  };
}

export async function updateSettings(patch, opts = {}) {
  const payload = {
    action: "set",
    patch: cloneValue(patch),
    ...(opts.dry_run ? { dry_run: true } : {}),
  };
  const res = await api("settings", payload, null, { global: true });
  if (!opts.dry_run && res) {
    applySettingsSnapshot(res);
  }
  return res;
}

export async function resetSettings(opts = {}) {
  const payload = {
    action: "reset",
    ...(Array.isArray(opts.keys) ? { keys: opts.keys } : {}),
    ...(opts.category ? { category: opts.category } : {}),
  };
  const res = await api("settings", payload, null, { global: true });
  if (res) {
    applySettingsSnapshot(res);
  }
  return res;
}

export function setSettingOptimistic(key, value) {
  const prev = currentSettings[key];
  const nextVal = cloneValue(value);
  currentSettings[key] = nextVal;
  if (!valuesEqual(prev, nextVal)) {
    notifyChange([key], { [key]: { before: prev, after: nextVal } });
  }
  if (hydrated) {
    return updateSettings({ [key]: nextVal }).catch(() => null);
  }
  return Promise.resolve(null);
}

export function onSettingsChange(cb) {
  if (typeof cb !== "function") return () => {};
  listeners.add(cb);
  return () => listeners.delete(cb);
}
