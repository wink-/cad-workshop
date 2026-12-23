// Design & Mesh Assembly view with upgraded 3D controls (cutaway, explode,
// keep-outs, hardware, click-to-select, click-to-measure, and mm/in unit toggle).

import {
  agentControlsHtml,
  bindAgentControls,
  bindThreadActions,
  conversations,
  renderThreadHtml,
  submitAgent,
} from "../agent.js";
import { api, geo, isAbortError } from "../api.js";
import { bindInspector } from "../inspection.js";
import { bindEnclosurePlanner } from "../settings.js";
import {
  bindExports,
  bindValidation,
  downloads,
  placeParts,
  showMesh,
} from "../shared.js";
import {
  $,
  all,
  btn,
  click,
  closeDialog,
  copyText,
  details,
  download,
  entries,
  esc,
  facts,
  fmt,
  fmtLen,
  getUnits,
  icon,
  label,
  note,
  openDialog,
  setUnits,
  setupToolbarRoving,
  shortRev,
  size,
  svgURL,
  table,
  tag,
  task,
  tiny,
  title,
  toast,
  warnings,
} from "../ui.js";

const DESIGN_CHIPS = [
  "What are the dimensions?",
  "Checks & warnings",
  "What can this computer do?",
];

const VIEWER_HINT_KEY = "cad_viewer_hint_seen";
const VIEWER_HINT_TEXT =
  "Drag orbit · Shift-drag pan · Scroll zoom · Click part";

export function paramUnit(key, sourceUnits = "") {
  const full = String(key || "").toLowerCase();
  const leaf = full.split(".").pop() || "";
  if (leaf === "density_g_cm3") return "g/cm³";
  if (leaf === "deposited_fraction") return "";
  if (leaf.endsWith("_percent")) return "%";
  if (leaf === "price_per_kg") return "/kg";
  if (leaf === "flow_mm3_s") return "mm³/s";
  if (leaf === "setup_min") return "min";
  if (leaf === "machine_per_hour") return "/hr";
  if (
    [
      "scale",
      "pitch",
      "section_x",
      "section_y",
      "shelves",
      "bays",
      "rows",
      "cols",
      "columns",
      "tiers",
      "doors",
      "drawers",
      "wall_lines",
      "min_layers",
      "copies",
    ].includes(leaf) ||
    leaf.endsWith("_count") ||
    leaf.endsWith("_ratio") ||
    leaf.endsWith("_factor")
  ) {
    return "";
  }
  if (leaf.endsWith("_mm")) return "mm";
  if (leaf.endsWith("_in")) return "in";
  if (leaf.endsWith("_deg") || leaf.endsWith("_angle")) return "°";
  return sourceUnits || "";
}

