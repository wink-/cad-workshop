// Studio AI assistant controls, prompt-review consent dialog, thread renderer,
// and create_project proposal cards.

import { api } from "./api.js";
import {
  $,
  btn,
  entries,
  esc,
  facts,
  icon,
  label,
  navNames,
  openDialog,
  task,
  tiny,
  toast,
} from "./ui.js";

export const agentPrefs = { provider: null, models: {}, review: false };
export const conversations = {};
export let homeChat = [];

let agentState = null;

export function clearHomeChat() {
  homeChat = [];
}

export function setAgentState(next) {
  agentState = next;
}

export function getAgentState() {
  return agentState;
}

export function fallbackAgentState(db) {
  const ollamaDefault = db?.model || "qwen3:4b";
  return {
    store_name: "Credential store",
    store_available: false,
    demo: Boolean(db?.demo),
    default_provider: db?.model ? "ollama" : "offline",
    consented_providers: [],
    providers: [
      {
        id: "offline",
        name: "Offline commands",
        remote: false,
        ready: true,
        saved: false,
        models: [],
        default_model: null,
        detail:
          "Runs deterministic local dimension, template, capability, and machine queries without sending text to any model.",
      },
      {
        id: "ollama",
        name: "Local Ollama",
        remote: false,
        ready: Boolean(db?.model),
        saved: false,
        models: [ollamaDefault],
        default_model: ollamaDefault,
        detail:
          "Runs locally against 127.0.0.1:11434 with a verified local model:tag.",
      },
    ],
  };
}

export const currentAgentState = (db) => agentState || fallbackAgentState(db);
export const providerList = (db) => currentAgentState(db).providers || [];
export const providerInfo = (id, db) =>
  providerList(db).find((x) => x.id === id) || providerList(db)[0];

export const activeProviderId = (preferred, db) => {
  const list = providerList(db);
  const chosen = preferred || agentPrefs.provider;
  if (chosen && list.some((x) => x.id === chosen)) return chosen;
  const def = currentAgentState(db).default_provider || "offline";
  return list.some((x) => x.id === def) ? def : "offline";
};

export const getProviderDefault = (id, db) => {
  const p = providerInfo(id, db);
  return (
    p?.default_model || p?.models?.[0] || (id === "ollama" ? "qwen3:4b" : "")
  );
};

export const savedKeyCount = (db) =>
  providerList(db).filter((p) => p.remote && p.saved).length;

export const isKeyError = (msg) =>
  /\b(api keys?|save a key|credential store|provider failed|refused|unauthorized|denied|rejected|different provider|access)\b/i.test(
    String(msg || ""),
  );

export function agentControlsHtml(prefix) {
  const clearId = prefix === "design" ? "clearChat" : prefix + "Clear";
  return `<div class="agentControls">
    <select id="${prefix}Provider" aria-label="AI provider"></select>
    <select id="${prefix}Model" aria-label="AI model" hidden></select>
    <input id="${prefix}Ollama" type="text" list="${prefix}OllamaList" aria-label="Local Ollama model and tag" placeholder="qwen3:4b" spellcheck="false" autocomplete="off" hidden>
    <datalist id="${prefix}OllamaList"></datalist>
    <button type="button" id="${prefix}Keys" class="keysLink"></button>
    <label class="row agentToggle"><input type="checkbox" id="${prefix}Review" ${agentPrefs.review ? "checked" : ""}><span>Review prompt</span></label>
    <button type="button" id="${clearId}" class="clearBtn">Clear</button>
  </div>
  <p id="${prefix}AgentHint" class="agentHint" role="status"></p>`;
}

