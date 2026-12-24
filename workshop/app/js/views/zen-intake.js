// Visual intake staging, drop-zone, markup, reference preview, and API orchestration for Zen Design.

import { getRoleConfig } from "../agent.js";
import { api, isAbortError } from "../api.js";
import { getSetting } from "../settings.js";
import {
  $,
  all,
  cloneJson,
  esc,
  fmtLen,
  icon,
  label,
  openDialog,
  readFileAsDataUrl,
  toast,
} from "../ui.js";
import {
  captureSnapshot,
  cloneSpec,
  DOMAIN_LABELS,
  DOMAIN_SELECT_OPTIONS,
  formatDimInputVal,
  formatFileSize,
  MAX_INTAKE_FILE_BYTES,
  pushUndoSnapshot,
  resetBusyFlags,
  resolveFinishInfo,
  resolveIntakeMime,
  safeImageUrl,
  safeReferenceUrl,
  zenIcon,
} from "./zen-state.js";

export function activeVisionConfig(state) {
  const visionRole = getRoleConfig("design_vision");
  const visionProvider =
    !state.demo && visionRole?.engine ? visionRole.engine : "offline";
  const visionModel =
    visionProvider !== "offline" && visionRole?.model
      ? visionRole.model
      : null;
  return { visionProvider, visionModel };
}

