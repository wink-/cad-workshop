// Zen Visual Designer view: 4-stage calm workflow
// (1. Design -> 2. Form · Fit · Function -> 3. Instructions -> 4. Build).

import { api, geo, isAbortError } from "../api.js";
import { showMesh } from "../shared.js";
import {
  $,
  all,
  btn,
  click,
  download,
  esc,
  fmtDims,
  fmtLen,
  getUnits,
  icon,
  label,
  note,
  svgURL,
  toast,
} from "../ui.js";
import { renderPacket } from "./packet.js";

const STARTER_CHIPS = [
  "Shelves for 27-gal black totes with yellow lids",
  "Paint it blue",
  "Make it 4 wide and 2 tall",
  "Add heavy-duty casters",
];

const DEFAULT_FINISHES = [
  { id: "natural-birch", label: "Natural Birch", hex: "#d9be96" },
  { id: "white", label: "White", hex: "#f2f1ed" },
  { id: "slate-blue", label: "Slate Blue", hex: "#4b6b88" },
  { id: "blue", label: "Blue", hex: "#2f5d8a" },
  { id: "navy", label: "Navy", hex: "#1f3a5c" },
  { id: "sage-green", label: "Sage Green", hex: "#6c8474" },
  { id: "matte-black", label: "Matte Black", hex: "#22252a" },
];

const sessionCache = new Map();
let promotedHandOff = null;

function sessionKeyFor(p) {
  return p?.name ? `project:${p.name}` : "__new__";
}

function getSessionState(key) {
  if (!sessionCache.has(key)) {
    sessionCache.set(key, {
      loaded: false,
      providers: [],
      defaultMode: "auto",
      demo: false,
      finishes: DEFAULT_FINISHES,
      props: [],
      spec: null,
      previewMeshes: null,
      previewMetrics: null,
      concepts: [],
      activeConceptId: null,
      viewMode: "3d",
      visualMode: "auto",
      providerId: "",
      messages: [],
      busy: false,
    });
  }
  return sessionCache.get(key);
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
        out.push({ id, label: match?.label || label(id), hex: raw[id] });
      }
    }
    return out.length ? out : DEFAULT_FINISHES;
  }
  if (!Array.isArray(raw) || !raw.length) return DEFAULT_FINISHES;
  return raw.map((item) => {
    if (typeof item === "string") {
      const match = DEFAULT_FINISHES.find(
        (f) => f.id === item.toLowerCase() || f.label.toLowerCase() === item.toLowerCase(),
      );
      return match || { id: item.toLowerCase().replace(/\s+/g, "-"), label: item, hex: "#9aa5a0" };
    }
    const id = String(item.id || item.name || item.label || "").toLowerCase();
    const lbl = String(item.label || item.name || item.id || "Finish");
    const fallback = DEFAULT_FINISHES.find(
      (f) => f.id === id || f.label.toLowerCase() === lbl.toLowerCase(),
    );
    return {
      id: id || lbl.toLowerCase().replace(/\s+/g, "-"),
      label: lbl,
      hex: String(item.hex || item.color || fallback?.hex || "#9aa5a0"),
    };
  });
}