export function syncAgentControls(prefix, { db, go }) {
  const providerEl = $("#" + prefix + "Provider");
  const modelEl = $("#" + prefix + "Model");
  const ollamaEl = $("#" + prefix + "Ollama");
  const listEl = $("#" + prefix + "OllamaList");
  const keysBtn = $("#" + prefix + "Keys");
  const hintEl = $("#" + prefix + "AgentHint");
  const reviewEl = $("#" + prefix + "Review");
  if (!providerEl) return;

  const state = currentAgentState(db);
  const list = state.providers || [];
  const selId = activeProviderId(agentPrefs.provider, db);
  providerEl.innerHTML = list
    .map((prov) => {
      let suffix = "";
      if (prov.id === "offline") suffix = "Local";
      else if (prov.id === "ollama")
        suffix = prov.ready ? "Local AI" : "Not detected";
      else if (state.demo) suffix = "Personal only";
      else suffix = prov.saved ? "Key saved" : "No key";
      return `<option value="${esc(prov.id)}" ${prov.id === selId ? "selected" : ""}>${esc(prov.name)} · ${esc(suffix)}</option>`;
    })
    .join("");
  providerEl.value = selId;

  const pInfo = providerInfo(selId, db);
  if (selId === "offline") {
    if (modelEl) modelEl.hidden = true;
    if (ollamaEl) ollamaEl.hidden = true;
  } else if (selId === "ollama") {
    if (modelEl) modelEl.hidden = true;
    if (ollamaEl) {
      ollamaEl.hidden = false;
      const models = pInfo?.models?.length ? pInfo.models : ["qwen3:4b"];
      if (listEl) {
        listEl.innerHTML = models
          .map((m) => `<option value="${esc(m)}">`)
          .join("");
      }
      if (!ollamaEl.value && document.activeElement !== ollamaEl) {
        ollamaEl.value =
          agentPrefs.models.ollama ||
          pInfo?.default_model ||
          models[0] ||
          "qwen3:4b";
      }
    }
  } else {
    if (ollamaEl) ollamaEl.hidden = true;
    if (modelEl) {
      const models = pInfo?.models || [];
      modelEl.hidden = !models.length;
      const chosenModel =
        agentPrefs.models[selId] && models.includes(agentPrefs.models[selId])
          ? agentPrefs.models[selId]
          : pInfo?.default_model || models[0] || "";
      modelEl.innerHTML = models
        .map(
          (m) =>
            `<option value="${esc(m)}" ${m === chosenModel ? "selected" : ""}>${esc(m)}</option>`,
        )
        .join("");
      if (chosenModel) modelEl.value = chosenModel;
    }
  }

  if (reviewEl) reviewEl.checked = Boolean(agentPrefs.review);

  if (keysBtn) {
    const n = savedKeyCount(db);
    keysBtn.innerHTML = `${icon("keys")}<span>API keys</span><span class="keyBadge ${n ? "ready" : ""}">${state.demo ? "Demo" : n ? n + " saved" : "None"}</span>`;
  }

  if (hintEl) {
    if (selId === "offline") {
      hintEl.textContent = "Offline commands · No model or network calls.";
    } else if (selId === "ollama") {
      hintEl.textContent = pInfo?.ready
        ? "Local Ollama on 127.0.0.1:11434 · Review prompt before first send."
        : pInfo?.detail || "Install Ollama and pull a local model:tag.";
    } else if (state.demo) {
      hintEl.textContent =
        "Cloud API keys require a personal session without --demo.";
    } else if (!pInfo?.saved) {
      hintEl.innerHTML = `No key saved for ${esc(pInfo?.name || selId)}. <button type="button" class="linkBtn" data-jump="keys">Open API keys</button>`;
    } else {
      hintEl.textContent = `${pInfo.name} key saved · Requests require confirmation and may incur charges.`;
    }
    hintEl.querySelectorAll("[data-jump]").forEach((el) => {
      el.onclick = () => go(el.dataset.jump);
    });
  }
}