export function createIntakeController({
  state,
  screen,
  ticket,
  getGeneration,
  paintShell,
  projectName,
  getUnits,
}) {
  const stagedViews = () => {
    if (!state.stagedAttachment) return [];
    const { others = [], ...main } = state.stagedAttachment;
    return [main, ...others];
  };

  const setViews = (views) => {
    const prev = state.stagedAttachment;
    state.stagedAttachment = views.length
      ? {
          ...views[0],
          others: views.slice(1),
          startMode: prev?.startMode || getSetting("designer.default_start_mode", "3d"),
          startModeCustomized: prev?.startModeCustomized || false,
          domainOverride: prev?.domainOverride || "auto",
          localOnly: prev?.localOnly || false,
        }
      : null;
    paintShell();
    $("#zenChatInput", screen)?.focus();
  };

  let pendingReads = 0;
  let readQueue = Promise.resolve();

  const stageFiles = (files) => {
    if (state.busy || !files.length) return;
    const batch = Array.from(files);
    pendingReads += 1;
    readQueue = readQueue
      .then(async () => {
        if (ticket !== getGeneration()) return;
        const current = stagedViews();
        if (batch.some((file) => /\.json$/i.test(file.name))) {
          if (batch.length !== 1 || current.length) {
            throw Error("Open one wood layout separately from the photo references.");
          }
          await openWoodLayout(batch[0]);
          // A submit queued during a file read must not turn into an AI request.
          return false;
        }
        if (current.length + batch.length > 12) {
          throw Error("Choose up to 12 references.");
        }
        const total =
          current.reduce((sum, v) => sum + v.sizeBytes, 0) +
          batch.reduce((sum, f) => sum + f.size, 0);
        if (total > MAX_INTAKE_FILE_BYTES) {
          throw Error("Choose up to 12 MiB of references per build.");
        }
        const additions = await Promise.all(
          batch.map(async (file) => {
            const mimeType = resolveIntakeMime(file);
            if (!mimeType || !file.size) {
              throw Error("Choose a PNG, JPG, WebP, SVG or PDF with content.");
            }
            const dataUrl = await readFileAsDataUrl(
              file,
              "Could not read the selected files.",
            );
            return {
              filename:
                file.name ||
                (mimeType === "application/pdf"
                  ? "reference.pdf"
                  : "pasted-image.png"),
              mimeType,
              dataUrl,
              sizeBytes: file.size,
              isPdf: mimeType === "application/pdf",
              calibration: null,
            };
          }),
        );
        if (ticket !== getGeneration() || state.busy) return false;
        setViews([...stagedViews(), ...additions]);
        return true;
      })
      .catch((err) => {
        if (ticket === getGeneration()) toast(err.message);
      })
      .finally(() => {
        pendingReads -= 1;
      });
  };

  const pasteReferences = (event) => {
    if (
      ticket !== getGeneration() ||
      state.busy ||
      event.defaultPrevented ||
      document.querySelector("dialog[open]")
    ) {
      return;
    }
    const board = event.clipboardData;
    const files = board?.files?.length
      ? Array.from(board.files)
      : Array.from(board?.items || [])
          .filter((item) => item.kind === "file")
          .map((item) => item.getAsFile())
          .filter(Boolean);
    if (!files.length) return;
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

  const applyIntakeResult = (
    res,
    beforeSnap,
    {
      conceptIdPrefix,
      conceptLabel,
      photoConcept = null,
      summaryText,
      includeSwatch = false,
      intakeMeta,
    },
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
    const intakeProps = {
      intake_meta: cloneJson(intakeMeta, null),
      reference_preview_url: state.referencePreviewUrl || "",
      reference_views: cloneJson(state.referenceViews, []),
    };
    if (photoConcept) {
      const stored = {
        ...photoConcept,
        spec: cloneSpec(state.spec),
        ...meshProps,
        ...intakeProps,
      };
      state.concepts.push(stored);
      state.activeConceptId = stored.id;
      state.viewMode = "photoreal";
      state.visualMode = "photoreal";
    } else {
      const cadConcept = {
        id: state.previewMeshes?.[0]?.draftStudy?.id || `${conceptIdPrefix}-${Date.now()}`,
        mode: "3d",
        label: conceptLabel,
        image_data_url: "",
        spec: cloneSpec(state.spec),
        ...meshProps,
        ...intakeProps,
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
      text: [summaryText, ...(res?.preview_meshes?.[0]?.draftStudy?.questions || [])].join("\n\n"),
      woodCuts: res?.preview_metrics?.wood_cuts,
      ...(includeSwatch ? { swatch } : {}),
      warnings: Array.isArray(res?.warnings) ? res.warnings : [],
    });
  };

  const openWoodLayout = async (file) => {
    if (file.size > 80 * 1024) throw Error("Choose a layout with up to 64 KiB of wood program data.");
    let data;
    try {
      data = JSON.parse(await file.text());
    } catch {
      throw Error("Choose a wood layout saved as UTF-8 JSON.");
    }
    if (ticket !== getGeneration() || state.busy) return;
    const program = data?.wood_program ?? data;
    if (!Array.isArray(program?.parts) || !["mm", "in"].includes(program.units)) {
      throw Error("A wood program needs units and a list of parts.");
    }
    const spec = { kind: "wood", wood_program: program };
    if (data.wood_program) {
      const keys = ["title", "material", "appearance", "units"];
      if (data.kind !== "wood" || Object.keys(data).some((k) => ![...keys, "kind", "wood_program"].includes(k))) {
        throw Error("Open a saved wood layout or a standalone wood program.");
      }
      for (const k of keys) if (Object.hasOwn(data, k)) spec[k] = data[k];
    }
    const before = captureSnapshot(state);
    state.busy = state.intakeBusy = true;
    state.liveStatus = "Checking the wood layout locally…";
    paintShell();
    try {
      // This route only validates data and generates local geometry. No
      // vision provider, reference upload, or project save is involved.
      const res = await api("designer", { action: "apply_dimensions", spec, overrides: {} },
        null, { abortKey: "zen:apply_dims" });
      if (ticket !== getGeneration()) return;
      if (!res.spec?.wood_program || !res.preview_meshes?.length) throw Error("The layout has no preview.");
      state.referenceViews = [];
      state.referencePreviewUrl = "";
      state.showReferenceCard = false;
      applyIntakeResult(res, before, {
        conceptIdPrefix: "wood",
        conceptLabel: res.spec.title,
        summaryText: "Opened locally · " + res.spec.title + " · " + res.spec.piece_count + " wood pieces.",
        intakeMeta: { domain: "wood", source_kind: "wood_layout", dimensions: res.dimensions, missing_dimensions: [] },
      });
    } finally {
      resetBusyFlags(state);
      if (ticket === getGeneration()) paintShell();
    }
  };

  const runIntake = async (att, promptText = "") => {
    if (!att || state.busy) return;
    const units = getUnits();
    const extras = att.others || [];
    const title = extras.length ? `${extras.length + 1} references` : att.filename;
    const cleanPrompt = String(promptText || "").trim();
    const beforeSnap = captureSnapshot(state);
    const { visionProvider, visionModel } = att.localOnly
      ? { visionProvider: "offline", visionModel: null }
      : activeVisionConfig(state);
    const imgProvider =
      !att.localOnly &&
      !state.demo &&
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
    state.liveStatus = att.woodPacket
      ? "Reading all PDF pages with Codex and checking each cut against the proposed layout…"
      : att.startMode === "photoreal"
        ? `Reading ${title} and rendering photoreal concept…`
        : `Analyzing ${title} for grounded 3D CAD…`;
    paintShell();

    const started = performance.now();
    const progress = state.liveStatus;
    const clock = visionProvider === "offline" ? null : setInterval(() => {
      if (ticket !== getGeneration() || !state.intakeBusy) return;
      const seconds = Math.floor((performance.now() - started) / 1000);
      const elapsed = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
      state.liveStatus = `${progress} ${elapsed} elapsed`;
      const bubble = $("#zenLiveBubbleText", screen);
      if (bubble) bubble.textContent = state.liveStatus;
    }, 1000);

    try {
      const params = {
        action: "intake",
        ...(projectName ? { project: projectName } : {}),
        filename: att.filename,
        mime_type: att.mimeType,
        data_url: att.dataUrl,
        ...(att.woodPacket && !att.localOnly ? { wood_packet: true } : {}),
        ...(extras.length
          ? {
              additional_references: extras.map((item) => ({
                filename: item.filename,
                mime_type: item.mimeType,
                data_url: item.dataUrl,
              })),
            }
          : {}),
        ...(cleanPrompt ? { prompt: cleanPrompt } : {}),
        start_mode:
          !att.localOnly && att.startMode === "photoreal" ? "photoreal" : "3d",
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
        name: `View ${i + 1}${i === 0 ? " · Main" : ""}`,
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
              label:
                res.photoreal?.caption || att.filename || "Photoreal concept",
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
      if (clock !== null) clearInterval(clock);
      resetBusyFlags(state);
      if (ticket === getGeneration()) {
        paintShell();
        $("#zenChatInput", screen)?.focus();
      }
    }
  };

  const runBuildFromPhotoreal = async (photoUrl) => {
    if (!photoUrl || state.busy) return;
    const units = getUnits();
    const beforeSnap = captureSnapshot(state);
    const { visionProvider, visionModel } = activeVisionConfig(state);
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
          res?.summary ||
          "Built grounded 3D CAD geometry from photoreal render.",
        intakeMeta: {
          ...(state.intakeMeta || {}),
          domain:
            res?.domain ||
            state.spec?.domain ||
            state.intakeMeta?.domain ||
            "wood",
          source_kind:
            res?.source_kind || state.intakeMeta?.source_kind || "photoreal",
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
          text:
            err.message || "Could not build 3D model from photoreal view.",
        });
        toast(err.message || "Could not build 3D model from photoreal view.");
      }
    } finally {
      resetBusyFlags(state);
      if (ticket === getGeneration()) paintShell();
    }
  };

  const openReferenceViewsDialog = (safeRefUrl) => {
    const choices = [
      { name: "Overview", url: safeRefUrl },
      ...(state.referenceViews?.length > 1
        ? state.referenceViews.filter((item) => item.url)
        : []),
    ];
    const dialog = openDialog(
      `
        <div class="row"><h1 class="dialogTitle" id="zenReviewViews">Reference images</h1>
          <span class="grow"></span><button type="button" id="zenCloseViews">Close</button></div>
        <div class="zenViewChoices">${choices
          .map(
            (item, i) =>
              `<button type="button" data-ref-view="${i}">${esc(item.name)}</button>`,
          )
          .join("")}</div>
        <img id="zenLargeView" alt="Reference overview">`,
      {
        closedBy: "any",
        labelledBy: "zenReviewViews",
        className: "zenImageReview",
        focusSelector: "#zenCloseViews",
      },
    );
    if (!dialog) return;
    const choose = (index) => {
      const image = $("#zenLargeView", dialog);
      image.src = choices[index].url;
      image.alt = choices[index].name;
      all("[data-ref-view]", dialog).forEach((button, i) => {
        button.setAttribute("aria-pressed", i === index);
        button.onclick = () => choose(i);
      });
    };
    choose(0);
    $("#zenCloseViews", dialog).onclick = () => dialog.close();
  };

  return {
    hasPendingReads: () => pendingReads > 0,
    waitPendingReads: () => readQueue,
    stagedViews,
    setViews,
    stageFiles,
    pasteReferences,
    wireDropZone,
    applyIntakeResult,
    runIntake,
    runBuildFromPhotoreal,
    openReferenceViewsDialog,
  };
}

