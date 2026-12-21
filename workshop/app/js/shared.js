// Shared station capability state, export bindings, validation, and assembly placement.

import { view } from "../viewer.js";
import { createStudioView, swapCanvas } from "./studio-render.js";
import { cartScene, mountCartMotion } from "./cart-motion.js";
import { api } from "./api.js";
import {
  $,
  all,
  btn,
  click,
  copyBtn,
  details,
  download,
  esc,
  fmtLen,
  icon,
  label,
  tag,
  toast,
} from "./ui.js";

let stationProfile = null;

export const WORKFLOW_LABELS = {
  ready: "Ready",
  adapted: "Adapted",
  optional: "Optional",
  check: "Check",
};

export const HOME_WORKFLOW_IDS = [
  "core_cad",
  "assembly",
  "bim_architecture",
  "simulation",
  "rendering",
  "manufacturing",
  "enclosure_editing",
  "electronics",
  "ai_agent",
];

export function setStationProfile(profile) {
  stationProfile = profile;
}

export function getStationProfile() {
  return stationProfile;
}

export function fallbackStationProfile(db) {
  return {
    station: {},
    summary_text: "Core Python CAD ready",
    workflows: [
      {
        id: "core_cad",
        title: "Core CAD",
        status: "ready",
        mode: "Built-in Python CAD",
        summary:
          "Built-in Python CAD environment across STEP, STL, 3MF, DXF, IFC, PDF, and SVG.",
        command: "./cad doctor",
        optional_install: null,
      },
      {
        id: "assembly",
        title: "Assemblies",
        status: "check",
        mode: "Component layouts and native assemblies",
        summary: "Check the SolidCraft CLI before running native assembly studies.",
        command: "./cad stack rollout status --slot assembly --probe",
        optional_install: null,
      },
      {
        id: "bim_architecture",
        title: "BIM & Architecture",
        status: "adapted",
        mode: "Core DXF / PDF / IFC4",
        summary:
          "Core 2D/3D DXF, PDF, and IFC4 outputs work offline without FreeCAD desktop.",
        command: "./cad example architecture",
        optional_install: "./cad apps bim --install",
      },
      {
        id: "simulation",
        title: "Simulation",
        status: "adapted",
        mode: "Core analytical screening",
        summary:
          "Core analytical screening studies run offline without external FEM or CFD solvers.",
        command: "./cad example simulation",
        optional_install: "./cad apps bim --install",
      },
      {
        id: "rendering",
        title: "Rendering",
        status: "ready",
        mode: "Built-in Three.js Studio render & WebGL preview",
        summary:
          "Built-in offline Three.js PBR Studio render and WebGL technical preview work without Blender.",
        command: "./cad app",
        optional_install: "./cad apps render --install",
      },
      {
        id: "manufacturing",
        title: "Manufacturing",
        status: "adapted",
        mode: "Verified STEP / 3MF / DXF / ZIP packages",
        summary:
          "Offline STEP, 3MF, DXF, and manufacturing ZIP packages work without PrusaSlicer.",
        command: "./cad example manufacturing",
        optional_install: "./cad apps print --install",
      },
      {
        id: "enclosure_editing",
        title: "Enclosure Editing",
        status: "adapted",
        mode: "Mesh inspection & STL assemblies",
        summary:
          "Mesh inspection, STL assembly checks, and built-in parametric enclosures.",
        command: "./cad app",
        optional_install: null,
      },
      {
        id: "electronics",
        title: "Electronics & PCB",
        status: "adapted",
        mode: "Core KiCad PCB, IPC-2221 & MNA circuit",
        summary:
          "Offline .kicad_pcb parser, custom enclosures, IPC-2221 trace sizing, and MNA circuit screening work without desktop tools.",
        command: "./cad example electronics",
        optional_install: "./cad apps electronics --install",
      },
      {
        id: "ai_agent",
        title: "AI Agent",
        status: "adapted",
        mode: "Offline commands",
        summary: "Offline deterministic commands are always ready.",
        command: "./cad status",
        optional_install: null,
      },
    ],
    ai: {
      demo: Boolean(db?.demo),
      store_name: "Credential store",
      store_available: false,
      saved_providers: [],
      ollama_installed: false,
      ollama_models: 0,
      codex_installed: false,
    },
    limits: [],
  };
}