export function bindAgentControls(prefix, { onClear, db, go }) {
  const providerEl = $("#" + prefix + "Provider");
  const modelEl = $("#" + prefix + "Model");
  const ollamaEl = $("#" + prefix + "Ollama");
  const reviewEl = $("#" + prefix + "Review");
  const keysBtn = $("#" + prefix + "Keys");
  const clearBtn = $(
    "#" + (prefix === "design" ? "clearChat" : prefix + "Clear"),
  );

  if (providerEl) {
    providerEl.onchange = () => {
      agentPrefs.provider = providerEl.value;
      if (ollamaEl && providerEl.value === "ollama") {
        const pInfo = providerInfo("ollama", db);
        ollamaEl.value =
          agentPrefs.models.ollama || pInfo?.default_model || "qwen3:4b";
      }
      syncAgentControls(prefix, { db, go });
    };
  }
  if (modelEl) {
    modelEl.onchange = () => {
      if (providerEl) agentPrefs.models[providerEl.value] = modelEl.value;
    };
  }
  if (ollamaEl) {
    ollamaEl.oninput = () => {
      agentPrefs.models.ollama = ollamaEl.value;
    };
  }
  if (reviewEl) {
    reviewEl.onchange = () => {
      agentPrefs.review = reviewEl.checked;
    };
  }
  if (keysBtn) keysBtn.onclick = () => go("keys");
  if (clearBtn) clearBtn.onclick = onClear;
  syncAgentControls(prefix, { db, go });
}

export function renderThreadHtml(chat, emptyHtml, db) {
  if (!chat.length) return emptyHtml;
  return chat
    .map((r, idx) => {
      if (r.role === "user") return `<p class="user">${esc(r.content)}</p>`;
      if (r.pending) {
        return `<div class="msg pendingMsg"><p>${esc(r.content)}</p></div>`;
      }
      const metaHtml =
        r.providerName && !r.error
          ? `<span class="msgMeta">${esc(r.providerName)}${r.model ? ` · ${esc(r.model)}` : ""}</span>`
          : "";
      const changesHtml =
        r.changes && entries(r.changes).length
          ? `<div class="cmdChips">${entries(r.changes)
              .map(([k, v]) => `<code class="cmdChip">${esc(k)} = ${esc(v)}</code>`)
              .join("")}</div>`
          : "";
      let proposalHtml = "";
      if (r.create_project) {
        const cp = r.create_project;
        const exists = db.projects.some((x) => x.name === cp.name);
        const specs = [
          `Template: ${label(cp.kind)}`,
          cp.part && `Part: ${label(cp.part)}`,
          cp.fastener && `Fastener: ${cp.fastener}`,
          cp.units && `Units: ${cp.units}`,
          cp.family && `Family: ${label(cp.family)}`,
        ].filter(Boolean);
        proposalHtml = `<div class="agentProposal">
          <div class="row">
            <strong>${esc(cp.name)}</strong>
            <span class="grow"></span>
            <span class="tag good">${label(cp.kind)}</span>
          </div>
          <p class="proposalMeta">${specs.map((s) => `<span>${esc(s)}</span>`).join(" · ")}</p>
          <div class="row proposalActions">
            ${
              exists
                ? `<button type="button" class="primary openProposalBtn" data-open-project="${esc(cp.name)}">${icon("design")}Open in Design</button>`
                : `<button type="button" class="primary createProposalBtn" data-proposal="${idx}">${icon("plus")}Create &amp; build</button>`
            }
          </div>
        </div>`;
      }
      const actionButtons = [
        r.keyHint
          ? `<button type="button" class="jumpBtn" data-jump="keys">${icon("keys")}Open API keys</button>`
          : "",
        r.next_tab && Object.hasOwn(navNames, r.next_tab)
          ? `<button type="button" class="jumpBtn" data-jump="${esc(r.next_tab)}">Open ${esc(navNames[r.next_tab])}</button>`
          : "",
      ]
        .filter(Boolean)
        .join("");
      const cmdHtml =
        Array.isArray(r.commands) && r.commands.length
          ? `<div class="cmdChips">${r.commands.map((c) => `<code class="cmdChip">${esc(c)}</code>`).join("")}</div>`
          : "";
      const actionsHtml =
        actionButtons || cmdHtml
          ? `<div class="msgActions">${actionButtons ? `<div class="row">${actionButtons}</div>` : ""}${cmdHtml}</div>`
          : "";
      return `<div class="msg${r.error ? " notice errorMsg" : ""}">${metaHtml}<p>${esc(r.content)}</p>${changesHtml}${proposalHtml}${actionsHtml}</div>`;
    })
    .join("");
}

