// AI engine and photoreal image model selection dialog for Zen Designer.

import {
  cacheProbedModels,
  getCachedProbedModels,
  renderModelOptionsHtml,
  setRoleConfig,
} from "../agent.js";
import { isSubscriptionEngine, modelIdOf, probeProviderModels } from "../engines.js";
import { $, all, btn, closeDialog, esc, icon, label, openDialog, tiny } from "../ui.js";
import {
  engineDisplayName,
  engineRouteLabel,
  isZenEngineSelectable,
  zenEngineOptions,
} from "./zen-state.js";

export function openZenEngineDialog(state, { go, onApply }) {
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
      isSubscriptionEngine(selectedOpt) &&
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
      onApply?.();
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
        const res = await probeProviderModels(probingId);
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