export function renderStationRail(db, go) {
  const box = $("#station");
  if (!box || !db) return;
  const summary = stationProfile?.summary_text || "Local session";
  const sub = `Workshop v${db.version} · Fleet`;
  const warn =
    stationProfile?.station &&
    (!stationProfile.station.reference_ok ||
      !stationProfile.station.runtime_ok);
  box.innerHTML = `<button type="button" id="stationBtn" class="stationBtn" title="Inspect station capabilities and hardware in Fleet">
    <span class="dot${warn ? " warn" : ""}"></span>
    <div><strong>${esc(summary)}</strong><small>${esc(sub)}</small></div>
  </button>`;
  const btnEl = $("#stationBtn");
  if (btnEl) btnEl.onclick = () => go("fleet");
}

export function renderCapStrip(db, go) {
  const el = $("#capStrip");
  if (!el) return;
  const profile = stationProfile || fallbackStationProfile(db);
  const byId = new Map((profile.workflows || []).map((w) => [w.id, w]));
  const chips = HOME_WORKFLOW_IDS.map((id) => byId.get(id)).filter(Boolean);
  el.innerHTML = `<div class="row capHead">
    <div><h2>This computer</h2><p class="capSummary">${esc(stationProfile ? profile.summary_text || "Station profile ready" : "Checking station capabilities…")}</p></div>
    <div class="grow"></div>
    ${btn("inspectCapabilities", "Inspect capabilities", "fleet")}
  </div>
  <div class="capGrid">${chips
    .map((wf) => {
      const st = ["ready", "adapted", "optional", "check"].includes(wf.status)
        ? wf.status
        : "adapted";
      return `<div class="capChip status-${st}" data-workflow="${esc(wf.id)}" title="${esc(wf.summary)}${wf.command ? " · " + esc(wf.command) : ""}">
        <div class="row capChipTop"><span class="capTitle">${esc(wf.title)}</span><span class="capBadge status-${st}">${esc(WORKFLOW_LABELS[st] || label(st))}</span></div>
        <small class="capMode">${esc(wf.mode)}</small>
      </div>`;
    })
    .join("")}</div>
  ${profile.limits?.length ? `<details class="capLimits"><summary>${profile.limits.length} station note${profile.limits.length === 1 ? "" : "s"}</summary><ul>${profile.limits.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></details>` : ""}`;
  const inspectBtn = $("#inspectCapabilities");
  if (inspectBtn) inspectBtn.onclick = () => go("fleet");
}

export function renderAdaptBanner(area, db, go) {
  const container = $("#adaptBanner");
  if (!container) return;
  const profile = stationProfile || fallbackStationProfile(db);
  const wf = (profile.workflows || []).find((w) => w.id === area);
  if (!wf) {
    container.innerHTML = "";
    return;
  }
  const st = ["ready", "adapted", "optional", "check"].includes(wf.status)
    ? wf.status
    : "adapted";
  container.innerHTML = `<section class="panel adaptBanner">
    <div class="row">
      <span class="capBadge status-${st}">${esc(WORKFLOW_LABELS[st] || label(st))}</span>
      <strong>${esc(wf.title)} · ${esc(wf.mode)}</strong>
      <div class="grow"></div>
      <button type="button" id="adaptFleetBtn" class="tinyLink">${icon("fleet")}Fleet</button>
    </div>
    <p>${esc(wf.summary)}</p>
    <div class="adaptHints">
      ${wf.command ? `<span class="codeCopyRow">Command: <code>${esc(wf.command)}</code>${copyBtn(wf.command, "Copy", "Copy command")}</span>` : ""}
      ${wf.optional_install ? `<span class="codeCopyRow">Optional upgrade: <code>${esc(wf.optional_install)}</code>${copyBtn(wf.optional_install, "Copy", "Copy install command")}</span>` : ""}
    </div>
  </section>`;
  const btnEl = $("#adaptFleetBtn");
  if (btnEl) btnEl.onclick = () => go("fleet");
}

export { swapCanvas };

export function showMesh(canvas, mesh, kind, interactive, views, opts = {}) {
  if (!canvas || !canvas.isConnected) return null;
  const scene = opts.motionHost && cartScene(mesh);
  const bodies = scene?.bodies || mesh;
  const viewOpts = scene ? { ...opts, fitMotion: true } : opts;
  let viewer = null;
  if (opts.renderMode === "studio") {
    try {
      viewer = createStudioView(canvas, bodies, kind, interactive, viewOpts);
    } catch (err) {
      console.warn("Studio WebGL 2 render unavailable; falling back to technical viewer.", err);
      canvas = swapCanvas(canvas);
      viewer = view(canvas, bodies, kind, interactive, viewOpts);
    }
  } else {
    viewer = view(canvas, bodies, kind, interactive, viewOpts);
  }
  if (scene) {
    const controls = mountCartMotion(
      opts.motionHost, scene, () => viewer.updatePose(),
      (span) => {
        const units = viewer.getState().units;
        return span.map((v) => fmtLen(v, units, { bare: true })).join(" × ") + " " + units;
      },
      canvas.parentElement,
    );
    const { act, dispose } = viewer;
    viewer.previewFinish = (hex) => {
      scene.previewFinish(hex);
      viewer.updatePose();
    };
    viewer.act = (key, val) => {
      const result = act(key, val);
      if (key === "units") controls.refreshUnits();
      if (key === "reset") controls.reset();
      return result;
    };
    viewer.dispose = () => { controls.dispose(); dispose(); };
  }
  if (views) views.push(viewer);
  return viewer;
}

// All print meshes stay in their original print orientations. Only the
// assembled and exploded views apply the source's rigid-body placements.
export function placeParts(p, models, mode) {
  if (typeof mode === "number") return [models[mode]];
  return models.flatMap((body, i) => {
    const part = p.parts[i];
    if (part.role === "coupon" || (mode === "Lids off" && part.role === "lid"))
      return [];
    const translation = part.offset.map(
      (x, j) => x + (mode === "Exploded" ? part.explode[j] : 0),
    );
    const points = body.points.map((point) =>
      part.axes.map(
        (axis, j) => Math.sign(axis) * point[Math.abs(axis) - 1] + translation[j],
      ),
    );
    return [{ ...body, points }];
  });
}

export function downloads(p) {
  return `<div class="exports">${p.files.map((file) => `<button type="button" data-export="${esc(file)}">${icon("download")}${esc(file)}</button>`).join("")}</div>`;
}

export function bindExports(p) {
  all("[data-export]").forEach(
    (el) =>
      (el.onclick = () => {
        const file = el.dataset.export;
        el.disabled = true;
        api(p.kind === "assembly" ? "assembly-file" : "file", { file }, p)
          .then((blob) => download(p.name + "-" + file, blob))
          .catch((e) => toast(e.message))
          .finally(() => {
            if (el.isConnected) el.disabled = false;
          });
      }),
  );
}

export function bindValidation(p, getCurrent) {
  click("#validate", async () => {
    const r = await api("validate", {}, p);
    if (getCurrent() !== p) return;
    toast("Saved revision passed geometry validation.");
    if ($("#validation")) {
      $("#validation").innerHTML =
        tag({ status: "Current" }) +
        " " +
        esc(r.revision) +
        details("Validation evidence", r.checks);
    }
  });
}
