// Zen Designer Stage 1: interactive 3D/photoreal concept chat & visual intake.

import { api, geo, isAbortError } from "../api.js";
import { getRoleConfig } from "../agent.js";
import { getSetting, onSettingsChange } from "../settings.js";
import { showMesh } from "../shared.js";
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
  openDialog,
  readFileAsDataUrl,
  toast,
} from "../ui.js";
import { openMotion } from "./motion.js";
import { openCalibrationDialog } from "./zen-calibration.js";
import { openZenEngineDialog } from "./zen-engine-dialog.js";
import {
  activeDomainOf,
  applySwatchColors,
  captureCanvasPng,
  captureSnapshot,
  cloneConceptList,
  cloneSpec,
  copyStateForPromotedProject,
  DEFAULT_FINISHES,
  DOMAIN_LABELS,
  DOMAIN_SELECT_OPTIONS,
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
  MAX_INTAKE_FILE_BYTES,
  normalizeFinishes,
  parseDimInputToMm,
  pushUndoSnapshot,
  renderSwatchDotsHtml,
  resetBusyFlags,
  resolveFinishInfo,
  resolveIntakeMime,
  restoreSnapshot,
  safeImageUrl,
  safeReferenceUrl,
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

export async function renderDesignStage(p, ticket, ctx) {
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
      const additions = await Promise.all(batch.map(async (file) => {
        const mimeType = resolveIntakeMime(file);
        if (!mimeType || !file.size) {
          throw Error("Choose a PNG, JPG, WebP, SVG or PDF with content.");
        }
        const dataUrl = await readFileAsDataUrl(file, "Could not read the selected files.");
        return {
          filename: file.name || (mimeType === "application/pdf" ? "reference.pdf" : "pasted-image.png"),
          mimeType,
          dataUrl,
          sizeBytes: file.size,
          isPdf: mimeType === "application/pdf",
          calibration: null,
        };
      }));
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

        await pollTurn({
          op: "designer",
          turnId,
          abortKeyPrefix: "zen",
          isLive: () => ticket === getGeneration(),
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

    const applyIntakeResult = (
      res,
      beforeSnap,
      { conceptIdPrefix, conceptLabel, photoConcept = null, summaryText, includeSwatch = false, intakeMeta },
    ) => {
      pushUndoSnapshot(state, beforeSnap);
      if (res?.spec) state.spec = res.spec;
      if (Array.isArray(res?.preview_meshes) && res.preview_meshes.length) {
        state.previewMeshes = res.preview_meshes;
      }
      if (res?.preview_metrics) state.previewMetrics = res.preview_metrics;
      state.intakeMeta = intakeMeta;

      const meshProps = state.previewMeshes?.length
        ? {
            preview_meshes: state.previewMeshes,
            preview_metrics: state.previewMetrics || null,
          }
        : {};
      if (photoConcept) {
        const stored = {
          ...photoConcept,
          spec: cloneSpec(state.spec),
          ...meshProps,
        };
        state.concepts.push(stored);
        state.activeConceptId = stored.id;
        state.viewMode = "photoreal";
        state.visualMode = "photoreal";
      } else {
        const cadConcept = {
          id: `${conceptIdPrefix}-${Date.now()}`,
          mode: "3d",
          label: conceptLabel,
          image_data_url: "",
          spec: cloneSpec(state.spec),
          ...meshProps,
        };
        state.concepts.push(cadConcept);
        state.activeConceptId = cadConcept.id;
        state.viewMode = "3d";
        if (state.visualMode === "photoreal") state.visualMode = "grounded3d";
        if (state.previewMeshes?.length) {
          state.pendingThumbConceptId = cadConcept.id;
        }
      }

      const swatch = includeSwatch
        ? resolveFinishInfo(state.spec, state.finishes)
        : null;
      state.messages.push({
        role: "assistant",
        text: summaryText,
        ...(includeSwatch ? { swatch } : {}),
        warnings: Array.isArray(res?.warnings) ? res.warnings : [],
      });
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
        const params = {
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
        const res = await api("designer", params, null, { abortKey: "zen:intake" });
        if (ticket !== getGeneration()) return;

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

        const photoUrl = safeImageUrl(res?.photoreal?.image_data_url || "");
        const photoConcept =
          res?.start_mode === "photoreal" && photoUrl
            ? {
                id: `intake-photo-${Date.now()}`,
                mode: "photoreal",
                label: res.photoreal?.caption || att.filename || "Photoreal concept",
                image_data_url: photoUrl,
                provider: res.photoreal?.provider || "",
                model: res.photoreal?.model || "",
              }
            : null;
        applyIntakeResult(res, beforeSnap, {
          conceptIdPrefix: "intake-3d",
          conceptLabel: att.filename || "3D concept",
          photoConcept,
          summaryText:
            res?.summary ||
            `Extracted ${DOMAIN_LABELS[res?.domain] || "design"} concept from ${att.filename}.`,
          includeSwatch: (res?.domain || "wood") === "wood",
          intakeMeta: {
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
          },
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
        resetBusyFlags(state);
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
        const res = await api(
          "designer",
          {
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
          null,
          { abortKey: "zen:build_from_photoreal" },
        );
        if (ticket !== getGeneration()) return;

        applyIntakeResult(res, beforeSnap, {
          conceptIdPrefix: "photoreal-3d",
          conceptLabel: "3D from Photoreal",
          summaryText:
            res?.summary || "Built grounded 3D CAD geometry from photoreal render.",
          intakeMeta: {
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
          },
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
        resetBusyFlags(state);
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
            setPromotedHandOff({
              name: res.project.name,
              mesh: res.mesh || null,
              fff: res.fff || null,
            });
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