export function renderIntakeBarHtml({
  state,
  att,
  viewsToBuild,
  multi,
  units,
  configuredVision,
  visionLabel,
  newProject,
}) {
  if (!att) return "";
  return `<div id="zenIntakeBar" class="zenIntakeBar" aria-label="Staged visual attachment">
    ${
      multi
        ? `<div class="zenBatchHeader"><strong>${viewsToBuild.length} references</strong><span>Select the main view</span>
      <button type="button" id="zenIntakeClearBtn" ${state.busy ? "disabled" : ""}>Clear all</button></div>
      <div class="zenReferenceStrip" aria-label="Staged references">
        ${viewsToBuild
          .map(
            (item, i) => `<div class="zenReferenceTile">
          <button type="button" data-primary-view="${i}" aria-label="Use view ${i + 1} as main" aria-pressed="${i === 0}" title="${esc(item.filename)}" ${state.busy ? "disabled" : ""}>
            ${item.isPdf ? '<span class="zenIntakePdfBadge">PDF</span>' : `<img src="${esc(safeImageUrl(item.dataUrl))}" alt="">`}
            <span>${i === 0 ? "Main" : "View " + (i + 1)}</span>
          </button>
          <button type="button" data-remove-view="${i}" aria-label="Remove view ${i + 1}" title="Remove ${esc(item.filename)}" ${state.busy ? "disabled" : ""}>×</button>
        </div>`,
          )
          .join("")}
      </div>
      <small class="zenBatchNote">${esc(att.filename)} · ${att.calibration ? "Calibrated main view" : "Scale applies to the main view"}</small>`
        : `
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
    </div>`
    }
    <div class="zenIntakeControls">
      ${
        configuredVision !== "offline" || att.localOnly
          ? `<label class="zenIntakeDomainWrap">
        <span class="zenIntakeFieldLabel">Vision</span>
        <select id="zenVisionChoice" aria-label="Reference processing" title="${esc(att.localOnly ? "Offline only" : visionLabel)}">
          <option value="settings" ${!att.localOnly ? "selected" : ""}>${esc(visionLabel)}</option>
          <option value="local" ${att.localOnly ? "selected" : ""}>Offline only</option>
        </select>
      </label>`
          : ""
      }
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
            ? newProject && !multi && !att.localOnly && configuredVision === "codex"
              ? `<label class="zenIntakeDomainWrap" title="Send all pages and their text to Codex to model one furniture item from a cut list. Up to 9 pages.">
                  <input type="checkbox" id="zenWoodPacket" ${att.woodPacket ? "checked" : ""} ${state.busy ? "disabled" : ""}>
                  ${att.woodPacket ? "Wood packet · send all pages to Codex" : "Wood packet · all pages"}
                </label>`
              : `<span class="zenIntakePdfHint">PDF · first page${!newProject && configuredVision === "codex" ? " · start a new draft for all pages" : ""}</span>`
            : `<button type="button" id="zenCalibrateBtn" class="zenCalibrateBtn${att.calibration ? " isCalibrated" : ""}" ${state.busy ? "disabled" : ""}>${icon("ruler")}<span>${att.calibration ? "Recalibrate" : "Calibrate scale"}</span></button>`
        }
      </div>
    </div>
  </div>`;
}

