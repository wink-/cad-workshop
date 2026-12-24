// Zen Designer Stage 1: interactive 3D/photoreal concept chat & visual intake.

import { api, geo, isAbortError } from "../api.js";
import { getRoleConfig } from "../agent.js";
import { getSetting, onSettingsChange } from "../settings.js";
import { showMesh } from "../shared.js";
import { mountTry } from "../inspection.js";
import { pollTurn } from "../turns.js";
import {
  $,
  all,
  click,
  cloneJson,
  esc,
  fmtLen,
  getUnits,
  icon,
  label,
  toast,
} from "../ui.js";
import { openMotion } from "./motion.js";
import { bindParts, cutSize, partsHtml, purchaseHtml, refreshCutUnits } from "./zen-parts.js";
import { openCalibrationDialog } from "./zen-calibration.js";
import { openZenEngineDialog } from "./zen-engine-dialog.js";
import {
  createIntakeController,
  renderIntakeBarHtml,
  renderIntakeInsightsHtml,
} from "./zen-intake.js";
import {
  activeDomainOf,
  applySwatchColors,
  captureCanvasPng,
  captureSnapshot,
  cleanConceptsForPromote,
  cloneConceptList,
  cloneSpec,
  copyStateForPromotedProject,
  DEFAULT_FINISHES,
  DOMAIN_LABELS,
  engineDisplayName,
  enginePillLabel,
  formatDimInputVal,
  formatFileSize,
  formatRichText,
  formatSummaryDims,
  formatToteSummary,
  getSessionState,
  hasPhotorealProvider,
  isPhotorealChatActive,
  isPhotorealConcept,
  lookupSingleFinish,
  normalizeFinishes,
  parseDimInputToMm,
  pushUndoSnapshot,
  renderSwatchDotsHtml,
  resetBusyFlags,
  resolveFinishInfo,
  restoreSnapshot,
  safeImageUrl,
  sessionCache,
  sessionKeyFor,
  setCachedCatalog,
  setPromotedHandOff,
  shrinkDataUrlForUpload,
  STARTER_CHIPS,
  syncZenRolesFromPrefs,
  visibleLiveText,
  zenIcon,
} from "./zen-state.js";

function promptDimensions(readings) {
  if (!readings?.length) return "";
  const specified = readings.filter((d) => d.specified);
  const assumed = readings.filter((d) => !d.specified);
  const group = (title, items) => items.length ? `
    <strong>${title}</strong>
    <dl>${items.map((d) => `<dt>${esc(d.label)}</dt><dd>${esc(d.display)}</dd>`).join("")}</dl>` : "";
  return `<details class="zenTomlDetails zenPromptDims">
    <summary>Dimensions · ${specified.length} specified, ${assumed.length} assumed</summary>
    ${group("From your prompt", specified)}
    ${group("Assumptions to check", assumed)}
  </details>`;
}

function woodCuts(cuts, units) {
  if (!cuts?.rows?.length || cuts.contacts == null) return "";
  const n = cuts.rows.reduce((sum, row) => sum + row.qty, 0);
  const rows = cuts.rows.map((row) => {
    return `<dt>${esc(row.qty)} × ${esc(label(row.role))}</dt><dd>${cutSize(row.size_mm, units)}<br>${esc(row.material)}</dd>`;
  }).join("");
  return `<details class="zenTomlDetails zenPromptDims zenWoodCuts">
    <summary>Cut list · ${esc(n)} ${n === 1 ? "piece" : "pieces"}</summary>
    ${purchaseHtml(cuts, units)}
    <dl>${rows}</dl>
    ${cuts.hardware?.length ? "<strong>Hardware</strong><dl>" + cuts.hardware.map(r =>
      `<dt>${esc(r.qty)} × ${esc(label(r.role))}</dt><dd>${r.length_mm ? cutSize([r.length_mm], units) :
        (r.basis ? "Length to confirm" : "")}${r.basis === "proposed" ? " · Proposed" : ""}</dd>`).join("") + "</dl>" : ""}
    <small>${cuts.compared ? "Sizes and counts match the transcribed cut list. " : ""}${esc(cuts.contacts)} face contacts. Verify joints and actual stock.</small>
  </details>`;
}