export function bindThreadActions(node, chat, { go, refresh }) {
  if (!node) return;
  node.querySelectorAll("[data-jump]").forEach((el) => {
    el.onclick = () => go(el.dataset.jump);
  });
  node.querySelectorAll("[data-open-project]").forEach((el) => {
    el.onclick = () => go("design", el.dataset.openProject);
  });
  node.querySelectorAll("[data-proposal]").forEach((el) => {
    el.onclick = task(async () => {
      const cp = chat[Number(el.dataset.proposal)]?.create_project;
      if (!cp?.kind || !cp?.name) return;
      const spec = { kind: cp.kind, name: cp.name };
      for (const k of ["part", "fastener", "units", "family"]) {
        if (cp[k]) spec[k] = cp[k];
      }
      const orig = el.innerHTML;
      el.textContent = "Building…";
      try {
        const created = await api("new", spec);
        await api("build", {}, created);
        await refresh(created.name, "design", true);
        toast(`Created and built ${created.name}.`);
      } finally {
        if (el.isConnected) el.innerHTML = orig;
      }
    });
  });
}

export function reviewAgentDialog(r, p) {
  const cs = r.context_summary || {};
  const skillsList =
    Array.isArray(cs.skills) && cs.skills.length ? cs.skills.join(", ") : "None";
  const projectLabel = cs.project
    ? `${cs.project}${cs.kind ? ` (${cs.kind})` : ""}`
    : "Studio Home";
  const bytesText = Number.isFinite(cs.prompt_bytes)
    ? `${cs.prompt_bytes} bytes`
    : "Preview";

  const html = `<div class="row">
    <h1 class="dialogTitle" id="reviewAgentTitle">Review AI request</h1>
    <div class="grow"></div>
    ${tiny("cancelAgentTop", "Close", "close")}
  </div>
  <p><strong>${esc(r.provider_name || r.provider)} · ${esc(r.model || "")}</strong></p>
  <p>${
    r.remote
      ? "Sends one bounded request using your saved API key. May incur provider charges."
      : "Runs one local request against 127.0.0.1:11434 with your installed Ollama model."
  }</p>
  ${facts({
    Mode: label(cs.mode || (p ? "design" : "home")),
    Context: projectLabel,
    Skills: skillsList,
    History: `${cs.history_turns ?? 0} turn${cs.history_turns === 1 ? "" : "s"}`,
    "Prompt size": bytesText,
  })}
  <details class="promptDetails">
    <summary>Prompt preview (${esc(bytesText)})</summary>
    <pre class="editPrompt">${esc(r.prompt_preview || "")}</pre>
  </details>
  <label class="row rememberRow">
    <input type="checkbox" id="rememberConsent">
    <span>Allow for this session</span>
  </label>
  <div class="row dialogActions">
    ${btn("cancelAgent", "Cancel")}
    ${btn("sendAgent", `Send to ${esc(r.provider_name || r.provider)}`, "send", "primary")}
  </div>`;

  return new Promise((resolve) => {
    let settled = false;
    const finish = (confirmed) => {
      if (settled) return;
      settled = true;
      const remember = Boolean($("#rememberConsent")?.checked);
      if (!confirmed) {
        api("agent", { action: "cancel", challenge: r.challenge }, p).catch(
          () => {},
        );
      }
      const dlg = $("#dialog");
      if (dlg?.open) dlg.close(confirmed ? "confirm" : "cancel");
      resolve({ confirmed, remember });
    };
    openDialog(html, {
      closedBy: "closerequest",
      labelledBy: "reviewAgentTitle",
      onClose: () => finish(false),
    });
    $("#cancelAgentTop").onclick = () => finish(false);
    $("#cancelAgent").onclick = () => finish(false);
    $("#sendAgent").onclick = () => finish(true);
  });
}

