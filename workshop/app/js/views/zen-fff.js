// Zen Designer Stage 2: Form · Fit · Function verification view.

import { api, geo, isAbortError } from "../api.js";
import { getSetting, onSettingsChange } from "../settings.js";
import { showMesh } from "../shared.js";
import { $, all, btn, click, esc, fmtDims, fmtLen, getUnits, icon, label, shortRev, toast } from "../ui.js";
import {
  applySwatchColors,
  cloneSpec,
  DEFAULT_FINISHES,
  DOMAIN_LABELS,
  getPromotedHandOff,
  getSessionState,
  renderMissingProjectCard,
  resolveFinishInfo,
  sessionKeyFor,
} from "./zen-state.js";

export function formatFffValue(item, units) {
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

export async function renderFffStage(p, ticket, ctx) {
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
  const handOff = getPromotedHandOff(p.name);

  let fffData = handOff?.fff || null;
  let baseMeshes = Array.isArray(handOff?.mesh) && handOff.mesh.length ? handOff.mesh : null;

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
    baseMeshes =
      Array.isArray(meshRes) && meshRes.length
        ? meshRes
        : Array.isArray(fffRes?.preview_meshes) && fffRes.preview_meshes.length
          ? fffRes.preview_meshes
          : meshRes;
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
  const initRenderMode = state.renderMode === "studio" ? "studio" : "technical";
  if (!state.fffView || state.fffView.project !== p.name) {
    state.fffView = {
      project: p.name,
      showProps: Boolean(getSetting("designer.show_props", true)),
      showHardware: Boolean(getSetting("viewer.show_hardware", true)),
      measureActive: false,
      cutAxis: -1,
      cutPercent: 50,
      explodePercent: 0,
      renderMode: initRenderMode,
      activeCam: getSetting("viewer.default_camera", initRenderMode === "studio" ? "hero" : "iso"),
    };
  }
  const fffView = state.fffView;
  let showProps = fffView.showProps;
  let showHardware = fffView.showHardware;
  let measureActive = fffView.measureActive;
  let lastMeasurement = null;
  let cutAxis = fffView.cutAxis;
  let cutPercent = fffView.cutPercent;
  let explodePercent = fffView.explodePercent;
  let renderMode = fffView.renderMode === "studio" ? "studio" : "technical";
  let activeCam = fffView.activeCam;
  const syncFffView = () => {
    state.renderMode = renderMode;
    Object.assign(fffView, {
      showProps,
      showHardware,
      measureActive,
      cutAxis,
      cutPercent,
      explodePercent,
      renderMode,
      activeCam,
    });
  };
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
      renderMode,
      appearance: fffData?.appearance || state.spec?.appearance || null,
      preserveDrawingBuffer: true,
      onMeasure: (m) => {
        lastMeasurement = m || null;
        renderMeasureBanner();
      },
    });
    if (viewer) {
      if (renderMode !== "studio") {
        viewer.act("edges", Boolean(getSetting("viewer.show_edges", true)));
      }
      viewer.act(
        "keepouts",
        showProps && Boolean(getSetting("viewer.show_keepouts", true)),
      );
      viewer.act("hardware", showHardware);
      if (renderMode !== "studio") {
        viewer.act("measure", measureActive);
      }
      if (cutAxis >= 0) viewer.act("cut", { axis: cutAxis, percent: cutPercent });
      if (explodePercent > 0) viewer.act("explode", explodePercent);
      const defaultCam = renderMode === "studio" ? "hero" : "iso";
      const targetCam = renderMode !== "studio" && activeCam === "hero" ? "iso" : activeCam;
      if (targetCam && targetCam !== defaultCam) viewer.act(targetCam);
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
    const hasHardwareMeshes = (Array.isArray(baseMeshes) ? baseMeshes : []).some(
      (m) => m?.role === "hardware",
    );
    const isStudio = renderMode === "studio";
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
              <div class="zenToolGroup" role="group" aria-label="Render mode">
                <button type="button" id="zenFffRenderTech" aria-pressed="${!isStudio}">Technical</button>
                <button type="button" id="zenFffRenderStudio" aria-pressed="${isStudio}">Studio</button>
              </div>
              <div class="zenToolGroup" role="group" aria-label="Camera views">
                <button type="button" data-fff-cam="hero" aria-pressed="${activeCam === "hero"}"${isStudio ? "" : " hidden"}>Hero</button>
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
                ${hasHardwareMeshes
                  ? `<button type="button" id="zenFffHardwareBtn" aria-pressed="${showHardware}">Hardware</button>`
                  : ""}
                <button type="button" id="zenFffMeasureBtn" aria-pressed="${measureActive}"${isStudio ? " disabled" : ""}>${icon("ruler")}<span>Measure</span></button>
                <button type="button" id="zenFffExportPng"${isStudio ? "" : " hidden"}>PNG 1080p</button>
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
              <p>Rev ${esc(shortRev(fffData?.revision || p.revision))} · ${hasCarts ? "Checks cover the saved position only. Hardware is illustrative." : "Grounded CAD check"}${fffData?.summary ? ` · ${esc(fffData.summary)}` : ""}</p>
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

    click("#zenFffRenderTech", () => {
      if (renderMode === "technical") return;
      renderMode = "technical";
      if (activeCam === "hero") activeCam = "iso";
      syncFffView();
      paintFff();
    }, screen);

    click("#zenFffRenderStudio", () => {
      if (renderMode === "studio") return;
      renderMode = "studio";
      if (measureActive) {
        measureActive = false;
        lastMeasurement = null;
      }
      if (activeCam === "iso") activeCam = "hero";
      syncFffView();
      paintFff();
    }, screen);

    click("#zenFffExportPng", async () => {
      if (!viewer?.renderStill) return;
      try {
        const res = await viewer.renderStill({ width: 1920, height: 1080, mime: "image/png" });
        const link = document.createElement("a");
        link.href = res.dataUrl;
        link.download = `${p?.name || "concept"}-studio-1080p.png`;
        document.body.append(link);
        link.click();
        link.remove();
        toast(`Exported 1920×1080 PNG (${Math.round(res.renderMs)} ms).`);
      } catch (err) {
        toast(err.message || "Could not export PNG.");
      }
    }, screen);

    all("[data-fff-cam]", screen).forEach((b) => {
      b.onclick = () => {
        activeCam = b.dataset.fffCam;
        syncFffView();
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
        if (renderMode === "studio") return;
        measureActive = !measureActive;
        syncFffView();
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
        syncFffView();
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
      syncFffView();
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
        syncFffView();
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
          if (promptRes?.preview_metrics) state.previewMetrics = promptRes.preview_metrics;
          const promoted = await api(
            "designer",
            {
              action: "promote",
              spec: promptRes?.spec || state.spec || { finish: finishLabel },
              name: p.name,
              units,
            },
            p?.digest ? p : null,
            { abortKey: "zen:promote" },
          );
          if (ticket !== getGeneration()) return;
          if (promoted?.project) {
            p = promoted.project;
            setCurrentProject(promoted.project, { refreshNav: false });
          }
          if (Array.isArray(promoted?.mesh) && promoted.mesh.length) {
            baseMeshes = promoted.mesh;
            state.previewMeshes = promoted.mesh;
            state.originalProjectMeshes = promoted.mesh;
          } else if (promoted?.mesh) {
            baseMeshes = promoted.mesh;
          }
          if (state.spec) {
            state.originalProjectSpec = cloneSpec(state.spec);
          }
          const activeConcept = state.concepts.find((c) => c?.id === state.activeConceptId);
          if (activeConcept && activeConcept.mode !== "photoreal") {
            if (state.spec) activeConcept.spec = cloneSpec(state.spec);
            if (Array.isArray(promoted?.mesh) && promoted.mesh.length) {
              activeConcept.preview_meshes = promoted.mesh;
            }
            if (promptRes?.preview_metrics) {
              activeConcept.preview_metrics = promptRes.preview_metrics;
            }
            activeConcept.image_data_url = "";
            state.pendingThumbConceptId = activeConcept.id;
          }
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
    syncFffView();
    $("#zenFffPropsBtn", screen)?.setAttribute("aria-pressed", String(showProps));
    if (baseMeshes?.[0]?.cartLayouts) {
      viewer?.act("keepouts", showProps && Boolean(getSetting("viewer.show_keepouts", true)));
    } else mountViewer();
  }
  function setHardware(visible) {
    showHardware = visible;
    syncFffView();
    $("#zenFffHardwareBtn", screen)?.setAttribute("aria-pressed", String(showHardware));
    viewer?.act("hardware", showHardware);
  }
  const unsubFffSettings = onSettingsChange(({ changedKeys }) => {
    if (ticket !== getGeneration()) return;
    if (changedKeys.includes("designer.show_props")) {
      setProps(Boolean(getSetting("designer.show_props", true)));
    }
    if (viewer && changedKeys.some((k) => k.startsWith("viewer."))) {
      if (changedKeys.includes("viewer.show_edges") && renderMode !== "studio") {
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
        const nextCam = getSetting("viewer.default_camera", renderMode === "studio" ? "hero" : "iso");
        activeCam = renderMode !== "studio" && nextCam === "hero" ? "iso" : nextCam;
        syncFffView();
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