const _MIXED_RE = /^([+-]?)(\d+)(?:\s+|-)\s*(\d+)\s*\/\s*(\d+)(?:\s*("|in|mm))?$/i;
const _FRAC_RE = /^([+-]?)\s*(\d+)\s*\/\s*(\d+)(?:\s*("|in|mm))?$/i;
const _DEC_RE = /^([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:\s*("|in|mm))?$/i;

export function parseDimensionInput(raw, defaultUnits = "mm") {
  if (raw === null || raw === undefined) return null;
  const s = typeof raw === "number" ? (Number.isFinite(raw) ? String(raw) : "") : String(raw).trim();
  if (!s) return null;

  let value = NaN;
  let unitToken = null;
  let m = _MIXED_RE.exec(s);
  if (m) {
    const sign = m[1] === "-" ? -1 : 1;
    const whole = Number(m[2]);
    const num = Number(m[3]);
    const den = Number(m[4]);
    if (!Number.isFinite(whole) || !Number.isFinite(num) || !Number.isFinite(den) || den <= 0) {
      return null;
    }
    value = sign * (whole + num / den);
    unitToken = m[5] || null;
  } else if ((m = _FRAC_RE.exec(s))) {
    const sign = m[1] === "-" ? -1 : 1;
    const num = Number(m[2]);
    const den = Number(m[3]);
    if (!Number.isFinite(num) || !Number.isFinite(den) || den <= 0) {
      return null;
    }
    value = sign * (num / den);
    unitToken = m[4] || null;
  } else if ((m = _DEC_RE.exec(s))) {
    value = Number(m[1]);
    unitToken = m[2] || null;
  } else {
    return null;
  }

  if (!Number.isFinite(value)) return null;

  const targetUnits = defaultUnits === "in" ? "in" : "mm";
  if (unitToken) {
    const explicit = unitToken === '"' || unitToken.toLowerCase() === "in" ? "in" : "mm";
    if (explicit === "in" && targetUnits === "mm") value *= 25.4;
    else if (explicit === "mm" && targetUnits === "in") value /= 25.4;
  }

  if (!Number.isFinite(value)) return null;
  const rounded = +value.toFixed(6);
  const clean = Object.is(rounded, -0) ? 0 : rounded;
  return String(clean);
}

function viewerHintSeen() {
  try {
    return localStorage.getItem(VIEWER_HINT_KEY) === "1";
  } catch {
    return true;
  }
}

function viewerHintHtml() {
  return `<div class="viewerHint" id="viewerHint"${viewerHintSeen() ? " hidden" : ""}>${VIEWER_HINT_TEXT}</div>`;
}

function bindViewerHint(host) {
  const hint = $("#viewerHint");
  if (!hint || hint.hidden || !host) return;
  const dismiss = () => {
    hint.hidden = true;
    try {
      localStorage.setItem(VIEWER_HINT_KEY, "1");
    } catch {}
  };
  host.addEventListener("pointerdown", dismiss, { once: true });
}

function viewToolsHtml(units) {
  return `<div class="tools" role="toolbar" focusgroup="toolbar wrap" aria-label="3D viewport controls" aria-controls="object">
    <div class="toolGroup" role="group" aria-label="Render mode">
      <button type="button" id="modeTechnical" aria-pressed="true" title="Technical WebGL 1.0 CAD viewport">Technical</button>
      <button type="button" id="modeStudio" aria-pressed="false" title="Three.js PBR Studio render">Studio render</button>
    </div>
    <span class="toolSep" role="separator" aria-orientation="vertical"></span>
    <div class="toolGroup" role="group" aria-label="Camera views">
      <button type="button" id="hero" hidden>Hero</button>
      ${["Iso", "Top", "Front", "Back", "Right"].map((k) => btn(k.toLowerCase(), k)).join("")}
    </div>
    <span class="toolSep" role="separator" aria-orientation="vertical"></span>
    <div class="toolGroup" role="group" aria-label="Display toggles">
      <button type="button" id="edges" aria-pressed="true" title="Toggle edge lines">Edges</button>
      <button type="button" id="keepouts" aria-pressed="true" title="Toggle keep-out envelopes">Keep-outs</button>
      <button type="button" id="hardware" aria-pressed="true" title="Toggle hardware & fasteners">Hardware</button>
      <button type="button" id="measure" aria-pressed="false" title="Click two parts to measure gap and center-to-center distance">${icon("ruler")}Measure</button>
      <button type="button" id="unitsToggle" aria-pressed="${units === "in"}" title="Toggle Metric (mm) / Imperial (1/16 in)">${units === "in" ? "in" : "mm"}</button>
    </div>
    <span class="toolSep" role="separator" aria-orientation="vertical"></span>
    <div class="toolGroup" role="group" aria-label="Zoom">
      ${tiny("out", "Zoom out", "minus")}${tiny("in", "Zoom in", "plus")}
    </div>
    <span class="toolSep" id="studioExportSep" role="separator" aria-orientation="vertical" hidden></span>
    <div class="toolGroup" id="studioExportGroup" role="group" aria-label="Studio export" hidden>
      <button type="button" id="exportStudioPng" title="Export 1920×1080 offline PNG still">Export PNG</button>
    </div>
  </div>`;
}

function viewerControlsBarHtml() {
  return `<div class="viewerHud" aria-live="polite">
    <div class="viewerBanner" id="partSelectBanner" hidden>
      <span id="partSelectText"></span>
      <button type="button" id="clearPartSelect" class="tinyLink">Clear</button>
    </div>
    <div class="viewerBanner measureBanner" id="measureBar" hidden>
      <span id="measureText"></span>
      <button type="button" id="copyMeasure" class="copyBtn" title="Copy measurement" hidden>Copy</button>
      <button type="button" id="clearMeasure" class="tinyLink">Clear</button>
    </div>
  </div>
  <div class="viewerAdjustBar">
    <div class="adjustControl">
      <label for="cutAxis">${icon("cut")}Cutaway</label>
      <select id="cutAxis" aria-label="Cutaway axis">
        <option value="-1">Off</option>
        <option value="0">X</option>
        <option value="1">Y</option>
        <option value="2">Z</option>
      </select>
      <input id="cutPercent" type="range" min="0" max="100" value="50" aria-label="Cutaway plane position" disabled>
      <span id="cutReadout" class="minor">Off</span>
    </div>
    <div class="adjustControl">
      <label for="explodePercent">${icon("explode")}Explode</label>
      <input id="explodePercent" type="range" min="0" max="100" value="0" aria-label="Explode spread percentage">
      <span id="explodeReadout" class="minor">0%</span>
    </div>
  </div>`;
}

function formatMeasurement(m, units) {
  if (!m) return "";
  const parts = [];
  if (Number.isFinite(m.gap)) parts.push(`Gap: ${fmtLen(m.gap, units)}`);
  if (Number.isFinite(m.c2c)) parts.push(`Center-to-center: ${fmtLen(m.c2c, units)}`);
  const axisGaps = [
    ["dX", m.gx],
    ["dY", m.gy],
    ["dZ", m.gz],
  ]
    .filter(([, v]) => Number.isFinite(v))
    .map(([k, v]) => `${k} ${fmtLen(v, units)}`);
  if (axisGaps.length) parts.push(`(${axisGaps.join(", ")})`);
  if (Number.isFinite(m.dzTop)) parts.push(`Top ΔZ: ${fmtLen(m.dzTop, units)}`);
  return parts.join(" · ") || "Measured";
}

function bindViewerControls({ getViewer, onUnitsChange, onRenderMode, onExportPng }) {
  const toolbar = $(".tools");
  setupToolbarRoving(toolbar);

  let measureActive = false;
  let lastMeasurement = null;
  let selectedPart = null;
  let renderMode = "technical";

  const actSafe = (key, val) => {
    const v = getViewer();
    if (typeof v?.act === "function") {
      return v.act(key, val);
    }
    return undefined;
  };

  const syncModeUi = () => {
    const isStudio = renderMode === "studio";
    $("#modeTechnical")?.setAttribute("aria-pressed", String(!isStudio));
    $("#modeStudio")?.setAttribute("aria-pressed", String(isStudio));
    if ($("#hero")) $("#hero").hidden = !isStudio;
    if ($("#studioExportSep")) $("#studioExportSep").hidden = !isStudio;
    if ($("#studioExportGroup")) $("#studioExportGroup").hidden = !isStudio;
    if ($("#measure")) $("#measure").disabled = isStudio;
  };

  const syncPressedStates = () => {
    const v = getViewer();
    const state = typeof v?.getState === "function" ? v.getState() : null;
    if (!state) return;
    if (typeof state.edges === "boolean" && $("#edges")) {
      $("#edges").setAttribute("aria-pressed", String(state.edges));
    }
    if (typeof state.keepouts === "boolean" && $("#keepouts")) {
      $("#keepouts").setAttribute("aria-pressed", String(state.keepouts));
    }
    if (typeof state.hardware === "boolean" && $("#hardware")) {
      $("#hardware").setAttribute("aria-pressed", String(state.hardware));
    }
    if (typeof state.measure === "boolean" && $("#measure")) {
      measureActive = state.measure;
      $("#measure").setAttribute("aria-pressed", String(state.measure));
    }
    if (state.cut && $("#cutAxis") && $("#cutPercent")) {
      const axis = String(state.cut.axis ?? -1);
      $("#cutAxis").value = axis;
      const pct = Number(state.cut.percent ?? 50);
      $("#cutPercent").value = String(pct);
      $("#cutPercent").disabled = axis === "-1";
      if ($("#cutReadout")) {
        $("#cutReadout").textContent =
          axis === "-1" ? "Off" : `${["X", "Y", "Z"][Number(axis)] || ""} ${pct}%`;
      }
    }
    if (typeof state.explode === "number" && $("#explodePercent")) {
      $("#explodePercent").value = String(state.explode);
      if ($("#explodeReadout")) $("#explodeReadout").textContent = `${state.explode}%`;
    }
    syncModeUi();
  };

  const renderSelectBanner = () => {
    const banner = $("#partSelectBanner");
    const text = $("#partSelectText");
    if (!banner || !text) return;
    if (!selectedPart) {
      banner.hidden = true;
      text.textContent = "";
      return;
    }
    const name =
      selectedPart.label ||
      selectedPart.id ||
      `Part ${(selectedPart.index ?? 0) + 1}`;
    const meta = [
      selectedPart.role ? label(selectedPart.role) : "",
      selectedPart.detail || "",
    ]
      .filter(Boolean)
      .join(" · ");
    text.textContent = meta ? `Selected: ${name} (${meta})` : `Selected: ${name}`;
    banner.hidden = false;
  };

  const renderMeasureBanner = () => {
    const bar = $("#measureBar");
    const text = $("#measureText");
    const copyBtn = $("#copyMeasure");
    if (!bar || !text) return;
    const units = getUnits();
    if (lastMeasurement) {
      text.textContent = formatMeasurement(lastMeasurement, units);
      if (copyBtn) copyBtn.hidden = false;
      bar.hidden = false;
    } else if (measureActive) {
      text.textContent =
        "Measure mode: click two parts in the 3D view to measure gap and center-to-center distance.";
      if (copyBtn) copyBtn.hidden = true;
      bar.hidden = false;
    } else {
      bar.hidden = true;
      if (copyBtn) copyBtn.hidden = true;
      text.textContent = "";
    }
  };

  for (const key of ["hero", "iso", "top", "front", "back", "right", "in", "out"]) {
    click("#" + key, () => actSafe(key));
  }

  const setRenderMode = (next) => {
    const mode = next === "studio" ? "studio" : "technical";
    if (mode === renderMode) return;
    renderMode = mode;
    if (mode === "studio" && measureActive) {
      measureActive = false;
      lastMeasurement = null;
      renderMeasureBanner();
    }
    syncModeUi();
    onRenderMode?.(mode);
  };
  click("#modeTechnical", () => setRenderMode("technical"));
  click("#modeStudio", () => setRenderMode("studio"));
  click("#exportStudioPng", () => onExportPng?.());

  for (const toggleId of ["edges", "keepouts", "hardware"]) {
    click("#" + toggleId, () => {
      const el = $("#" + toggleId);
      const next = el?.getAttribute("aria-pressed") !== "true";
      actSafe(toggleId, next);
      el?.setAttribute("aria-pressed", String(next));
      syncPressedStates();
    });
  }

  click("#measure", () => {
    if (renderMode === "studio") return;
    measureActive = !measureActive;
    if (measureActive) actSafe("measure-clear");
    actSafe("measure", measureActive);
    $("#measure")?.setAttribute("aria-pressed", String(measureActive));
    if (!measureActive) lastMeasurement = null;
    syncPressedStates();
    renderMeasureBanner();
  });

  click("#unitsToggle", () => {
    const next = setUnits(getUnits() === "in" ? "mm" : "in");
    const btnEl = $("#unitsToggle");
    if (btnEl) {
      btnEl.textContent = next;
      btnEl.setAttribute("aria-pressed", String(next === "in"));
    }
    actSafe("units", next);
    renderMeasureBanner();
    if (onUnitsChange) onUnitsChange(next);
  });

  click("#clearPartSelect", () => {
    selectedPart = null;
    actSafe("reset");
    renderSelectBanner();
  });

  const clearMeasureAndSelection = () => {
    selectedPart = null;
    lastMeasurement = null;
    measureActive = false;
    actSafe("measure-clear");
    actSafe("measure", false);
    $("#measure")?.setAttribute("aria-pressed", "false");
    renderSelectBanner();
    renderMeasureBanner();
  };

  click("#copyMeasure", async () => {
    const txt = $("#measureText")?.textContent || lastMeasurement?.text || "";
    if (!txt) return;
    await copyText(txt, "Measurement");
  });

  click("#clearMeasure", () => {
    lastMeasurement = null;
    actSafe("measure-clear");
    if (measureActive) {
      actSafe("measure", false);
      measureActive = false;
      $("#measure")?.setAttribute("aria-pressed", "false");
    }
    renderMeasureBanner();
  });

  const applyCut = () => {
    const axis = Number($("#cutAxis")?.value ?? -1);
    const percent = Number($("#cutPercent")?.value ?? 50);
    if ($("#cutPercent")) $("#cutPercent").disabled = axis < 0;
    if ($("#cutReadout")) {
      $("#cutReadout").textContent =
        axis < 0 ? "Off" : `${["X", "Y", "Z"][axis] || ""} ${percent}%`;
    }
    actSafe("cut", { axis, percent });
  };
  if ($("#cutAxis")) $("#cutAxis").onchange = applyCut;
  if ($("#cutPercent")) $("#cutPercent").oninput = applyCut;

  if ($("#explodePercent")) {
    $("#explodePercent").oninput = () => {
      const pct = Number($("#explodePercent").value);
      if ($("#explodeReadout")) $("#explodeReadout").textContent = `${pct}%`;
      actSafe("explode", pct);
    };
  }

  const applyCurrentControlsToViewer = () => {
    const v = getViewer();
    if (!v || typeof v.act !== "function") return;
    v.act("units", getUnits());
    const axis = Number($("#cutAxis")?.value ?? -1);
    const pct = Number($("#cutPercent")?.value ?? 50);
    if (axis >= 0) v.act("cut", { axis, percent: pct });
    const exp = Number($("#explodePercent")?.value ?? 0);
    if (exp > 0) v.act("explode", exp);
    for (const toggleId of ["edges", "keepouts", "hardware"]) {
      const el = $("#" + toggleId);
      if (el) {
        if (renderMode === "studio" && toggleId === "edges") {
          // Keep Studio render clean by default while still honoring explicit user toggles.
          el.setAttribute("aria-pressed", String(Boolean(v.getState?.()?.edges)));
        } else {
          v.act(toggleId, el.getAttribute("aria-pressed") === "true");
        }
      }
    }
    if (measureActive && renderMode !== "studio") v.act("measure", true);
    syncModeUi();
  };

  return {
    viewerOpts: {
      onSelect: (info) => {
        selectedPart = info || null;
        renderSelectBanner();
      },
      onMeasure: (m) => {
        lastMeasurement = m || null;
        renderMeasureBanner();
      },
    },
    getRenderMode: () => renderMode,
    setRenderMode,
    applyCurrentControlsToViewer,
    clearMeasureAndSelection,
  };
}

function requirementPanel(report) {
  if (!report) return btn("addIntent", "Record requirements", "plus");
  const count = report.checks.filter((c) => c.passed).length;
  return `<details class="requirement" ${report.ok ? "" : "open"}><summary>${count} / ${report.checks.length} requirements met</summary>
  ${report.ok ? "" : warnings(report.corrections)}
  ${table(
    ["Field", "Observed", "Required"],
    report.checks.map((c) => [c.field, c.observed, c.expected]),
  )}
  <p>To revise the brief, edit intent.json in this project and refresh.</p></details>`;
}

async function recordRequirements(p, ticket, ctx) {
  const { getGeneration, isDirty, refresh } = ctx;
  const values = await api("intent-list", {}, p);
  if (ticket !== getGeneration() || isDirty()) return;
  const names = Object.keys(values).sort(
    (a, b) =>
      Number(!a.startsWith("step.")) - Number(!b.startsWith("step.")) ||
      a.localeCompare(b),
  );
  const html = `<div class="row"><h1 class="dialogTitle" id="intentTitle">Record requirements</h1><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>
    <p>Enter the values from the brief. Keep the current value to lock it. Source dimensions use the design units. STEP lengths are in millimeters.</p>
    <div id="targets"></div>
    ${btn("another", "Add requirement", "plus")}
    <p>Creates intent.json in this project. Saves and design releases must meet all recorded requirements.</p>
    <div id="dialogError" role="status"></div>
    ${btn("writeIntent", "Record requirements", "check", "primary")}`;

  openDialog(html, { closedBy: "any", labelledBy: "intentTitle" });

  function row() {
    const el = document.createElement("div");
    el.className = "intentRow";
    el.innerHTML = `<select aria-label="Measurement">${names.map((k) => `<option value="${esc(k)}">${esc(k)}</option>`).join("")}</select>
    <input type="number" step="any" aria-label="Required value" required><button type="button" aria-label="Remove requirement">${icon("close")}</button>`;
    const sel = el.querySelector("select"),
      input = el.querySelector("input");
    const used = all("#targets select").map((x) => x.value);
    sel.value = names.find((n) => !used.includes(n)) || names[0];
    sel.onchange = () => {
      input.value = values[sel.value];
    };
    sel.onchange();
    el.querySelector("button").onclick = () => el.remove();
    $("#targets").append(el);
  }
  row();
  click("#cancel", () => closeDialog());
  click("#another", row);
  click("#writeIntent", async () => {
    const targets = Object.create(null);
    for (const el of all("#targets .intentRow")) {
      const k = el.querySelector("select").value,
        v = el.querySelector("input").valueAsNumber;
      if (!Number.isFinite(v) || k in targets)
        throw Error("Choose distinct measurements and enter numbers.");
      targets[k] = v;
    }
    if (!Object.keys(targets).length) throw Error("Add a requirement.");
    await api("intent-create", { targets }, p);
    closeDialog("saved");
    await refresh(p.name, "design", true);
    toast("Requirements recorded.");
  });
}

async function assemblyEditor(p, ticket, show, ctx) {
  const { getGeneration, setDirty, refresh } = ctx;
  const panel = $("#assemblyEditor");
  const request = (action, data = {}) =>
    api("assembly-edit", { action, ...data }, p);
  const { controls, runtime, providers, provider: initial, warning } = await request("options");
  if (ticket !== getGeneration()) return;
  let preview = null;
  const commands = [
    "20 mm taller",
    "Add 1 vent",
    "Round the corners",
    "Add lid grips",
  ];
  const version = p.edit_version;
  panel.innerHTML = `<div class="row"><h2>${icon("assistant")} Edit enclosure</h2><div class="grow"></div><span class="tag">v${version}</span></div>
    <fieldset id="editFields">
    <div id="proposal"></div>
    ${
      runtime.ready
        ? `<label for="planner">Edit with</label>
    <select id="planner" data-planner></select>
    <select id="plannerModel" data-planner-model aria-label="Enclosure model" hidden></select>
    <input id="localModel" data-planner-local list="plannerTags" aria-label="Installed Ollama model and tag" spellcheck="false" autocomplete="off" hidden>
    <datalist id="plannerTags"></datalist>
    <p class="minor">Changes here apply until you reopen Design. Save defaults in Settings → Model roles.</p>
    <p id="plannerNote"></p>
    <textarea id="instruction" rows="3" maxlength="1000" aria-label="Describe an enclosure change" placeholder="Make the enclosure 20 mm taller" spellcheck="false"></textarea>
    <div class="row examples">${commands.map((x) => `<button type="button">${x}</button>`).join("")}</div>
    ${btn("planEdit", "Preview change", "design", "primary")}`
        : note(runtime.detail)
    }
    <p id="editProgress" role="status"></p>
    <details><summary>Available changes and limits</summary>
    <p>Use the commands below with values in range. Board connectors stay fixed.</p>
    ${entries(controls)
      .map(
        ([field, [t, v, low, high]]) =>
          `<p><b>${esc(t)}</b><br>Saved ${v} · Range ${low}–${high}${field.endsWith("_mm") ? " mm" : ""}<br><small>${esc(commandExample(field, v, low, high))}</small></p>`,
      )
      .join("")}</details>
    ${
      version
        ? `<details id="restorePanel"><summary>Version history</summary>
    <p>Preview an older version, then approve to save it as v${version + 1}.</p>
    <div class="row"><select id="version" aria-label="Previous version">${Array.from({ length: version }, (_, i) => `<option value="${version - i - 1}">v${version - i - 1}${i === version - 1 ? " · Original" : ""}</option>`).join("")}</select>
    ${btn("restoreVersion", "Preview", "history")}</div></details>`
        : ""
    }
    </fieldset>`;
  const fields = $("#editFields"),
    progress = $("#editProgress"),
    provider = $("#planner");
  function commandExample(field, value, low, high) {
    const example = value === high ? low : high;
    if (field === "rear_switch")
      return "Move the power switch to the " + (value ? "front" : "rear");
    const name = {
      height_mm: "height",
      lid_mm: "lid thickness",
      vent_width_mm: "vent width",
      vent_count: "vent count",
      corner_mm: "corner radius",
      gland_x_mm: "gland X",
      grip_mm: "grip depth",
    }[field];
    return "Set " + name + " to " + example + (field.endsWith("_mm") ? " mm" : "");
  }
  function providerChanged({ item, model, destination }) {
    $("#plannerNote").textContent = warning || (item
      ? [item.ready ? "" : "Planner unavailable. Choose another option.", destination, item.detail]
          .filter(Boolean).join(" ")
      : "Use a short offline command.");
    $("#planEdit").disabled = Boolean(item && (!item.ready || !model));
    $("#planEdit").textContent = item
      ? "Review AI request"
      : preview
        ? "Revise preview"
        : "Preview change";
  }
  function progressText(text, failed = false) {
    progress.classList.toggle("problem", failed);
    progress.textContent = text;
  }
  async function run(text, fn) {
    fields.disabled = true;
    progressText(text);
    try {
      await fn();
    } catch (e) {
      progressText(e.message, true);
    } finally {
      fields.disabled = false;
    }
  }
  function compare(after) {
    show(after ? preview : null);
    $("#savedView").setAttribute("aria-pressed", String(!after));
    $("#newView").setAttribute("aria-pressed", String(after));
    $("#approveEdit").disabled = !after;
  }
  function present(result) {
    if (ticket !== getGeneration()) return;
    preview = result;
    const isDirty = !!preview;
    setDirty(isDirty);
    $("#files").disabled = $("#validate").disabled = isDirty;
    if ($("#restorePanel")) $("#restorePanel").hidden = isDirty;
    if (provider) {
      providerChanged(readPlanner());
      $("#instruction").value = "";
      $("#instruction").placeholder = isDirty
        ? "Revise this preview, e.g. 5 mm shorter"
        : "Make the enclosure 20 mm taller";
    }
    progressText("");
    const area = $("#proposal");
    if (!isDirty) {
      area.innerHTML = "";
      show(null);
      return;
    }
    const checks = preview.checks;
    const diff = entries(controls).filter(
      ([k, [, v]]) => v !== preview.values[k],
    );
    area.innerHTML = `<div class="row">${btn("savedView", "Saved v" + version)}${btn("newView", "Preview")}</div>
      <p class="minor">Unsaved · ${esc(preview.planner)}</p>
      ${diff.map(([k, [t, v]]) => `<p><strong>${esc(t)}</strong> · ${v} → ${preview.values[k]}${k.endsWith("_mm") ? " mm" : ""}</p>`).join("")}
      <p>${esc(preview.changed.join(", "))}</p>
      <p>Mesh, dimensions and bed fit checked. ${checks.web_mm} mm between slots. ${checks.sections} sampled sections.</p>
      ${checks.warnings.map((w) => `<p class="warning">${esc(w)}</p>`).join("")}
      <div class="row">${btn("approveEdit", "Approve v" + (version + 1), "check", "primary")}${btn("rejectEdit", "Reject")}</div>
      ${provider ? "<h3>Revise this preview</h3>" : ""}`;
    $("#savedView").onclick = () => compare(false);
    $("#newView").onclick = () => compare(true);
    compare(true);
    $("#approveEdit").onclick = () =>
      run("Verifying the approved files…", async () => {
        const saved = await request("approve", { token: preview.token });
        if (ticket === getGeneration()) {
          await refresh(p.name, "design", true);
          toast(
            "Saved v" +
              saved.version +
              ". Earlier versions are in Version history.",
          );
        }
      });
    $("#rejectEdit").onclick = () =>
      run("Discarding…", async () => {
        await request("reject", { token: preview.token });
        present(null);
      });
    if (panel.getBoundingClientRect().top < 0)
      panel.scrollIntoView({ block: "start" });
  }
  const building =
    "Rebuilding parts and checking fit locally. This can take a few minutes…";
  if (version) {
    $("#restoreVersion").onclick = () =>
      run("Checking the saved version…", async () =>
        present(
          await request("restore", { version: Number($("#version").value) }),
        ),
      );
  }
  if (!provider) return;
  const readPlanner = bindEnclosurePlanner(fields, providers, initial, providerChanged);
  all("#assemblyEditor .examples button").forEach(
    (b) =>
      (b.onclick = () => {
        $("#instruction").value = b.textContent;
        $("#instruction").focus();
      }),
  );
  $("#planEdit").onclick = () =>
    run(
      readPlanner().item ? "Preparing the request locally…" : building,
      async () => {
        const { item, engine, model, destination } = readPlanner();
        const result = await request("prepare", {
          provider: engine,
          model: model ?? "",
          message: $("#instruction").value.trim(),
          previous: preview?.token || null,
        });
        if (ticket !== getGeneration()) return;
        if (!result.challenge) return present(result);
        progressText("");
        const html = `<h1 class="dialogTitle" id="planTitle">Review one ${item.remote ? "cloud" : "local"} request</h1>
      <p><strong>${esc(item.name)} · ${esc(result.model)}</strong></p>
      ${destination ? `<p>${esc(destination)}</p>` : ""}
      <p>${esc(item.detail)}</p>
      <p>Review the full Workshop prompt below. It includes your text and dimensions. Remove sensitive details before sending. Approval to save the result is separate.</p>
      <pre class="editPrompt">${esc(result.prompt)}</pre>
      <div class="row dialogActions">${btn("cancelPlan", "Cancel")}${btn("sendPlan", item.remote ? "Send once to " + esc(item.name) : "Run once locally", "send", "primary")}</div>`;
        let sent = false;
        openDialog(html, {
          closedBy: "closerequest",
          labelledBy: "planTitle",
          onClose: () => {
            if (!sent)
              request("cancel", { challenge: result.challenge }).catch(() => {});
          },
        });
        $("#cancelPlan").onclick = () => closeDialog("cancel");
        $("#sendPlan").onclick = () => {
          sent = true;
          closeDialog("send");
          return run(
            "Waiting for the planner, then rebuilding and checking the parts locally…",
            async () =>
              present(
                await request("confirm", { challenge: result.challenge }),
              ),
          );
        };
      },
    );
}

export async function renderAssemblyDesign(p, ticket, ctx) {
  const { screen, views, getGeneration, refresh, removeView } = ctx;
  const ready = p.status === "Current";
  const splits = p.parts.reduce(
    (n, part) => n + (part.straight_edge_splits || 0),
    0,
  );
  const modes = ["Assembled", "Lids off", "Exploded"];
  const units = getUnits(p.units);
  const parts = p.parts.map((part, i) => {
    const dims = part.size_mm ? fmt(part.size_mm) + " mm" : label(part.role);
    return `<button type="button" class="component" data-part="${i}" ${ready ? "" : "disabled"}>
      <span class="swatch ${esc(part.role)}"></span><span>${esc(part.label)}<small>${dims}</small></span></button>`;
  });

  screen.innerHTML =
    title(
      esc(p.title),
      `${tag(p)} <span class="minor">Mesh assembly · Source ${esc(shortRev(p.revision))}</span>`,
      ready
        ? btn("files", "Exports", "download") +
            btn("validate", "Validate", "check", "primary")
        : btn("build", "Build assembly", "design", "primary"),
    ) +
    `<div class="workbench">
    <section class="panel stage">
    ${
      ready
        ? `<div class="row assemblyViews">${modes.map((mode, i) => btn("mode" + i, mode)).join("")}</div>
      <div class="viewport grid">${viewToolsHtml(units)}<div id="object">Loading parts…</div>
      ${viewerHintHtml()}
      <div class="caption"><span id="size">${size(p, units)}</span></div></div>
      ${viewerControlsBarHtml()}`
        : `<div class="empty grid">${icon("design")}<h2>${size(p, units)}</h2>
        <p>Expected assembled size</p><p>Choose <strong>Build assembly</strong> to check the meshes, position the parts and save a multi-object 3MF.</p></div>`
    }
    <div class="pad"><h2 id="assemblyTitle">${ready ? "Assembled" : "Source parts"}</h2>
    <p id="assemblyCheck" role="status">${ready ? "Drag to rotate or choose a part to see its print orientation. Validate reopens the saved build." : "The build uses local STL files. It never executes project scripts."}</p>
    <p id="splitReport" ${splits ? "" : "hidden"}>${splits} zero-area faces corrected by splitting adjacent faces at existing vertices. Source files preserved.</p>
    <p>Use the individual STL files for slicing. The assembled 3MF is for inspection.</p></div></section>
    <section class="panel inspector">${ready && p.edit_id ? '<div id="assemblyEditor">Loading edit controls…</div>' : ""}<h2>Parts</h2><p>Usable print area · ${fmt(p.bed_mm)} mm</p>
    <div class="components">${parts.join("")}</div><p class="minor">Check physical fit before printing the full set.</p></section>
    </div>`;

  const status = $("#assemblyCheck");
  if (!ready) {
    click("#build", async () => {
      status.textContent =
        "Checking the individual meshes and building the assembly…";
      try {
        await api("assembly-build", {}, p);
        if (ticket === getGeneration()) await refresh(p.name, "design", true);
      } catch (e) {
        status.textContent = e.message;
      }
    });
    return;
  }

  click("#validate", async () => {
    status.textContent = "Reopening the assembly and checking the source parts…";
    try {
      await api("assembly-validate", {}, p);
      status.textContent =
        "Validation passed. Source meshes, print bounds and assembled 3MF checked.";
    } catch (e) {
      status.textContent = "Validation failed. " + e.message;
    }
  });

  click("#files", () => {
    openDialog(
      `<div class="row"><h1 class="dialogTitle" id="asmFilesTitle">Assembly exports</h1><div class="grow"></div>${tiny("cancel", "Close", "close")}</div><p>Inspect the assembled 3MF. Select individual print files for slicing.</p>${downloads(p)}`,
      { closedBy: "any", labelledBy: "asmFilesTitle" },
    );
    bindExports(p);
    click("#cancel", () => closeDialog());
  });

  const saved = await geo(p, false, { abortKey: "design:mesh" });
  if (ticket !== getGeneration()) return;

  let viewer,
    shown = p,
    models = saved,
    viewMode = modes[0];

  const updateSizeCaption = (u = getUnits()) => {
    if (!$("#size")) return;
    const part = shown.parts[viewMode];
    const dimsText = part
      ? size({ metrics: { size_mm: part.size_mm } }, u)
      : "Assembled · " + size(shown, u);
    $("#size").textContent = (shown !== p ? "Preview · " : "") + dimsText;
  };

  const controls = bindViewerControls({
    getViewer: () => viewer,
    onUnitsChange: (u) => updateSizeCaption(u),
    onRenderMode: () => display(viewMode),
    onExportPng: async () => {
      if (!viewer?.renderStill) {
        toast("Switch to Studio render to export PNG.");
        return;
      }
      const res = await viewer.renderStill({ width: 1920, height: 1080, mime: "image/png" });
      download(`${p.name}-assembly-studio-1080p.png`, res.blob);
      toast(`Exported ${res.width}×${res.height} PNG (${Math.round(res.renderMs)} ms).`);
    },
  });
  bindViewerHint($("#object"));

  const onAssemblyClear = () => {
    if (ticket !== getGeneration()) return;
    controls.clearMeasureAndSelection();
  };
  window.addEventListener("cad-viewer-clear", onAssemblyClear);
  views.push({
    dispose() {
      window.removeEventListener("cad-viewer-clear", onAssemblyClear);
    },
  });

  function display(mode) {
    viewMode = mode;
    const part = shown.parts[mode];
    const caption = part ? part.label + " · Print orientation" : mode;
    $("#assemblyTitle").textContent = caption;
    updateSizeCaption(getUnits());
    viewer?.dispose();
    if (viewer) removeView(viewer);
    $("#object").innerHTML = '<canvas aria-label="3D assembly view"></canvas>';
    viewer = showMesh(
      $("#object canvas"),
      placeParts(shown, models, mode),
      "assembly",
      true,
      views,
      { ...controls.viewerOpts, renderMode: controls.getRenderMode() },
    );
    controls.applyCurrentControlsToViewer();
    modes.forEach((m, i) =>
      $("#mode" + i).setAttribute("aria-pressed", String(mode === m)),
    );
    all("[data-part]").forEach((b, i) =>
      b.setAttribute("aria-pressed", String(mode === i)),
    );
  }

  modes.forEach((m, i) => click("#mode" + i, () => display(m)));
  all("[data-part]").forEach((b, i) => (b.onclick = () => display(i)));
  display(modes[0]);

  if (p.edit_id) {
    await assemblyEditor(
      p,
      ticket,
      (preview) => {
        shown = preview?.info || p;
        models = preview?.mesh || saved;
        const count = shown.parts.reduce(
          (n, part) => n + (part.straight_edge_splits || 0),
          0,
        );
        $("#splitReport").hidden = !count;
        $("#splitReport").textContent =
          `${count} zero-area faces corrected by splitting adjacent faces at existing vertices. Source files preserved.`;
        status.textContent = preview
          ? "Viewing proposed geometry. Approve to create a new version and its exports."
          : "Showing saved geometry. Select a part to see its print orientation.";
        all("[data-part] small").forEach(
          (el, i) => (el.textContent = fmt(shown.parts[i].size_mm) + " mm"),
        );
        display(viewMode);
      },
      ctx,
    );
  }
}

export async function renderDesign(p, ticket, ctx, selection) {
  const {
    screen,
    db,
    views,
    getGeneration,
    getCurrent,
    setDirty,
    schedule,
    refresh,
    activeSkills,
    removeView,
  } = ctx;

  const fields = entries(p.parameters),
    plan = p.kind === "plan";
  const units = getUnits(p.units);
  let checked = null, inspector, scope, lastSaved = true;
  if (p.kind === "wood") {
    screen.innerHTML = '<p role="status">Reading checked stock and geometry…</p>';
    checked = await api("mesh", { inspect: true }, p, { abortKey:"design:mesh" });
    if (ticket !== getGeneration()) return;
  }
  const inspection = checked?.inspection;
  const stock = entries(inspection?.fields || {});
  const parameters = {...p.parameters, ...inspection?.fields};
  let target = selection?.digest === p.digest ? selection?.id : null;

  screen.innerHTML =
    title(
      label(p.name),
      `${tag(p)} <span class="minor">${label(p.kind)} · Revision ${p.revisions.length}</span>`,
      btn("files", "Exports", "download") +
        btn("validate", "Validate", "check"),
    ) +
    `<div class="workbench"><div class="stage panel">
 <div class="viewport grid">${!plan ? viewToolsHtml(units) : ""}<div id="object">Generating view…</div>
 ${!plan ? viewerHintHtml() : ""}
 <div class="caption"><span id="size">${size(p, units)}</span>${p.kind === "building" ? btn("frame", "Show framing") : ""}</div></div>
 ${!plan ? '<div id="designMotion" class="cartHost"></div>' + viewerControlsBarHtml() + '<div id="tryScene"></div>' : ""}
 <div class="chat" id="designAgentBar"><div class="row chatHead"><h3>${icon("assistant")} Workshop assistant</h3><span class="grow"></span></div>
 ${agentControlsHtml("design")}
 <div class="chips" id="designChips">${DESIGN_CHIPS.map((c) => `<button type="button" class="chipBtn" data-chip="${esc(c)}">${esc(c)}</button>`).join("")}</div>
 <div id="thread" aria-live="polite"></div>
 <div id="pieceScope" hidden><span></span><button type="button" class="tinyLink">Whole project</button></div>
 <form id="ask"><input id="question" aria-label="Ask the assistant" autocomplete="off" required maxlength="2000" placeholder="Ask about dimensions or preview a change…"><button class="primary" aria-label="Send">${icon("send")}</button></form>
 </div></div>
 <section class="panel inspector">
 ${plan ? "" : `<section class="partInspect">
 <h2>Parts</h2>
 <input type="search" data-search placeholder="Find a part or material" aria-label="Find part">
 <select data-bodies aria-label="Named parts"></select>
 <div data-property></div>
 <div class="row"><button data-isolate>Isolate</button><button data-build>Build it</button><button data-change>Change this part</button></div>
 <small data-direct></small>
 <div data-stock-grid>${stock.map(([key,v])=>{
   const [,id,dim]=key.split(".");
   return `<label data-stock="${esc(id)}" hidden>${esc(label(dim.replace(/_(mm|in)$/,"")))} · ${esc(paramUnit(key))}<input type="text" inputmode="decimal" aria-label="${esc(key)}" data-key="${esc(key)}" value="${esc(v)}"></label>`;
 }).join("")}</div></section>`}
 <h2>Parameters</h2><p>Source values · ${esc(p.units)}</p>
 ${fields.length > 6 ? '<input id="paramFilter" class="paramFilter" type="search" placeholder="Filter parameters…" aria-label="Filter parameters">' : ""}
 ${fields.length ? '<div class="paramUndoBar"><button type="button" id="paramUndo" class="tinyLink" disabled title="Undo parameter edit (Ctrl+Z)">Undo</button><button type="button" id="paramRedo" class="tinyLink" disabled title="Redo parameter edit (Ctrl+Y)">Redo</button></div>' : ""}
 <div class="fields">${
   fields
     .map(([k, v], i) => {
       const shortName = k
         .split(".")
         .slice(-2)
         .filter((x) => x !== "dimensions" && x !== "parameters")
         .join(" · ");
       const dispName = label(shortName);
       const u = paramUnit(k, p.units);
       return `<div class="paramRow" data-param-search="${esc((shortName + " " + k).toLowerCase())}"><label title="${esc(k)}" for="dim${i}">${dispName}</label><div class="paramInputWrap"><input id="dim${i}" type="text" inputmode="decimal" value="${esc(v)}" data-key="${esc(k)}" autocomplete="off" spellcheck="false">${u ? `<span class="paramUnit">${esc(u)}</span>` : ""}<button type="button" class="paramReset" data-reset-key="${esc(k)}" title="Reset to saved value" aria-label="Reset ${esc(dispName)} to saved value" hidden>↺</button></div></div>`;
     })
     .join("") || "<p>No simple numeric fields in this design.</p>"
 }</div>
 <div id="intent">${requirementPanel(p.intent)}</div>
 ${p.intent && !p.intent.ok && fields.length ? btn("suggest", "Find correction", "search") : ""}
 <div id="preview" role="status">Edit a dimension to preview it.</div><div id="findings">${warnings(p.findings)}</div>
 <div class="actions">${btn("revert", "Reset")}${btn("save", "Save revision", null, "primary")}</div>
 <details id="sourceDrawer" class="sourceDrawer"><summary>Source (design.toml)</summary><div class="sourceBody"><div class="row sourceToolbar"><button type="button" id="sourcePreviewBtn">Preview source</button><button type="button" id="sourceSaveBtn" class="primary" disabled>Save source</button><button type="button" id="sourceRevertBtn" disabled>Revert</button></div><p id="sourceStatus" class="sourceStatus minor" role="status">Open to load design.toml.</p><textarea id="sourceEditor" class="sourceEditor" rows="16" spellcheck="false" aria-label="design.toml source editor"></textarea></div></details>
 <details><summary>Measurements</summary><div id="facts">${facts(p.metrics)}</div></details>
 ${details("Design assumptions", p.assumptions)}</section></div>`;

  if (!p.intent) click("#addIntent", () => recordRequirements(p, ticket, ctx));
  click("#files", () => {
    openDialog(
      `<div class="row"><h1 class="dialogTitle" id="exportsTitle">Saved exports</h1><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>${downloads(p)}`,
      { closedBy: "any", labelledBy: "exportsTitle" },
    );
    bindExports(p);
    click("#cancel", () => closeDialog());
  });
  bindValidation(p, getCurrent);

  let viewer,
    seq = 0,
    preview,
    previewResp = null,
    framing = false,
    lastModels = null,
    lastDrawing = null;

  const exportStudioPng = async (width = 1920, height = 1080) => {
    if (!viewer?.renderStill) {
      toast("Switch to Studio render to export PNG.");
      return null;
    }
    const res = await viewer.renderStill({ width, height, mime: "image/png" });
    download(`${p.name}-studio-${height}p.png`, res.blob);
    toast(`Exported ${res.width}×${res.height} PNG (${Math.round(res.renderMs)} ms).`);
    return res;
  };

  const controls = !plan
    ? bindViewerControls({
        getViewer: () => viewer,
        onUnitsChange: (u) => {
          inspector?.units();
          if ($("#size")) {
            $("#size").innerHTML = previewResp
              ? "Preview · " + size(previewResp, u)
              : size(p, u);
          }
        },
        onRenderMode: () => {
          if (lastModels || lastDrawing) display(lastModels, lastDrawing);
        },
        onExportPng: () => exportStudioPng(1920, 1080),
      })
    : null;
  if (!plan) bindViewerHint($("#object"));

  function display(models, drawing, saved = lastSaved) {
    if (ticket !== getGeneration()) return;
    lastSaved = saved;
    lastModels = models;
    lastDrawing = drawing;
    viewer?.dispose();
    if (viewer) removeView(viewer);
    const el = $("#object");
    if (plan) {
      el.innerHTML = `<img alt="Current plan" src="${esc(svgURL(drawing))}">`;
      return;
    }
    el.innerHTML =
      '<canvas aria-label="3D model. Drag to rotate, shift-drag to pan and scroll to zoom."></canvas>';
    const bodies = models.map(b=>({...b}));
    viewer = showMesh(
      el.firstChild,
      bodies,
      p.kind,
      true,
      views,
      {
        ...controls?.viewerOpts,
        onSelect(info) {
          controls.viewerOpts.onSelect(info);
          inspector?.selected(info);
          if (scope && scope !== info?.id) setScope(null);
        },
        motionHost: $("#designMotion"),
        renderMode: controls?.getRenderMode() || "technical",
      },
    );
    controls?.applyCurrentControlsToViewer();
    inspector?.attach(bodies, viewer, saved, target);
    target=null;
  }

  if (!plan && controls) {
    const prevDesignCapture = window.__cadStudioCapture || null;
    const designCapture = {
      scope: "design",
      getState: () => ({
        mode: controls.getRenderMode(),
        project: p.name,
        kind: p.kind,
        viewer: viewer?.getState?.() || null,
      }),
      setMode: async (next) => {
        controls.setRenderMode(next);
        return viewer?.getState?.() || null;
      },
      setCamera: (preset) => {
        viewer?.act?.(preset);
        return viewer?.getState?.() || null;
      },
      renderStill: async ({ width = 1920, height = 1080, mime = "image/png", cameraPreset = null } = {}) => {
        if (viewer?.renderStill) {
          const res = await viewer.renderStill({ width, height, mime, cameraPreset });
          return {
            dataUrl: res.dataUrl,
            width: res.width,
            height: res.height,
            renderMs: res.renderMs,
            mode: controls.getRenderMode(),
          };
        }
        const cEl = $("#object canvas");
        return {
          dataUrl: viewer?.snapshot?.(mime) || "",
          width: cEl?.width || 0,
          height: cEl?.height || 0,
          renderMs: 0,
          mode: controls.getRenderMode(),
        };
      },
    };
    window.__cadStudioCapture = designCapture;
    views.push({
      dispose() {
        if (window.__cadStudioCapture === designCapture) {
          window.__cadStudioCapture = prevDesignCapture;
        }
      },
    });
  }

  async function original(n) {
    const mesh = plan
      ? null
      : checked?.mesh || await geo(p, framing, { abortKey: "design:mesh" });
    const drawing = plan
      ? await (
          await api("file", { file: "review.svg" }, p, {
            abortKey: "design:svg",
          })
        ).text()
      : null;
    if (n === seq && ticket === getGeneration()) display(mesh, drawing, true);
  }

  click("#frame", async () => {
    const frameBtn = $("#frame");
    framing = !framing;
    if (frameBtn) {
      frameBtn.disabled = true;
      frameBtn.textContent = framing ? "Loading framing…" : "Loading shell…";
    }
    try {
      await original(++seq);
    } finally {
      if (frameBtn) {
        frameBtn.disabled = false;
        frameBtn.textContent = framing ? "Show shell" : "Show framing";
      }
    }
  });

  const inputs = all(".fields input, [data-stock] input");
  const resetBtns = new Map(
    all(".paramReset").map((b) => [b.dataset.resetKey, b]),
  );

  const paramFilterEl = $("#paramFilter");
  if (paramFilterEl) {
    paramFilterEl.oninput = () => {
      const q = paramFilterEl.value.trim().toLowerCase();
      all(".paramRow").forEach((row) => {
        const hay = row.dataset.paramSearch || "";
        row.hidden = Boolean(q && !hay.includes(q));
      });
    };
  }

  let sourceLoaded = false;
  let sourceLoading = false;
  let loadedSource = "";
  let sourcePreview = null;
  let sourcePreviewText = "";
  const sourceDrawer = $("#sourceDrawer");
  const sourceEditor = $("#sourceEditor");
  const sourceStatus = $("#sourceStatus");
  const sourcePreviewBtn = $("#sourcePreviewBtn");
  const sourceSaveBtn = $("#sourceSaveBtn");
  const sourceRevertBtn = $("#sourceRevertBtn");

  const isSourceDirty = () =>
    Boolean(sourceLoaded && sourceEditor && sourceEditor.value !== loadedSource);

  const setSourceStatus = (msg, cls = "minor") => {
    if (!sourceStatus) return;
    sourceStatus.textContent = msg;
    sourceStatus.className = `sourceStatus ${cls}`.trim();
  };

  if (sourceDrawer && sourceEditor) {
    sourceDrawer.addEventListener("toggle", async () => {
      if (!sourceDrawer.open || sourceLoaded || sourceLoading) return;
      sourceLoading = true;
      setSourceStatus("Loading design.toml…");
      try {
        const res = await api("project-source", { action: "read" }, p);
        if (ticket !== getGeneration()) return;
        sourceEditor.value = String(res?.text ?? "");
        loadedSource = sourceEditor.value;
        const editable = res?.editable !== false;
        sourceEditor.readOnly = !editable;
        if (sourcePreviewBtn) sourcePreviewBtn.disabled = !editable;
        sourceLoaded = true;
        sourcePreview = null;
        sourcePreviewText = "";
        if (sourceSaveBtn) sourceSaveBtn.disabled = true;
        if (sourceRevertBtn) sourceRevertBtn.disabled = true;
        setSourceStatus(
          editable
            ? "Loaded. Edit and click Preview source."
            : "Source is read-only.",
        );
      } catch (e) {
        if (!isAbortError(e) && ticket === getGeneration()) {
          setSourceStatus(e.message || "Could not load design.toml.", "problem");
        }
      } finally {
        sourceLoading = false;
      }
    });

    sourceEditor.oninput = () => {
      const dirty = isSourceDirty();
      sourcePreview = null;
      sourcePreviewText = "";
      if (sourceSaveBtn) sourceSaveBtn.disabled = true;
      if (sourceRevertBtn) sourceRevertBtn.disabled = !dirty;
      setDirty(dirty || Object.keys(readInputs().vals).length > 0);
      setSourceStatus(
        dirty
          ? "Unsaved edits. Click Preview source to validate."
          : "Matches saved design.toml.",
      );
    };

    if (sourceRevertBtn) {
      sourceRevertBtn.onclick = () => {
        sourceEditor.value = loadedSource;
        sourcePreview = null;
        sourcePreviewText = "";
        if (sourceSaveBtn) sourceSaveBtn.disabled = true;
        sourceRevertBtn.disabled = true;
        change();
        setSourceStatus("Reverted to saved design.toml.");
      };
    }

    if (sourcePreviewBtn) {
      sourcePreviewBtn.onclick = async () => {
        const text = sourceEditor.value;
        sourcePreviewBtn.disabled = true;
        if (sourceSaveBtn) sourceSaveBtn.disabled = true;
        setSourceStatus("Validating and previewing source…");
        try {
          const r = await api("project-source", { action: "preview", text }, p);
          if (ticket !== getGeneration() || sourceEditor.value !== text) return;
          display(r.mesh, r.drawing, false);
          if ($("#facts")) $("#facts").innerHTML = facts(r.metrics);
          if ($("#size")) $("#size").innerHTML = "Preview · " + size(r, getUnits());
          if ($("#findings")) $("#findings").innerHTML = warnings(r.findings);
          if (r.intent && $("#intent")) $("#intent").innerHTML = requirementPanel(r.intent);
          const blocked = Boolean(r.intent && !r.intent.ok);
          sourcePreview = r.preview;
          sourcePreviewText = text;
          if (sourceSaveBtn) sourceSaveBtn.disabled = blocked;
          setSourceStatus(
            blocked
              ? "Correction required · Unsaved"
              : "Preview ready · Unsaved",
            blocked ? "problem" : "good",
          );
        } catch (e) {
          sourcePreview = null;
          sourcePreviewText = "";
          if (!isAbortError(e) && ticket === getGeneration()) {
            setSourceStatus(e.message || "Preview failed.", "problem");
          }
        } finally {
          if (ticket === getGeneration() && sourcePreviewBtn) {
            sourcePreviewBtn.disabled = sourceEditor.readOnly;
          }
        }
      };
    }

    if (sourceSaveBtn) {
      sourceSaveBtn.onclick = async () => {
        if (!sourcePreview || sourceEditor.value !== sourcePreviewText) return;
        sourceSaveBtn.disabled = true;
        if (sourcePreviewBtn) sourcePreviewBtn.disabled = true;
        if (sourceRevertBtn) sourceRevertBtn.disabled = true;
        sourceEditor.readOnly = true;
        setSourceStatus("Saving and validating revision…");
        try {
          await api(
            "project-source",
            { action: "save", text: sourceEditor.value, preview: sourcePreview },
            p,
          );
          await refresh(p.name, "design", true);
          toast("Source saved and validated.");
        } catch (e) {
          if (ticket === getGeneration()) {
            setSourceStatus(e.message || "Save failed.", "problem");
            sourceEditor.readOnly = false;
            if (sourcePreviewBtn) sourcePreviewBtn.disabled = false;
            if (sourceRevertBtn) sourceRevertBtn.disabled = !isSourceDirty();
            sourceSaveBtn.disabled =
              !sourcePreview || sourceEditor.value !== sourcePreviewText;
          }
        }
      };
    }
  }

  const readInputs = () => {
    const vals = {};
    const invalid = [];
    for (const i of inputs) {
      const k = i.dataset.key;
      const raw = i.value.trim();
      const savedNum = Number(parameters[k]);
      const rBtn = resetBtns.get(k);
      if (raw === "") {
        i.setAttribute("aria-invalid", "true");
        invalid.push(k);
        if (rBtn) rBtn.hidden = false;
        continue;
      }
      const parsed = parseDimensionInput(raw, k.endsWith("_in") ? "in" : k.endsWith("_mm") ? "mm" : p.units);
      if (parsed === null) {
        i.setAttribute("aria-invalid", "true");
        invalid.push(k);
        if (rBtn) rBtn.hidden = false;
        continue;
      }
      i.removeAttribute("aria-invalid");
      const changed = Math.abs(Number(parsed) - savedNum) > 1e-9;
      if (changed) vals[k] = parsed;
      if (rBtn) rBtn.hidden = !changed;
    }
    return { vals, invalid };
  };

  const changes = () => readInputs().vals;

  const undoStack = [];
  const redoStack = [];
  const MAX_UNDO = 50;
  let undoTimer = null;
  let undoPendingBase = null;
  const snapshotInputs = () =>
    Object.fromEntries(inputs.map((i) => [i.dataset.key, i.value]));
  const snapshotsEqual = (a, b) =>
    Boolean(
      a &&
        b &&
        inputs.every((i) => a[i.dataset.key] === b[i.dataset.key]),
    );
  let lastCommitted = snapshotInputs();

  const syncUndoButtons = () => {
    if ($("#paramUndo")) {
      $("#paramUndo").disabled = undoStack.length === 0 && !undoPendingBase;
    }
    if ($("#paramRedo")) {
      $("#paramRedo").disabled = redoStack.length === 0;
    }
  };

  const flushUndoTimer = () => {
    if (undoTimer) {
      clearTimeout(undoTimer);
      undoTimer = null;
    }
    if (undoPendingBase) {
      const curr = snapshotInputs();
      if (!snapshotsEqual(undoPendingBase, curr)) {
        if (
          !undoStack.length ||
          !snapshotsEqual(undoStack[undoStack.length - 1], undoPendingBase)
        ) {
          undoStack.push(undoPendingBase);
          if (undoStack.length > MAX_UNDO) undoStack.shift();
        }
        redoStack.length = 0;
      }
      undoPendingBase = null;
      lastCommitted = curr;
      syncUndoButtons();
    }
  };

  const recordDiscreteEdit = (mutator) => {
    flushUndoTimer();
    const before = snapshotInputs();
    mutator();
    const after = snapshotInputs();
    if (!snapshotsEqual(before, after)) {
      if (
        !undoStack.length ||
        !snapshotsEqual(undoStack[undoStack.length - 1], before)
      ) {
        undoStack.push(before);
        if (undoStack.length > MAX_UNDO) undoStack.shift();
      }
      redoStack.length = 0;
      lastCommitted = after;
      syncUndoButtons();
    }
    change();
  };

  const applySnapshot = (snap) => {
    for (const i of inputs) {
      if (Object.hasOwn(snap, i.dataset.key)) i.value = snap[i.dataset.key];
    }
    lastCommitted = snapshotInputs();
    syncUndoButtons();
    change();
  };

  const doUndo = () => {
    flushUndoTimer();
    if (!undoStack.length) return;
    redoStack.push(snapshotInputs());
    applySnapshot(undoStack.pop());
  };

  const doRedo = () => {
    if (undoTimer) {
      clearTimeout(undoTimer);
      undoTimer = null;
    }
    undoPendingBase = null;
    if (!redoStack.length) return;
    undoStack.push(snapshotInputs());
    if (undoStack.length > MAX_UNDO) undoStack.shift();
    applySnapshot(redoStack.pop());
  };

  if ($("#paramUndo")) $("#paramUndo").onclick = doUndo;
  if ($("#paramRedo")) $("#paramRedo").onclick = doRedo;
  syncUndoButtons();

  function change() {
    schedule(null);
    const { vals, invalid } = readInputs(),
      n = ++seq;
    const isDirty = !!Object.keys(vals).length || invalid.length > 0;
    if (isDirty) {
      lastSaved = false;
      inspector?.dirty();
    }
    setDirty(isDirty || isSourceDirty());
    previewResp = null;
    $("#save").disabled = true;
    $("#revert").disabled = !isDirty;
    $("#validate").disabled = isDirty;
    if ($("#suggest")) $("#suggest").disabled = isDirty;
    if (p.intent) $("#intent").innerHTML = requirementPanel(p.intent);
    else if ($("#addIntent")) $("#addIntent").disabled = isDirty;
    $("#files").disabled = isDirty;
    if ($("#frame")) {
      $("#frame").disabled = isDirty;
      framing = false;
      $("#frame").textContent = "Show framing";
    }
    const previewEl = $("#preview");
    if (invalid.length) {
      previewEl.textContent =
        "Enter a valid number, fraction, or mixed value (e.g. 36 1/2, 23/32, 18.5).";
      previewEl.className = "problem";
      previewEl.title = "";
      $("#object").classList.remove("pending");
      return;
    }
    previewEl.textContent = isDirty ? "Regenerating…" : "Saved dimensions";
    previewEl.className = "";
    previewEl.title = "";
    $("#facts").innerHTML = facts(p.metrics);
    $("#size").innerHTML = size(p, getUnits());
    $("#findings").innerHTML = warnings(p.findings);
    if (!isDirty) {
      $("#object").classList.remove("pending");
      original(n).catch((e) => {
        if (!isAbortError(e)) toast(e.message);
      });
      return;
    }
    $("#object").classList.add("pending");
    schedule(async () => {
      try {
        const r = await api("preview", { changes: vals }, p);
        if (ticket !== getGeneration() || seq !== n) return;
        display(r.mesh, r.drawing, false);
        preview = r.preview;
        previewResp = r;
        $("#facts").innerHTML = facts(r.metrics);
        $("#size").innerHTML = "Preview · " + size(r, getUnits());
        $("#findings").innerHTML = warnings(r.findings);
        if (r.intent) $("#intent").innerHTML = requirementPanel(r.intent);
        const blocked = r.intent && !r.intent.ok;
        if (blocked) {
          previewEl.textContent = "Correction required · Unsaved";
          previewEl.title = "";
        } else if (r.fast_preview) {
          previewEl.textContent = Number.isFinite(r.elapsed_ms)
            ? `Fast preview · ${Math.round(r.elapsed_ms)} ms · Unsaved`
            : "Fast preview · Unsaved";
          previewEl.title =
            "Geometry preview only. Full STEP, DXF, PDF, and hash checks run on Save revision.";
        } else {
          previewEl.textContent = "Preview ready · Unsaved";
          previewEl.title = "";
        }
        previewEl.className = blocked ? "problem" : "";
        $("#save").disabled = !!blocked;
      } catch (e) {
        if (isAbortError(e)) return;
        if (ticket === getGeneration() && seq === n) {
          previewEl.textContent = e.message;
          previewEl.className = "problem";
          previewEl.title = "";
          await original(n);
        }
      } finally {
        if (ticket === getGeneration() && seq === n)
          $("#object").classList.remove("pending");
      }
    }, 220);
  }

  click("#suggest", () => {
    openDialog(
      `<div class="row"><h1 class="dialogTitle" id="suggestTitle">Find a correction</h1><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>
      <p>Select up to eight continuous dimensions the solver may change. Workshop rebuilds temporary designs and checks every requirement. This can take several minutes.</p>
      <div class="allowed">${fields.map(([k, v]) => `<label><input type="checkbox" value="${esc(k)}">${esc(k)} · ${fmt(v)}</label>`).join("")}</div>
      <div id="dialogError" role="status"></div>${btn("solve", "Calculate preview", "check", "primary")}`,
      { closedBy: "any", labelledBy: "suggestTitle" },
    );
    click("#cancel", () => closeDialog());
    click("#solve", async () => {
      const variables = all(".allowed input:checked").map((e) => e.value);
      if (!variables.length || variables.length > 8)
        throw Error("Choose one to eight dimensions.");
      $("#dialogError").textContent = "Rebuilding and measuring candidates…";
      const r = await api("intent-propose", { variables }, p);
      if (!$("#dialog")?.open || ticket !== getGeneration() || ctx.isDirty())
        return;
      if (!r.ok)
        throw Error(
          "No verified correction with these inputs. " +
            r.review.corrections[0],
        );
      closeDialog("solved");
      recordDiscreteEdit(() => {
        for (const input of inputs)
          if (Object.hasOwn(r.changes, input.dataset.key))
            input.value = r.changes[input.dataset.key];
      });
    });
  });

  inputs.forEach((i) => {
    i.oninput = () => {
      if (!undoPendingBase) undoPendingBase = lastCommitted;
      redoStack.length = 0;
      if (undoTimer) clearTimeout(undoTimer);
      undoTimer = setTimeout(() => {
        undoTimer = null;
        flushUndoTimer();
      }, 600);
      syncUndoButtons();
      change();
    };
  });

  resetBtns.forEach((b, k) => {
    b.onclick = () => {
      const target = inputs.find((i) => i.dataset.key === k);
      if (!target) return;
      recordDiscreteEdit(() => {
        target.value = String(parameters[k]);
      });
    };
  });

  if ($("#revert")) {
    $("#revert").onclick = () => {
      recordDiscreteEdit(() => {
        for (const el of inputs) el.value = String(parameters[el.dataset.key]);
      });
    };
  }

  const onUndoKeydown = (e) => {
    if (ticket !== getGeneration()) return;
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const active = document.activeElement;
    if (
      active &&
      (active.id === "question" ||
        active.id === "instruction" ||
        active.id === "sourceEditor" ||
        active.tagName === "TEXTAREA" ||
        active.isContentEditable)
    ) {
      return;
    }
    const key = e.key?.toLowerCase?.() || "";
    if (key === "z" && !e.shiftKey) {
      if (undoStack.length || undoPendingBase) {
        e.preventDefault();
        doUndo();
      }
    } else if ((key === "z" && e.shiftKey) || key === "y") {
      if (redoStack.length) {
        e.preventDefault();
        doRedo();
      }
    }
  };

  const onDesignSaveEvent = () => {
    if (ticket !== getGeneration()) return;
    const saveBtn = $("#save");
    if (saveBtn && !saveBtn.disabled) saveBtn.click();
  };

  const onViewerClearEvent = () => {
    if (ticket !== getGeneration() || !controls) return;
    controls.clearMeasureAndSelection();
  };

  window.addEventListener("keydown", onUndoKeydown);
  window.addEventListener("cad-design-save", onDesignSaveEvent);
  window.addEventListener("cad-viewer-clear", onViewerClearEvent);
  views.push({
    dispose() {
      if (undoTimer) {
        clearTimeout(undoTimer);
        undoTimer = null;
      }
      window.removeEventListener("keydown", onUndoKeydown);
      window.removeEventListener("cad-design-save", onDesignSaveEvent);
      window.removeEventListener("cad-viewer-clear", onViewerClearEvent);
    },
  });
  click("#save", async () => {
    inputs.forEach((i) => (i.disabled = true));
    $("#revert").disabled = true;
    $("#question").disabled = true;
    try {
      setDirty(false);
      await api("save", { changes: changes(), preview }, p);
      await refresh(p.name, "design", true);
      toast("Revision saved and validated.");
    } catch (err) {
      setDirty(true);
      throw err;
    } finally {
      inputs.forEach((i) => (i.disabled = false));
      if (ticket === getGeneration()) {
        $("#revert").disabled = !Object.keys(changes()).length;
        $("#question").disabled = false;
      }
    }
  });
  $("#save").disabled = $("#revert").disabled = true;

  const chat = (conversations[p.name + p.revision + p.digest] ??= []);
  const thread = () => {
    const node = $("#thread");
    if (!node) return;
    node.innerHTML = renderThreadHtml(
      chat,
      `<p>Ask about this build or try <b>${fields.length ? "set " + esc(fields.find(([k]) => k.includes("width"))?.[0] || fields[0][0]) + " to …" : "help"}</b></p>`,
      db,
    );
    bindThreadActions(node, chat, { go: ctx.go, refresh });
    node.scrollTop = node.scrollHeight;
  };
  bindAgentControls("design", {
    db,
    go: ctx.go,
    onClear: () => {
      chat.length = 0;
      thread();
    },
  });
  thread();

  const setScope=(id)=>{
    scope=id;
    $("#pieceScope").hidden=!id;
    $("#pieceScope span").textContent=id ? "Change · "+id+" · saved source" : "";
    $("#question").placeholder=id ? "Try “set width to …” or “set origin x to …”" : "Ask about dimensions or preview a change…";
    $("#question").value="";
  };
  $("#pieceScope button").onclick=()=>setScope(null);
  if (!plan) {
    inspector=bindInspector($(".partInspect"),{
      inspection, getUnits,
      select:i=>viewer?.act("select",i),
      build:id=>ctx.go("packet",p.name,null,{selection:{id,digest:p.digest}}),
      change(id){
        setScope(id);
        $("#question").focus();
      },
      ask(name, text){
        setScope(null);
        $("#question").value=("About "+name+" · "+text+"\n").slice(0,800);
        $("#question").focus();
      }
    });
    views.push(inspector);
  }
  async function previewJoinery(plan) {
    const busy = () => sourceLoading || isSourceDirty() || scope ||
      readInputs().invalid.length || Object.keys(changes()).length ||
      (sourceLoaded && (sourceEditor.readOnly || sourcePreviewBtn.disabled));
    const conflict = "Keep your pending edits. Finish them and select Whole project to preview joinery.";
    if (busy()) return toast(conflict);
    try {
      const r = await api("project-source", { action: "joinery", plan }, p);
      if (ticket !== getGeneration()) return;
      if (busy()) return toast(conflict);
      loadedSource = r.original.replace(/\r\n?/g, "\n");
      sourceLoaded = true;
      sourceDrawer.open = true;
      sourceEditor.value = r.text;
      sourceEditor.dispatchEvent(new Event("input"));
      sourceDrawer.scrollIntoView({ block: "nearest" });
      await sourcePreviewBtn.onclick();
      if (ticket === getGeneration() && sourcePreview && sourceEditor.value === sourcePreviewText)
        setSourceStatus(r.summary + " · Preview ready · Unsaved", "good");
    } catch (e) {
      if (ticket === getGeneration() && !isAbortError(e)) toast("Joinery preview failed. " + e.message);
    }
  }
  const runDesignAsk = (message, selectedPiece) =>
    submitAgent({
      p,
      selectedPiece,
      chat,
      inputEl: $("#question"),
      submitBtn: $("#ask button"),
      providerEl: $("#designProvider"),
      modelEl: $("#designModel"),
      ollamaEl: $("#designOllama"),
      reviewEl: $("#designReview"),
      message: selectedPiece && $("#designProvider").value !== "offline"
        ? ("Change only the selected part " + selectedPiece + " (source axes X width, Y depth, Z height).\n" + message).slice(0,2000)
        : message,
      renderThread: thread,
      onJoinery: selectedPiece ? null : previewJoinery,
      onChanges: (changesMap) => {
        if (selectedPiece && (scope !== selectedPiece ||
            Object.keys(changesMap).some(k => k.split(".")[1] !== selectedPiece))) {
          toast("Selection changed. No edits applied.");
          return;
        }
        const matched = inputs.some((i) =>
          Object.hasOwn(changesMap, i.dataset.key),
        );
        if (matched) {
          recordDiscreteEdit(() => {
            for (const i of inputs) {
              if (Object.hasOwn(changesMap, i.dataset.key)) {
                i.value = String(changesMap[i.dataset.key]);
              }
            }
          });
        }
      },
      ticket,
      getGeneration,
      activeSkills: activeSkills(),
      db,
    });

  $("#ask").onsubmit = task(async (e) => {
    e.preventDefault();
    await runDesignAsk($("#question").value,scope);
  });
  all("#designChips [data-chip]").forEach((el) => {
    el.onclick = task(() => runDesignAsk(el.dataset.chip));
  });

  try {
    await original(seq);
  } catch (e) {
    if (!isAbortError(e) && ticket === getGeneration() && $("#object")) {
      $("#object").textContent = e.message || "Could not load 3D view.";
      throw e;
    }
  }
}