function resolveFinishInfo(spec, finishes = DEFAULT_FINISHES, appearance = null) {
  const app = appearance || spec?.appearance || null;
  const raw =
    app?.frame_color ||
    app?.panel_color ||
    app?.accent_color ||
    app?.color ||
    app?.label ||
    spec?.paint ||
    spec?.color ||
    "";
  const hexExplicit =
    app?.hex || spec?.finish_hex || spec?.color_hex || "";
  if (!raw && !hexExplicit) return null;
  const key = String(raw).trim().toLowerCase();
  const exact = finishes.find(
    (f) => f.id === key || f.label.toLowerCase() === key,
  );
  if (exact) return exact;
  const matched = finishes.find(
    (f) => key && f.label.toLowerCase().includes(key),
  );
  if (matched) return matched;
  if (hexExplicit || raw) {
    return {
      id: key || "custom",
      label: raw ? label(String(raw)) : "Custom finish",
      hex: hexExplicit || (/^#[0-9a-f]{6}$/i.test(key) ? key : "#7d8c86"),
    };
  }
  return null;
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
      return dataUrl;
    }
  } catch {}
  return null;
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
  const { screen, views, getGeneration, removeView, setCurrentProject, setZenStage } = ctx;
  const key = sessionKeyFor(p);
  const state = getSessionState(key);
  let units = getUnits(p?.units || ctx.db?.units);
  let viewer = null;

  const paintShell = () => {
    const prevInput = $("#zenChatInput", screen);
    const draftText = prevInput ? prevInput.value : "";
    const hadInputFocus = Boolean(prevInput && document.activeElement === prevInput);
    const finishes = state.finishes || DEFAULT_FINISHES;
    const finishInfo = resolveFinishInfo(state.spec, finishes);
    const dimsText = formatSummaryDims(state.spec, state.previewMetrics, p, units);
    const toteText = formatToteSummary(state.spec, state.previewMetrics);
    const activeConcept =
      state.concepts.find((c) => c.id === state.activeConceptId) ||
      [...state.concepts].reverse().find((c) => safeImageUrl(c.image_data_url)) ||
      state.concepts[state.concepts.length - 1] ||
      null;
    const activeImage = safeImageUrl(activeConcept?.image_data_url);
    const canPhotorealView = Boolean(activeImage);
    const showPhotoreal = state.viewMode === "photoreal" && canPhotorealView;
    const photorealReady = hasPhotorealProvider(state);
    const canPromote = Boolean(state.spec || p?.digest);

    screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-design">
      <div class="zenDesignGrid">
        <section class="zenStageCard" aria-label="Visual preview">
          <div class="zenViewportWrap">
            <div class="zenSummaryPill" id="zenSummaryPill">
              <span class="zenPillTitle">${esc(p?.title || (p?.name ? label(p.name) : "New concept"))}</span>
              ${dimsText ? `<span class="zenPillMeta" id="zenPillDims">${esc(dimsText)}</span>` : `<span class="zenPillMeta" id="zenPillDims">Describe dimensions or storage</span>`}
              ${toteText ? `<span class="zenPillMeta">${esc(toteText)}</span>` : ""}
              ${
                finishInfo
                  ? `<span class="zenPillFinish"><span class="zenSwatchDot" data-swatch-hex="${esc(finishInfo.hex)}"></span>${esc(finishInfo.label)}</span>`
                  : ""
              }
            </div>

            <div class="zenViewportTopRight">
              <div class="zenViewSwitch" role="group" aria-label="Preview mode">
                <button type="button" id="zenMode3dBtn" aria-pressed="${!showPhotoreal}">3D Studio</button>
                <button type="button" id="zenModePhotoBtn" aria-pressed="${showPhotoreal}" ${canPhotorealView ? "" : "disabled"}>Photoreal</button>
              </div>
              ${
                photorealReady
                  ? `<button type="button" id="zenRenderRealisticBtn" class="zenRenderBtn" ${state.busy ? "disabled" : ""}>${icon("assistant")}<span>Render realistic</span></button>`
                  : ""
              }
            </div>

            <div class="zenCanvasHost" id="zenCanvasHost">
              ${
                showPhotoreal
                  ? `<img class="zenPhotorealImg" src="${esc(activeImage)}" alt="Photorealistic studio concept render">`
                  : state.previewMeshes?.length
                    ? `<canvas id="zenCanvas" aria-label="Interactive 3D concept model. Drag to rotate, scroll to zoom."></canvas>`
                    : `<div class="zenCanvasEmpty">
                        ${icon("design")}
                        <h2>Start with what you need to build</h2>
                        <p>Try a prompt on the right — like 27-gallon tote shelves, a garage workbench, or custom dimensions.</p>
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

          <div class="zenConceptStripWrap">
            <div class="zenConceptStripHead">
              <span>Concept history</span>
              <small>${state.concepts.length} saved</small>
            </div>
            <div class="zenConceptStrip" id="zenConceptStrip" role="list">
              ${
                state.concepts.length
                  ? state.concepts
                      .map((c, idx) => {
                        const imgUrl = safeImageUrl(c.image_data_url);
                        const isActive = c.id === activeConcept?.id;
                        return `<button type="button" role="listitem" class="zenConceptCard ${isActive ? "isActive" : ""}" data-concept-id="${esc(c.id)}">
                          <span class="zenConceptThumb">
                            ${
                              imgUrl
                                ? `<img src="${esc(imgUrl)}" alt="">`
                                : `<span class="zenConceptThumbIcon">${icon("design")}</span>`
                            }
                          </span>
                          <span class="zenConceptMeta">
                            <strong>${esc(c.label || `Concept ${idx + 1}`)}</strong>
                            <small>${esc(c.mode === "photoreal" ? "Photoreal" : "3D Studio")}</small>
                          </span>
                        </button>`;
                      })
                      .join("")
                  : `<p class="zenConceptEmpty">Each prompt saves a visual checkpoint here so you can compare ideas effortlessly.</p>`
              }
            </div>
          </div>
        </section>

        <section class="zenChatCard" aria-label="Design conversation">
          <div class="zenChatHeader">
            <div>
              <h1>Design your build</h1>
              <p>Shape proportions, storage capacity, hardware, and finish in plain words.</p>
            </div>
            <div class="zenVisualModeWrap">
              <label class="visually-hidden" for="zenVisualMode">Visual output mode</label>
              <select id="zenVisualMode" aria-label="Visual mode">
                <option value="auto" ${state.visualMode === "auto" ? "selected" : ""}>Auto</option>
                <option value="3d" ${state.visualMode === "3d" ? "selected" : ""}>3D Studio</option>
                <option value="photoreal" ${state.visualMode === "photoreal" ? "selected" : ""}>Photoreal AI</option>
              </select>
            </div>
          </div>

          <div class="zenStarterChips" aria-label="Starter ideas">
            ${STARTER_CHIPS.map(
              (chip) =>
                `<button type="button" class="zenChip" data-zen-chip="${esc(chip)}" ${state.busy ? "disabled" : ""}>${esc(chip)}</button>`,
            ).join("")}
          </div>

          <div class="zenThread" id="zenThread" aria-live="polite">
            ${
              state.messages.length
                ? state.messages
                    .map((msg) => {
                      const isUser = msg.role === "user";
                      const swatch = msg.swatch;
                      const warns = Array.isArray(msg.warnings) ? msg.warnings : [];
                      return `<article class="zenMsg ${isUser ? "isUser" : "isAssistant"}">
                        <div class="zenMsgBubble">
                          <div class="zenMsgText">${formatRichText(msg.text)}</div>
                          ${
                            swatch
                              ? `<div class="zenMsgSwatch"><span class="zenSwatchDot" data-swatch-hex="${esc(swatch.hex)}"></span><span>${esc(swatch.label)}</span></div>`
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
                    .join("")
                : `<div class="zenThreadEmpty">
                    <p>Tell me what you're making and what it needs to hold or fit. I'll update the 3D model and keep dimensions grounded for shop fabrication.</p>
                  </div>`
            }
          </div>

          <form id="zenChatForm" class="zenComposer">
            <label for="zenChatInput" class="visually-hidden">Describe your design or ask for a change</label>
            <textarea id="zenChatInput" rows="2" maxlength="2000" placeholder="Describe what you want to build or change…" spellcheck="true" ${state.busy ? "disabled" : ""}></textarea>
            <div class="zenComposerActions">
              <span class="zenComposerHint" id="zenComposerStatus" role="status">${state.busy ? "Updating design…" : "Enter to send · Shift+Enter for new line"}</span>
              <button type="submit" id="zenSendBtn" class="zenSendBtn" ${state.busy ? "disabled" : ""}>${icon("send")}<span>Send</span></button>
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
        viewer = showMesh(canvas, state.previewMeshes, p?.kind || "wood", true, views, {
          units,
          zen: true,
          preserveDrawingBuffer: true,
        });
      }
    };
    mount3d();

    all("[data-zen-cam]", screen).forEach((b) => {
      b.onclick = () => viewer?.act?.(b.dataset.zenCam);
    });

    click(
      "#zenMode3dBtn",
      () => {
        state.viewMode = "3d";
        paintShell();
      },
      screen,
    );

    click(
      "#zenModePhotoBtn",
      () => {
        if (!canPhotorealView) return;
        state.viewMode = "photoreal";
        paintShell();
      },
      screen,
    );

    const modeSelect = $("#zenVisualMode", screen);
    if (modeSelect) {
      modeSelect.onchange = () => {
        state.visualMode = modeSelect.value;
      };
    }

    const runPrompt = async (message, modeOverride = null) => {
      const trimmed = String(message || "").trim();
      if (!trimmed || state.busy) return;
      const effectiveMode = modeOverride || state.visualMode || "auto";
      const canvas = $("#zenCanvas", screen);
      const referencePng = captureCanvasPng(canvas, viewer, units);
      const prevConcept = [...state.concepts]
        .reverse()
        .find((c) => safeImageUrl(c.image_data_url));

      state.messages.push({ role: "user", text: trimmed });
      state.busy = true;
      paintShell();

      try {
        const res = await api(
          "designer",
          {
            action: "prompt",
            message: trimmed,
            ...(p?.name ? { name: p.name } : {}),
            ...(state.spec ? { spec: state.spec } : {}),
            mode: effectiveMode,
            ...(state.providerId ? { provider: state.providerId } : {}),
            ...(prevConcept?.image_data_url
              ? { previous_image_data_url: prevConcept.image_data_url }
              : {}),
            ...(referencePng ? { reference_png: referencePng } : {}),
          },
          null,
          { abortKey: "zen:prompt" },
        );
        if (ticket !== getGeneration()) return;

        if (res.spec) state.spec = res.spec;
        if (Array.isArray(res.preview_meshes) && res.preview_meshes.length) {
          state.previewMeshes = res.preview_meshes;
        }
        if (res.preview_metrics) state.previewMetrics = res.preview_metrics;

        if (res.concept) {
          const existsIdx = state.concepts.findIndex((c) => c.id === res.concept.id);
          if (existsIdx >= 0) state.concepts[existsIdx] = res.concept;
          else state.concepts.push(res.concept);
          state.activeConceptId = res.concept.id;
          if (safeImageUrl(res.concept.image_data_url) && (effectiveMode === "photoreal" || res.concept.mode === "photoreal")) {
            state.viewMode = "photoreal";
          } else if (state.previewMeshes?.length) {
            state.viewMode = "3d";
          }
        }

        const swatch = resolveFinishInfo(res.spec || state.spec, state.finishes);
        state.messages.push({
          role: "assistant",
          text: res.reply || "Updated design preview.",
          swatch,
          toml: res.toml_preview || "",
          warnings: res.warnings || [],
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
        if (ticket === getGeneration()) {
          paintShell();
          $("#zenChatInput", screen)?.focus();
        }
      }
    };

    const formEl = $("#zenChatForm", screen);
    const inputEl = $("#zenChatInput", screen);
    if (inputEl && formEl) {
      inputEl.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.shiftKey) {
          if (event.isComposing || event.keyCode === 229) return;
          event.preventDefault();
          formEl.requestSubmit();
        }
      });
      formEl.addEventListener("submit", async (event) => {
        event.preventDefault();
        const text = inputEl.value;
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
      () => runPrompt("Render a photorealistic studio view of this design", "photoreal"),
      screen,
    );

    all("[data-concept-id]", screen).forEach((cardBtn) => {
      cardBtn.onclick = () => {
        const concept = state.concepts.find((c) => c.id === cardBtn.dataset.conceptId);
        if (!concept) return;
        state.activeConceptId = concept.id;
        if (concept.spec) state.spec = concept.spec;
        if (Array.isArray(concept.preview_meshes) && concept.preview_meshes.length) {
          state.previewMeshes = concept.preview_meshes;
        }
        state.viewMode = safeImageUrl(concept.image_data_url) ? "photoreal" : "3d";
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
        try {
          const res = await api(
            "designer",
            {
              action: "promote",
              spec: state.spec,
              ...(p?.name ? { name: p.name } : {}),
              ...(state.concepts.length ? { concepts: state.concepts } : {}),
            },
            null,
            { abortKey: "zen:promote" },
          );
          if (ticket !== getGeneration()) return;
          if (res?.project) {
            const nextKey = sessionKeyFor(res.project);
            if (nextKey !== key) {
              const targetState = getSessionState(nextKey);
              Object.assign(targetState, state, { loaded: true });
            }
            promotedHandOff = {
              name: res.project.name,
              mesh: res.mesh || null,
              fff: res.fff || null,
            };
            setCurrentProject(res.project, { refreshNav: false });
            await setZenStage("fff");
          }
        } finally {
          state.busy = false;
          if (ticket === getGeneration() && statusEl && statusEl.isConnected) {
            statusEl.textContent = "Enter to send · Shift+Enter for new line";
          }
        }
      },
      screen,
    );
  };

  paintShell();

  const onUnitsChange = (e) => {
    const next = e?.detail?.units === "in" ? "in" : "mm";
    if (next === units) return;
    units = next;
    viewer?.act?.("units", units);
    const dimsEl = $("#zenPillDims", screen);
    if (dimsEl) {
      const dimsText = formatSummaryDims(state.spec, state.previewMetrics, p, units);
      if (dimsText) dimsEl.textContent = dimsText;
    }
  };
  window.addEventListener("cad-units-change", onUnitsChange);
  views.push({
    dispose() {
      window.removeEventListener("cad-units-change", onUnitsChange);
    },
  });

  if (!state.loaded) {
    try {
      const [statusRes, meshRes] = await Promise.all([
        api(
          "designer",
          { action: "status", ...(p?.name ? { name: p.name } : {}) },
          null,
          { abortKey: "zen:status" },
        ).catch(() => null),
        p?.digest && !state.previewMeshes?.length
          ? geo(p, false, { abortKey: "zen:mesh" }).catch(() => null)
          : Promise.resolve(null),
      ]);
      if (ticket !== getGeneration()) return;
      state.loaded = true;
      if (statusRes) {
        state.providers = Array.isArray(statusRes.providers) ? statusRes.providers : [];
        state.defaultMode = statusRes.default_mode || "auto";
        state.demo = Boolean(statusRes.demo);
        state.finishes = normalizeFinishes(statusRes.finishes);
        state.props = Array.isArray(statusRes.props) ? statusRes.props : [];
        if (statusRes.spec && !state.spec) state.spec = statusRes.spec;
        if (Array.isArray(statusRes.concepts) && statusRes.concepts.length && !state.concepts.length) {
          state.concepts = statusRes.concepts;
          state.activeConceptId = statusRes.concepts[statusRes.concepts.length - 1]?.id || null;
        }
        if (Array.isArray(statusRes.preview_meshes) && statusRes.preview_meshes.length) {
          state.previewMeshes = statusRes.preview_meshes;
        }
      }
      if (Array.isArray(meshRes) && meshRes.length && !state.previewMeshes?.length) {
        state.previewMeshes = meshRes;
      }
      paintShell();
    } catch (err) {
      if (!isAbortError(err) && ticket === getGeneration()) toast(err.message);
    }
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
  let showProps = true;
  let measureActive = false;
  let lastMeasurement = null;
  let cutAxis = -1;
  let cutPercent = 50;
  let explodePercent = 0;
  let activeCam = "iso";
  let swatchBusy = false;

  const finishes = state.finishes || DEFAULT_FINISHES;

  const activeFinish = () =>
    resolveFinishInfo(state.spec, finishes, fffData?.appearance);

  const visibleMeshes = () => {
    const list = Array.isArray(baseMeshes) ? baseMeshes : [];
    if (showProps) return list;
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
                      return `<li><span>${esc(row.text)}</span></li>`;
                    }
                    return `<li>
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
      units,
      zen: true,
      preserveDrawingBuffer: true,
      onMeasure: (m) => {
        lastMeasurement = m || null;
        renderMeasureBanner();
      },
    });
    if (viewer) {
      viewer.act("keepouts", showProps);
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
                <button type="button" id="zenFffPropsBtn" aria-pressed="${showProps}">Props</button>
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

            <div class="zenSwatchStrip" aria-label="Finish and paint options">
              <span class="zenSwatchHeading">Finish</span>
              <div class="zenSwatchList">
                ${finishes
                  .map((fin) => {
                    const selected =
                      curFinish &&
                      (curFinish.id === fin.id ||
                        curFinish.label.toLowerCase() === fin.label.toLowerCase());
                    return `<button type="button" class="zenSwatchBtn" data-finish-id="${esc(fin.id)}" data-finish-label="${esc(fin.label)}" aria-pressed="${Boolean(selected)}" ${swatchBusy ? "disabled" : ""}>
                      <span class="zenSwatchDot" data-swatch-hex="${esc(fin.hex)}"></span>
                      <span>${esc(fin.label)}</span>
                    </button>`;
                  })
                  .join("")}
              </div>
            </div>
          </div>
        </section>

        <section class="zenFffCardsCol">
          <header class="zenFffHeader">
            <div>
              <h1>${esc(p.title || label(p.name))}</h1>
              <p>Rev ${esc((fffData?.revision || p.revision || "").slice(0, 8))} · Grounded CAD check</p>
            </div>
            <span class="zenVerifyBadge ${overallBadge.cls}">${fffData?.overall_ok === false ? "Review notes" : "Verified"}</span>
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

    click(
      "#zenFffPropsBtn",
      () => {
        showProps = !showProps;
        $("#zenFffPropsBtn", screen)?.setAttribute("aria-pressed", String(showProps));
        mountViewer();
      },
      screen,
    );

    click(
      "#zenFffMeasureBtn",
      () => {
        measureActive = !measureActive;
        $("#zenFffMeasureBtn", screen)?.setAttribute("aria-pressed", String(measureActive));
        if (!measureActive) lastMeasurement = null;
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
              mode: "3d",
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
    if (next === units) return;
    units = next;
    viewer?.act?.("units", units);
    const stack = $("#zenVerifyStack", screen);
    if (stack) stack.innerHTML = renderCardsHtml();
    renderMeasureBanner();
  };
  window.addEventListener("cad-units-change", onUnitsChange);
  views.push({
    dispose() {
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

  screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-instructions">
    <article class="zenManual">
      <header class="zenManualHeader">
        <div>
          <span class="zenManualEyebrow">Assembly &amp; Fabrication Manual · Rev ${esc((data.revision || p.revision || "").slice(0, 8))}</span>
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
          <div class="zenPrepCard"><h3>Finish &amp; Paint</h3>${formatPrepList(prep.finish)}</div>
          <div class="zenPrepCard"><h3>Hardware</h3>${formatPrepList(prep.hardware)}</div>
          <div class="zenPrepCard"><h3>Tools</h3>${formatPrepList(prep.tools)}</div>
        </div>
      </section>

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
  const { screen, views, getGeneration, setZenStage, refresh } = ctx;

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
      <span class="zenBuildNote">Shop floor checklists, cut plans, and live stock recalibration</span>
    </div>
    <div class="zenPacketHost" id="zenPacketHost"></div>
  </div>`;

  click("#zenBackInstrBtn", () => setZenStage("instructions"), screen);

  const packetHost = $("#zenPacketHost", screen);
  const zenHostCtx = {
    ...ctx,
    screen: packetHost,
    refresh: async (projName = p.name, dest = "zen", force = false) =>
      refresh(projName, dest === "packet" ? "zen" : dest, force),
  };

  await renderPacket(p, ticket, zenHostCtx);

  const onUnitsChange = () => {
    if (ticket !== getGeneration() || !packetHost.isConnected) return;
    const units = getUnits(p.units || ctx.db?.units);
    const pBtn = $("#packetUnitsBtn", packetHost);
    if (pBtn && (pBtn.getAttribute("aria-pressed") === "true") !== (units === "in")) {
      renderPacket(p, ticket, zenHostCtx).catch((err) => {
        if (!isAbortError(err)) toast(err.message);
      });
    }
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