export function renderIntakeInsightsHtml({ state, activeDomain, units }) {
  const packet = state.spec?.wood_packet;
  const safeRefUrl = safeReferenceUrl(state.referencePreviewUrl);
  const intakeDims = Array.isArray(state.intakeMeta?.dimensions)
    ? state.intakeMeta.dimensions
    : [];
  const missingDims = Array.isArray(state.intakeMeta?.missing_dimensions)
    ? state.intakeMeta.missing_dimensions
        .map((item) =>
          typeof item === "string" ? item : item?.label || item?.key,
        )
        .filter(Boolean)
    : [];
  if (!safeRefUrl && !state.intakeMeta && !intakeDims.length) {
    return { safeRefUrl, html: "" };
  }
  const measuredCount = intakeDims.filter(
    (d) => d?.provenance === "measured",
  ).length;
  const revisedCount = intakeDims.filter(d => d?.provenance === "revised").length;
  const estimatedCount = Math.max(0, intakeDims.length - measuredCount - revisedCount);
  const html = `<div class="zenIntakeInsights" id="zenIntakeInsights">
    <div class="zenRefBar">
      <div class="zenRefMeta">
        <span class="zenDomainTag">${esc(DOMAIN_LABELS[activeDomain] || label(activeDomain))}</span>
        ${
          state.intakeMeta?.source_kind
            ? `<span class="zenSourceBadge">${esc(label(state.intakeMeta.source_kind))}</span>`
            : ""
        }
        ${
          missingDims.length && !packet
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
      packet
        ? `<details class="zenPacketReview"><summary>Check ${packet.cuts.length} cut rows · ${packet.pieces.length} pieces · ${packet.pages} PDF pages</summary>
            <p>Quantities are for one item. Dimensions are in ${packet.units === "in" ? "inches" : "millimeters"}. Verify printed callouts, cut-last parts and hardware. Pocket locations use jig defaults. Check the PDF for other drilling and edge details.</p>
            <table><thead><tr><th>Page</th><th>Part</th><th>Qty</th><th>Stock</th><th>Finished size</th><th>Rough length</th></tr></thead>
            <tbody>${packet.cuts.map(([name, page, qty, material, stock, ...size], i) =>
              `<tr><td>${esc(page)}</td><td>${esc(name)}</td><td>${esc(qty)}</td><td>${esc(material)} · ${esc(stock)}</td>
                <td>${esc(size.join(" × "))}</td><td>${esc(packet.rough?.[i] ?? "—")}</td></tr>`).join("")}</tbody></table>
            <strong>Model notes · unverified</strong>
            <ul>${(packet.assumptions || []).map(note => `<li>${esc(note)}</li>`).join("")}</ul>
            <p>Save to edit individual boards or ask about a piece in Build Along. To change the interpretation, attach the PDF again with corrected instructions.</p>
          </details>`
        : intakeDims.length
        ? `<section class="zenConfirmDims" id="zenConfirmDims" aria-label="Confirm dimensions">
            <div class="zenConfirmHead">
              <div class="zenConfirmTitleRow">
                <strong>Confirm dimensions</strong>
                <span class="zenConfirmCounts">${measuredCount} measured · ${estimatedCount} estimated${revisedCount ? ` · ${revisedCount} revised` : ""}</span>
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
                      <span class="zenProvBadge ${isMeasured ? "isMeasured" : "isEstimated"}" title="${esc(evText)}">${isMeasured ? "Measured" : dim?.provenance === "revised" ? "Revised" : "Estimated"}</span>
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
  </div>`;
  return { safeRefUrl, html };
}