export async function submitAgent({
  p = null,
  chat,
  inputEl,
  submitBtn,
  providerEl,
  modelEl,
  ollamaEl,
  reviewEl,
  message,
  renderThread,
  onChanges,
  ticket,
  getGeneration,
  activeSkills,
  db,
}) {
  const cleanMsg = message.trim();
  if (!cleanMsg) return;
  const provider = providerEl?.value || "offline";
  const model =
    provider === "offline"
      ? null
      : provider === "ollama"
        ? (ollamaEl?.value || "").trim() || getProviderDefault("ollama", db)
        : modelEl?.value || getProviderDefault(provider, db);
  const review = Boolean(reviewEl?.checked);
  const history = chat
    .filter(
      (row) =>
        !row.local &&
        !row.error &&
        (row.role === "user" || row.role === "assistant"),
    )
    .slice(-8)
    .map((x) => ({
      role: x.role,
      content: String(x.content || "").slice(0, 4000),
    }));

  if (inputEl) {
    inputEl.disabled = true;
    inputEl.value = "";
  }
  if (submitBtn) submitBtn.disabled = true;

  const question = { role: "user", content: cleanMsg };
  chat.push(question);
  renderThread();

  const applyResult = (r) => {
    if (r.local) question.local = true;
    chat.push({
      role: "assistant",
      content: r.reply ?? r.text ?? "",
      local: Boolean(r.local),
      provider: r.provider,
      providerName: r.provider_name,
      model: r.model,
      changes: r.changes,
      create_project: r.create_project,
      next_tab: r.next_tab,
      commands: r.commands,
    });
    if (ticket === getGeneration() && r.changes && onChanges) {
      onChanges(r.changes);
    }
  };

  const pushError = (err) => {
    question.local = true;
    const msg = err?.message || "Assistant request failed.";
    chat.push({
      role: "assistant",
      content: msg,
      local: true,
      error: true,
      keyHint: isKeyError(msg),
    });
  };

  try {
    const r = await api(
      "agent",
      {
        action: "prepare",
        provider,
        model,
        message: cleanMsg,
        history,
        skills: activeSkills,
        review,
      },
      p,
    );
    if (ticket !== getGeneration()) return;
    if (!r.challenge) {
      applyResult(r);
      return;
    }

    const choice = await reviewAgentDialog(r, p);
    if (ticket !== getGeneration()) return;
    if (!choice.confirmed) {
      if (chat[chat.length - 1] === question) chat.pop();
      if (inputEl && !inputEl.value) inputEl.value = cleanMsg;
      return;
    }

    const pending = {
      role: "assistant",
      content: `Waiting for ${r.provider_name || provider}…`,
      local: true,
      pending: true,
    };
    chat.push(pending);
    renderThread();

    try {
      const confirmed = await api(
        "agent",
        {
          action: "confirm",
          challenge: r.challenge,
          remember: choice.remember,
        },
        p,
      );
      if (chat[chat.length - 1] === pending) chat.pop();
      if (ticket !== getGeneration()) return;
      if (choice.remember && agentState) {
        const list = (agentState.consented_providers ??= []);
        if (!list.includes(r.provider)) list.push(r.provider);
      }
      applyResult(confirmed);
    } catch (err) {
      if (chat[chat.length - 1] === pending) chat.pop();
      if (ticket === getGeneration()) pushError(err);
    }
  } catch (err) {
    if (ticket === getGeneration()) pushError(err);
  } finally {
    if (inputEl) inputEl.disabled = false;
    if (submitBtn) submitBtn.disabled = false;
    if (ticket === getGeneration()) {
      renderThread();
      inputEl?.focus();
    }
  }
}