export async function renderDesignStage(p, ticket, ctx) {
  const { screen, views, getGeneration, removeView, setCurrentProject, setZenStage, go } = ctx;
  const key = sessionKeyFor(p);
  const state = getSessionState(key, Boolean(ctx.db?.demo));
  resetBusyFlags(state);
  let units = getUnits(p?.units || ctx.db?.units);
  let viewer = null;
  let motion, pending, follow=false, progress=[];
  views.push({ dispose(){motion?.dispose()} });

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

  const intakeCtrl = createIntakeController({
    state, screen, ticket, getGeneration,
    paintShell: () => paintShell(),
    projectName: p?.name || "",
    getUnits: () => units,
  });
  const {
    stagedViews, setViews, stageFiles, pasteReferences,
    wireDropZone, runIntake, runBuildFromPhotoreal, openReferenceViewsDialog,
  } = intakeCtrl;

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

  const paintShell = () => {
    const prevInput = $("#zenChatInput", screen);
    const draftText = prevInput ? prevInput.value : "";
    const hadInputFocus = Boolean(prevInput && document.activeElement === prevInput);
    const activeDomain = activeDomainOf(state, p);
    const packet = state.spec?.wood_packet;
    const projectChatOnly = !state.busy && ((state.projectChatOnly && !state.spec) || (packet && p?.digest));
    const finishes = state.finishes || DEFAULT_FINISHES;
    const defaultFinishId = getSetting("designer.default_finish", "natural-birch");
    const explicitFinish = resolveFinishInfo(state.spec, finishes);
    const finishInfo = packet ? null :
      explicitFinish ||
      (activeDomain === "wood"
        ? lookupSingleFinish(defaultFinishId, "", finishes)
        : null);
    const dimsText = formatSummaryDims(state.spec, state.previewMetrics, p, units);
    const toteText = packet ? `${packet.pieces.length} pieces · ${[...new Set(packet.cuts.map(c => c[3]))].join(" + ")}`
      : state.spec?.case_doors != null ? "" : formatToteSummary(state.spec, state.previewMetrics);
    const activeConcept =
      state.concepts.find((c) => c.id === state.activeConceptId) ||
      state.concepts[state.concepts.length - 1] ||
      null;
    const activePhotorealConcept = isPhotorealConcept(activeConcept)
      ? activeConcept
      : [...state.concepts].reverse().find(isPhotorealConcept) || null;
    const shown=pending?.meshes || state.previewMeshes;
    const study=shown?.[0]?.draftStudy;
    const version=state.concepts.findIndex(c=>c.id===study?.id);
    const draftTitle=pending?.title || state.spec?.title || "Local draft";
    const steps=study?.groups || [];
    const log=state.busy?progress:study?.activity||[];
    const activeImage = activePhotorealConcept
      ? safeImageUrl(activePhotorealConcept.image_data_url)
      : "";
    const canPhotorealView = Boolean(activeImage);
    const showPhotoreal = state.viewMode === "photoreal" && canPhotorealView;
    const cuts = !showPhotoreal && !state.busy && shown?.length && !shown[0].cartLayouts
      ? state.previewMetrics?.wood_cuts : null;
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

    const intakeBarHtml = renderIntakeBarHtml({
      state, att, viewsToBuild, multi, units, configuredVision, visionLabel, newProject: !p?.name,
    });
    const { safeRefUrl, html: intakeInsightsHtml } = renderIntakeInsightsHtml({
      state, activeDomain, units,
    });

    screen.innerHTML = `<div class="zenWorkspace zenDesignMode" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-design">
      <div class="zenDesignGrid">
        <section class="zenStageCard" aria-label="Visual preview">
          <div class="zenViewportWrap" id="zenViewportWrap">
            <div class="zenViewportTopBar">
              <div class="zenSummaryPill" id="zenSummaryPill">
                <span class="zenPillTitle">${esc(state.customName || p?.title || (p?.name ? label(p.name) : draftTitle))}</span>
                ${study||state.busy?`<span class="zenDomainTag">Draft v${version<0?state.concepts.length+1:version+1} · Still a sketch</span>`:""}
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
                  photorealReady && canPromote
                    ? `<button type="button" id="zenRenderRealisticBtn" class="zenRenderBtn" title="${esc(photoBtnTitle)}" ${state.busy ? "disabled" : ""}>${icon("assistant")}<span>${esc(renderBtnText)}</span></button>`
                    : ""
                }
              </div>
            </div>

            <div class="zenCanvasHost" id="zenCanvasHost">
              ${
                showPhotoreal
                  ? `<img class="zenPhotorealImg" src="${esc(activeImage)}" alt="Photorealistic studio concept render">`
                  : shown?.length
                    ? `<canvas id="zenCanvas" aria-label="Interactive 3D concept model. Drag to rotate, scroll to zoom."></canvas>`
                    : `<div class="zenCanvasEmpty">
                        ${icon("design")}
                        <h2>${state.busy?"Preparing the model…":"Drop anything or describe your build"}</h2>
                        <p>${state.busy?"Waiting for generated geometry.":"Drop photos, drawings, PDFs or a .wood.json layout here. You can also paste an image."}</p>
                      </div>`
              }
              <output id="draftAction" hidden></output>
            </div>

            ${
              !showPhotoreal && shown?.length
                ? (() => {
                    const isStudio = state.renderMode === "studio";
                    return `<div class="zenCanvasCamBar" role="group" aria-label="Camera shortcuts">
                    <button type="button" id="zenRenderTech" aria-pressed="${!isStudio}">Technical</button>
                    <button type="button" id="zenRenderStudio" aria-pressed="${isStudio}">Studio</button>
                    <button type="button" data-zen-cam="hero"${isStudio ? "" : " hidden"}>Hero</button>
                    <button type="button" data-zen-cam="iso">Iso</button>
                    <button type="button" data-zen-cam="front">Front</button>
                    <button type="button" data-zen-cam="top">Top</button>
                    <button type="button" data-zen-cam="reset">Reset</button>
                    <button type="button" id="zenExportPng"${isStudio ? "" : " hidden"}>PNG 1080p</button>
                  </div>`;
                  })()
                : ""
            }
          </div>

          <div class="cartHost" id="zenCartMotion"></div>
          ${!showPhotoreal && (study||state.busy)?`<section class="draftActivity">
          <div class="row"><strong>${esc(draftTitle)}</strong>
          <span class="minor">${study?"Unsaved preview":"Interpreting request"}</span>
          ${steps.length?`<select id="draftGroup" aria-label="Inspect draft stage"><option value="">Review draft stages</option>${steps.map((s,i)=>`<option value="${i}">${esc(s.title)}</option>`).join("")}</select>
          <button type="button" id="followDraft" aria-pressed="${follow}">${follow?"Stop following":"Follow stages"}</button>`:""}
          <details><summary>Activity</summary><ol id="draftEvents">${log.map(e=>`<li>${esc(e.text)}</li>`).join("")}</ol></details>
          </div><div id="draftTry"></div></section>`:""}
          ${intakeInsightsHtml}

          ${
            state.concepts.length
              ? `<div class="zenConceptStripWrap">
                  <div class="zenConceptStripHead">
                    <span>Concept history</span>
                    <small>${state.concepts.length} ${state.concepts.length === 1 ? "version" : "versions"}</small>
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
              !hasMessages && !projectChatOnly
                ? `<p>Give the width × depth × height and units. Include stock, hardware or clearances that matter.</p>`
                : ""
            }
          </div>

          ${cuts?.rows?.length ? `
            <div class="zenViewSwitch zenPartsSwitch" role="group" aria-label="Design details">
              <button type="button" data-wood-tab="chat" aria-pressed="true">Chat</button>
              <button type="button" data-wood-tab="parts" aria-pressed="false">Parts · ${esc(state.previewMetrics.pieces)}</button>
            </div>
            ${partsHtml(cuts, units, state.spec)}` : ""}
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
                          ${promptDimensions(msg.readings)}
                          ${woodCuts(msg.woodCuts, units)}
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
                : projectChatOnly
                ? `<div class="zenThreadEmpty"><p>This project has a checked model but does not fit the Designer draft format. Use Design for project questions and edits, or Build for individual pieces.</p></div>`
                : `<div class="zenThreadEmpty">
                    <p>${p?.name ? "Describe a change to this design." : "Try a starting design or attach a reference."}</p>
                    <div class="zenStarterChips" aria-label="Starter ideas">
                      ${(p?.name ? [] : STARTER_CHIPS).map(
                        (chip) =>
                          `<button type="button" class="zenChip" data-zen-chip="${esc(chip)}" ${state.busy ? "disabled" : ""}>${esc(chip)}</button>`,
                      ).join("")}
                    </div>
                  </div>`
            }
          </div>

          ${projectChatOnly ? `<div class="zenComposer">
            <button type="button" class="zenPrimaryCta" id="zenProjectChat">Open Design chat</button>
          </div>` : `<form id="zenChatForm" class="zenComposer">
            ${intakeBarHtml}
            <input type="file" multiple id="zenFileInput" class="visually-hidden" accept="image/png,image/jpeg,image/webp,application/pdf,image/svg+xml,.png,.jpg,.jpeg,.webp,.pdf,.svg,.json">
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
          </form>`}

          <div class="zenStageFooter">
            ${!p?.name ? `<input id="zenProjectName" type="text" class="zenProjectNameInput" maxlength="64" placeholder="Project name (optional)" aria-label="Optional project name" value="${esc(state.customName || "")}">` : ""}
            ${study && !showPhotoreal && !(packet && p?.digest)?`<button type="button" id="zenBuildPacket" ${!canPromote||state.busy?"disabled":""}>Save &amp; build packet</button>`:""}
            <button type="button" id="zenPromoteBtn" class="zenPrimaryCta" ${!canPromote || state.busy ? "disabled" : ""}>Form · Fit · Function →</button>
          </div>
        </section>
      </div>
    </div>`;

    applySwatchColors(screen);

    click("#zenProjectChat", async () => {
      await go("design", p.name);
      const question = $("#question", screen);
      if (question && !question.value && draftText) question.value = draftText;
      question?.focus();
    }, screen);
    const restoredInput = $("#zenChatInput", screen);
    if (restoredInput) {
      if (draftText && !restoredInput.value) restoredInput.value = draftText;
      if (hadInputFocus) restoredInput.focus();
    }
    const nameInput = $("#zenProjectName", screen);
    if (nameInput) {
      nameInput.oninput = () => {
        state.customName = nameInput.value;
      };
    }

    const threadEl = $("#zenThread", screen);
    if (threadEl) threadEl.scrollTop = threadEl.scrollHeight;

    const mount3d = () => {
      motion?.dispose();
      motion=null;
      viewer?.dispose?.();
      if (viewer) removeView(viewer);
      viewer = null;
      const canvas = $("#zenCanvas", screen);
      if (canvas && shown?.length && !showPhotoreal) {
        const renderMode = state.renderMode === "studio" ? "studio" : "technical";
        const bodies=shown.map(b=>({...b}));
        let parts;
        viewer = showMesh(canvas, bodies, activeDomain || "wood", true, views, {
          onSelect: (info) => parts?.selectPart(info),
          motionHost: $("#zenCartMotion", screen),
          units,
          zen: true,
          renderMode,
          appearance: state.spec?.appearance || null,
          preserveDrawingBuffer: true,
        });
        if (viewer) {
          if (cuts?.rows?.length) parts = bindParts(screen, cuts, bodies, viewer, renderMode === "studio", state.spec);
          if (renderMode !== "studio") {
            viewer.act?.("edges", Boolean(getSetting("viewer.show_edges", true)));
          }
          viewer.act?.("keepouts", Boolean(getSetting("viewer.show_keepouts", true)));
          viewer.act?.("hardware", Boolean(getSetting("viewer.show_hardware", true)));
          const defCam = getSetting("viewer.default_camera", renderMode === "studio" ? "hero" : "iso");
          if (defCam && defCam !== (renderMode === "studio" ? "hero" : "iso")) viewer.act?.(defCam);
          if(study && $("#draftTry") && !bodies[0].cartLayouts){
            motion=mountTry($("#draftTry"),bodies,study.scenarios,viewer,()=>units);
            const group=$("#draftGroup"), btn=$("#followDraft");
            if(group){
              const focus=()=>{
                parts?.reset();
                const step=steps[group.value];
                const marker=$("#draftAction");
                marker.hidden=!step;
                marker.textContent=step?"Inspect · "+step.title:"";
                bodies.forEach((b,i)=>{
                  b.cartTint=step?.ids.includes(b.id)?[.09,.72,.58]:null;
                  if(renderMode==="studio")b.color=b.cartTint||shown[i].color;
                });
                viewer.updatePose();
                if(!follow||!step)return;
                const roles=step.ids.map(id=>study.pieces[id]?.role);
                viewer.act(roles.every(r=>r==="back"||r==="case-back")?"back":
                  roles.some(r=>r==="door"||r==="drawer-front")?"front":roles.includes("top")?"top":"iso");
              };
              group.onchange=focus;
              btn.onclick=()=>{
                follow=!follow;btn.textContent=follow?"Stop following":"Follow stages";
                btn.setAttribute("aria-pressed",String(follow));
                if(follow){if(!group.value)group.value="0";focus()}
                else {group.value="";focus()}
              };
            }
          }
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
    click("#zenRenderTech", () => {
      if (state.renderMode === "technical") return;
      viewer?.dispose?.();
      state.renderMode = "technical";
      paintShell();
    }, screen);
    click("#zenRenderStudio", () => {
      if (state.renderMode === "studio") return;
      viewer?.dispose?.();
      state.renderMode = "studio";
      paintShell();
    }, screen);
    click("#zenExportPng", async () => {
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


    click("#zenEnginePill", () => openZenEngineDialog(state, { go, onApply: paintShell }), screen);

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
      if (res?.no_design) {
        state.messages.push({ role: "assistant", text: res.reply, warnings: res.warnings || [] });
        return;
      }
      if (beforeSnap) pushUndoSnapshot(state, beforeSnap);
      if (res?.spec) state.spec = res.spec;
      if (Array.isArray(res?.preview_meshes) && res.preview_meshes.length) {
        state.previewMeshes = res.preview_meshes;
      }
      if (res?.preview_metrics) state.previewMetrics = res.preview_metrics;

      if (state.intakeMeta && res?.spec) {
        if (res.spec.intake_id && res.spec.intake_id === state.intakeMeta.intake_id) {
          if (Array.isArray(res.dimensions)) {
            state.intakeMeta = {
              ...state.intakeMeta, dimensions: res.dimensions, units: res.spec.units,
              summary: res.reply || state.intakeMeta.summary,
            };
          }
        } else {
          state.intakeMeta = null;
          state.referencePreviewUrl = "";
          state.referenceViews = [];
          state.showReferenceCard = false;
        }
      }
      if (res?.concept) {
        const isPhotoRes =
          safeImageUrl(res.concept.image_data_url) &&
          (effectiveMode === "photoreal" || res.concept.mode === "photoreal");
        const storedConcept = {
          ...res.concept,
          ...(isPhotoRes ? {} : { image_data_url: "" }),
          spec: cloneSpec(state.spec),
          intake_meta: cloneJson(state.intakeMeta, null),
          reference_preview_url: state.referencePreviewUrl || "",
          reference_views: cloneJson(state.referenceViews, []),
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
          (res?.reply && [res.reply,...(res.preview_meshes?.[0]?.draftStudy?.questions||[])].join("\n\n")) ||
          res?.text ||
          res?.content ||
          fallbackText ||
          "Updated design preview.",
        swatch,
        readings: res?.readings,
        woodCuts: res?.preview_metrics?.wood_cuts,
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
      progress=[{text:"Interpret dimensions, generate a preview and check the available build stages."}];
      pending=null;
      state.messages.push({ role: "user", text: trimmed });
      state.busy = true;
      state.liveAsync = true;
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

        const payload = {
          action: "start_prompt",
          message: trimmed,
          ...(p?.name ? { name: p.name } : {}),
          ...(state.spec ? { spec: state.spec } : {}),
          mode: effectiveMode,
          engine: activeEngine,
          ...(activeModel ? { engine_model: activeModel } : {}),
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

        await pollTurn({
          op: "designer",
          turnId,
          abortKeyPrefix: "zen",
          isLive: () => ticket === getGeneration(),
          onActivity: (ev) => {
            if(!ev.result?.draft_id||state.stopRequested)return;
            progress.push({text:ev.text});
            const item=document.createElement("li");
            item.textContent=ev.text;
            $("#draftEvents",screen)?.append(item);
            if(ev.phase==="sketch" && ev.result.meshes?.[0]?.draftStudy){
              pending=ev.result;
              paintShell();
            }
          },
          onDelta: (streamedText) => {
            state.liveStreamText = streamedText;
            updateZenLiveUi();
          },
          onStatus: (statusText) => {
            state.liveStatus = statusText;
            updateZenLiveUi();
          },
          onDone: (evRes, streamedText) => {
            applyDesignerRes(
              evRes.result || {},
              effectiveMode,
              streamedText || state.liveStreamText,
              beforeSnap,
            );
          },
          onCancelled: (evRes, streamedText) => {
            const partial = evRes.result || {};
            const partialText =
              partial.reply ||
              partial.text ||
              partial.content ||
              streamedText ||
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
          },
          onError: (evRes) => {
            const errMsg =
              evRes.error ||
              evRes.result?.error ||
              "Could not update the design.";
            state.messages.push({
              role: "assistant",
              text: errMsg,
            });
            toast(errMsg);
          },
        });
      } catch (err) {
        if (!isAbortError(err)) {
          state.messages.push({
            role: "assistant",
            text: err.message || "Could not update the design.",
          });
          toast(err.message);
        }
      } finally {
        pending=null;
        state.busy = false;
        state.intakeBusy = false;
        state.liveAsync = false;
        state.activeTurnId = null;
        state.stopRequested = false;
        state.liveStatus = "";
        state.liveStreamText = "";
        if (ticket === getGeneration()) {
          paintShell();
          const composer = $("#zenChatInput", screen);
          if (composer && !state.spec && !composer.value) {
            composer.value = trimmed;
          }
          composer?.focus();
        }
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
        // An untouched inch display can be rounded by several microns. Keep
        // the drawing value and evidence when another field is edited.
        const prior = state.intakeMeta?.dimensions?.find(d => d.key === k);
        if (prior && inp.value === inp.defaultValue) {
          if (prior.provenance === "estimated") overrides[k] = prior.value_mm;
        } else {
          const original = state.spec.wood_program ? state.spec[k] : null;
          overrides[k] = original != null && inp.value === formatDimInputVal(original, units)
            ? original : Number(mmVal.toFixed(3));
        }
      }
      if (!Object.keys(overrides).length) {
        toast("No dimensions changed.");
        return;
      }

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
            units: state.spec.units || units,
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
            : [
                ...(state.intakeMeta?.missing_dimensions || [])
                  .filter(item => !nextDims.some(d => d.key === item?.key)),
                ...nextDims.filter(d => d && d.provenance === "estimated"),
              ];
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
          const id = state.previewMeshes[0]?.draftStudy?.id;
          if (id) {
            state.concepts.push({
              id, mode: "3d", label: state.spec.title, image_data_url: "",
              spec: cloneSpec(state.spec), intake_meta: cloneJson(state.intakeMeta, null),
              reference_preview_url: state.referencePreviewUrl || "",
              reference_views: cloneJson(state.referenceViews, []),
              preview_meshes: state.previewMeshes, preview_metrics: state.previewMetrics,
            });
            state.activeConceptId = state.pendingThumbConceptId = id;
          }
        }
        state.messages.push({
          role: "assistant",
          text: res?.summary || "Updated dimensions and rebuilt 3D model.",
          woodCuts: res?.preview_metrics?.wood_cuts,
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
        if (modeVal !== "3d") state.stagedAttachment.woodPacket = false;
        state.stagedAttachment.startModeCustomized = true;
        paintShell();
      };
    });

    const packetEl = $("#zenWoodPacket", screen);
    if (packetEl) packetEl.onchange = () => {
      if (!att || state.busy) return;
      att.woodPacket = packetEl.checked;
      if (att.woodPacket) {
        att.domainOverride = "wood";
        att.startMode = "3d";
        att.startModeCustomized = true;
      }
      paintShell();
    };
    const processingEl = $("#zenVisionChoice", screen);
    if (processingEl) processingEl.onchange = () => {
      if (!att || state.busy) return;
      att.localOnly = processingEl.value === "local";
      if (att.localOnly) {
        att.woodPacket = false;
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
          if (state.stagedAttachment.woodPacket && domainSelEl.value !== "wood") {
            state.stagedAttachment.woodPacket = false;
            paintShell();
          }
        }
      };
    }

    click(
      "#zenCalibrateBtn",
      () => {
        if (!state.busy && state.stagedAttachment) {
          openCalibrationDialog(state.stagedAttachment, { units, onSaved: paintShell });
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

    click("#zenExpandViews", () => openReferenceViewsDialog(safeRefUrl), screen);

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
        if (intakeCtrl.hasPendingReads()) {
          const accepted = await intakeCtrl.waitPendingReads();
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
        state.intakeMeta = cloneJson(concept.intake_meta || null, null);
        state.referencePreviewUrl = concept.reference_preview_url || "";
        state.referenceViews = cloneJson(concept.reference_views || [], []);
        if (!state.intakeMeta) state.showReferenceCard = false;
        state.viewMode = targetViewMode;
        if (targetViewMode === "photoreal") {
          state.visualMode = "photoreal";
        } else if (state.visualMode === "photoreal") {
          state.visualMode = "grounded3d";
        }
        paintShell();
      };
    });

    const promote = async (buildPacket=false) => {
        if(state.busy)return;
        if ((!state.spec || state.spec.wood_packet) && p?.digest) {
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
        const conceptsForPromote = cleanConceptsForPromote(state.concepts);
        for(const b of all("#zenPromoteBtn,#zenBuildPacket",screen))b.disabled=true;
        try {
          const res = await api(
            "designer",
            {
              action: "promote",
              create_only: !p?.name,
              spec: state.spec,
              units: study ? state.spec.units : units,
              ...(state.intakeMeta?.intake_id
                ? { intake_id: state.intakeMeta.intake_id,
                    ...(state.intakeMeta.intake_ids?.length ? {intake_ids: state.intakeMeta.intake_ids} : {}) }
                : {}),
              ...(p?.name
                ? { name: p.name }
                : (() => {
                    const slug = String(state.customName || "")
                      .trim()
                      .toLowerCase()
                      .replace(/[^a-z0-9]+/g, "-")
                      .replace(/^-+|-+$/g, "")
                      .slice(0, 64);
                    return slug ? { name: slug } : {};
                  })()),
              ...(conceptsForPromote.length ? { concepts: conceptsForPromote } : {}),
            },
            p?.digest ? p : null,
            { abortKey: "zen:promote" },
          );
          if (ticket !== getGeneration()) return;
          if (res?.project) {
            if(buildPacket){
              if(statusEl)statusEl.textContent="Saved and checked · planning stock and verifying the cut schedule…";
              try {
                await api("cut",{},res.project);
              }catch(e){
                if(isAbortError(e))return;
                toast("CAD saved. Stock planning failed · "+e.message);
              }
              if(ticket!==getGeneration())return;
            }
            const nextKey = sessionKeyFor(res.project);
            if (nextKey !== key) {
              const targetState = getSessionState(nextKey, Boolean(state.demo));
              copyStateForPromotedProject(state, targetState);
              if (key === "__new__") {
                sessionCache.delete("__new__");
              }
            }
            setPromotedHandOff({
              name: res.project.name,
              mesh: res.mesh || null,
              fff: res.fff || null,
            });
            resetBusyFlags(state);
            setCurrentProject(res.project, { refreshNav: false });
            if(buildPacket){
              await ctx.refresh(res.project.name,"packet",true);
              return;
            }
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
      };
    click("#zenPromoteBtn",()=>promote(),screen);
    click("#zenBuildPacket",()=>promote(true),screen);
  };

  paintShell();

  const onUnitsChange = (e) => {
    const prevUnits = units;
    const next = e?.detail?.units === "in" ? "in" : "mm";
    units = next;
    motion?.refresh();
    viewer?.act?.("units", units);
    const dimsEl = $("#zenPillDims", screen);
    if (dimsEl) {
      const dimsText = formatSummaryDims(state.spec, state.previewMetrics, p, units);
      if (dimsText) dimsEl.textContent = dimsText;
    }
    if (prevUnits !== units) {
      refreshCutUnits(screen, units);
      for (const inp of all("#zenConfirmDims .zenDimInput[data-dim-key]", screen)) {
        const exact = state.spec?.[inp.dataset.dimKey];
        const mmVal = exact != null && inp.value === formatDimInputVal(exact, prevUnits)
          ? exact : parseDimInputToMm(inp.value, prevUnits);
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
      performUndo();
    } else if (((k === "z" && e.shiftKey) || k === "y") && state.redoStack.length) {
      e.preventDefault();
      performRedo();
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
        setCachedCatalog({ providers: state.providers, engines: state.engines });
      }
      state.defaultMode = statusRes.default_mode || "auto";
      state.demo = Boolean(statusRes.demo);
      state.finishes = normalizeFinishes(statusRes.finishes);
      state.props = Array.isArray(statusRes.props) ? statusRes.props : [];
      syncZenRolesFromPrefs(state);
      if (firstLoad && sameProject) {
        state.projectChatOnly = Boolean(p?.digest && statusRes.spec === null);
        if (p?.name && statusRes.spec && !state.spec) state.spec = statusRes.spec;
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
          if (!state.originalProjectMeshes) {
            state.originalProjectMeshes = statusRes.preview_meshes;
            state.originalProjectSpec = cloneSpec(state.spec);
          }
          if (!state.previewMeshes?.length) {
            state.previewMeshes = statusRes.preview_meshes;
          }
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
