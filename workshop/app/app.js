import { view } from "./viewer.js";
const $ = (s) => document.querySelector(s),
  all = (s) => [...document.querySelectorAll(s)];
const screen = $("#screen"),
  dialog = $("#dialog");
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const label = (v) =>
  esc(v)
    .replace(/[_-]/g, " ")
    .replace(/^\w/, (x) => x.toUpperCase());
const fmt = (x) =>
  esc(
    Array.isArray(x)
      ? x.join(" × ")
      : typeof x === "number"
        ? +x.toFixed(4)
        : typeof x === "object"
          ? JSON.stringify(x)
          : x,
  );
const entries = Object.entries;
const names = {
  home: "Projects",
  design: "Design",
  drawings: "Drawings",
  history: "History",
  materials: "Materials",
  manufacturing: "Manufacturing",
  engineering: "Engineering",
  skills: "Skills",
  fleet: "Fleet",
  benchmarks: "Benchmarks",
  keys: "API keys",
};
const paths = {
  home: "M3 4h7v7H3zM14 4h7v7h-7zM3 15h7v6H3zM14 15h7v6h-7z",
  design: "M12 2 2.8 7.2v10L12 22l9.2-4.8v-10ZM3 7l9 5 9-5M12 12v10",
  drawings: "M3 3h18v18H3zM3 12h7V3m4 10h7M9 16v5",
  history: "M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l4 2",
  materials: "m2 7 10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5",
  manufacturing: "M6 9V3h12v6M6 18H2V9h20v9h-4M6 14h12v8H6zM17 11.4h1",
  engineering: "M2 13h5l3-10 5 18 2-8h5",
  skills:
    "M9 3v18M3 7h4m4 0h10M3 17h10m4 0h4M15 3v11m0 6v1M7 5h4v4H7zM13 15h4v4h-4z",
  fleet: "M2 4h20v13H2zM8 21h8m-4-4v4",
  benchmarks: "M3 3v18h18M7 16v-5m6 5V5m6 11V8",
  keys: "M10 13a6 6 0 1 1 3 3l-3 3H7v3H2v-5l8-8M16 7h.01",
  plus: "M5 12h14M12 5v14",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  search: "M17 10.5A6.5 6.5 0 1 1 4 10.5a6.5 6.5 0 1 1 13 0ZM15 15l6 6",
  refresh: "M20 10a8 8 0 1 0-.8 6M20 4v6h-6",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5",
  minus: "M5 12h14",
  close: "M5 5l14 14M5 19 19 5",
  check: "m4 13 5 5L20 6",
  folder: "M2 5h8l2 3h10v12H2Z",
  assistant:
    "m10 4 2.4 6.6L19 13l-6.6 2.4L10 22l-2.4-6.6L1 13l6.6-2.4ZM19 1v6m-3-3h6",
  send: "M4 12h16M12 4l8 8-8 8",
  menu: "M3 5h18M3 12h18M3 19h18",
};
const icon = (k) =>
  `<svg width="18" height="18" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7"><path d="${paths[k]}"/></svg>`;
const btn = (id, text, symbol, style = "") =>
  `<button type="button" id="${id}" class="${style}">${symbol ? icon(symbol) : ""}${text}</button>`;
const tiny = (id, title, key) =>
  `<button type="button" id="${id}" class="tiny" title="${title}" aria-label="${title}">${icon(key)}</button>`;
const select = (id, arr, cur, desc) =>
  `<select id="${id}" aria-label="${desc || id}">${arr.map((x) => `<option value="${esc(x)}" ${x === cur ? "selected" : ""}>${label(x)}</option>`).join("")}</select>`;
const tag = (p) =>
  `<span class="tag ${p.status === "Current" ? "good" : ""}">${esc(p.status)}</span>`;
const title = (h, sub, actions = "") =>
  `<div class="title"><div><h1>${h}</h1><p>${sub}</p></div><div class="actions">${actions}</div></div>`;
const facts = (data) =>
  `<dl>${entries(data)
    .map(([k, v]) => `<div><dt>${label(k)}</dt><dd>${fmt(v)}</dd></div>`)
    .join("")}</dl>`;
const details = (title, data) =>
  `<details><summary>${esc(title)}</summary><pre>${esc(typeof data === "string" ? data : JSON.stringify(data, null, 2))}</pre></details>`;
const note = (message) => `<p class="notice">${esc(message)}</p>`;
const warnings = (arr) => (arr || []).map((w) => note(w.action || w)).join("");
const table = (columns, rows) =>
  `<div class="scroll"><table><thead><tr>${columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${rows.map((arr) => `<tr>${arr.map((c) => `<td>${fmt(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
const svgURL = (s) =>
  "data:image/svg+xml;charset=utf-8," + encodeURIComponent(s);
const scope = (p) => ({
  name: p.name,
  sha: p.sha,
  revision: p.revision,
  digest: p.digest,
  intent_sha: p.intent_sha,
  edit_id: p.edit_id,
});
const size = (p) => {
  const m = p.metrics || {},
    dims = m.envelope_mm || m.size_mm;
  return dims ? fmt(dims) + " mm" : label(p.kind);
};
const dateOf = (p) =>
  new Date(p.updated * 1000).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
const token = location.hash.slice(1) || sessionStorage.session;
if (location.hash) {
  if (token !== sessionStorage.session) {
    sessionStorage.removeItem("activeProject");
    sessionStorage.removeItem("skills");
  }
  sessionStorage.session = token;
  history.replaceState(null, "", "/");
}
let db,
  current,
  tab = "home",
  generation = 0,
  views = [],
  timer,
  flash,
  dirty = false,
  active,
  reports = [],
  conversations = {},
  stationProfile = null,
  agentState = null,
  metaGeneration = 0,
  homeChat = [],
  agentPrefs = { provider: null, models: {}, review: false };
const meshes = new Map();
const WORKFLOW_LABELS = {
  ready: "Ready",
  adapted: "Adapted",
  optional: "Optional",
  check: "Check",
};
const HOME_WORKFLOW_IDS = [
  "core_cad",
  "bim_architecture",
  "simulation",
  "rendering",
  "manufacturing",
  "enclosure_editing",
  "electronics",
  "ai_agent",
];
const HOME_CHIPS = [
  "Design an M6 mounting plate",
  "Build a garage workbench",
  "Draft a metric floor plan",
  "What can this computer do?",
];
const DESIGN_CHIPS = [
  "What are the dimensions?",
  "Checks & warnings",
  "What can this computer do?",
];
function fallbackStationProfile() {
  return {
    station: {},
    summary_text: "Core Python CAD ready",
    workflows: [
      {
        id: "core_cad",
        title: "Core CAD",
        status: "ready",
        mode: "Built-in Python CAD",
        summary: "Built-in Python CAD environment across STEP, STL, 3MF, DXF, IFC, PDF, and SVG.",
        command: "./cad doctor",
        optional_install: null,
      },
      {
        id: "bim_architecture",
        title: "BIM & Architecture",
        status: "adapted",
        mode: "Core DXF / PDF / IFC4",
        summary: "Core 2D/3D DXF, PDF, and IFC4 outputs work offline without FreeCAD desktop.",
        command: "./cad example architecture",
        optional_install: "./cad apps bim --install",
      },
      {
        id: "simulation",
        title: "Simulation",
        status: "adapted",
        mode: "Core analytical screening",
        summary: "Core analytical screening studies run offline without external FEM or CFD solvers.",
        command: "./cad example simulation",
        optional_install: "./cad apps bim --install",
      },
      {
        id: "rendering",
        title: "Rendering",
        status: "optional",
        mode: "Interactive 3D web preview",
        summary: "Interactive 3D web preview and SVG/PDF drawings work without Blender.",
        command: "./cad app",
        optional_install: "./cad apps render --install",
      },
      {
        id: "manufacturing",
        title: "Manufacturing",
        status: "adapted",
        mode: "Verified STEP / 3MF / DXF / ZIP packages",
        summary: "Offline STEP, 3MF, DXF, and manufacturing ZIP packages work without PrusaSlicer.",
        command: "./cad example manufacturing",
        optional_install: "./cad apps print --install",
      },
      {
        id: "enclosure_editing",
        title: "Enclosure Editing",
        status: "adapted",
        mode: "Mesh inspection & STL assemblies",
        summary: "Mesh inspection, STL assembly checks, and built-in parametric enclosures.",
        command: "./cad app",
        optional_install: null,
      },
      {
        id: "electronics",
        title: "Electronics & PCB",
        status: "adapted",
        mode: "Core KiCad PCB, IPC-2221 & MNA circuit",
        summary: "Offline .kicad_pcb parser, custom enclosures, IPC-2221 trace sizing, and MNA circuit screening work without desktop tools.",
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
function fallbackAgentState() {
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
        detail: "Runs deterministic local dimension, template, capability, and machine queries without sending text to any model.",
      },
      {
        id: "ollama",
        name: "Local Ollama",
        remote: false,
        ready: Boolean(db?.model),
        saved: false,
        models: [ollamaDefault],
        default_model: ollamaDefault,
        detail: "Runs locally against 127.0.0.1:11434 with a verified local model:tag.",
      },
    ],
  };
}
const currentAgentState = () => agentState || fallbackAgentState();
const providerList = () => currentAgentState().providers || [];
const providerInfo = (id) => providerList().find((x) => x.id === id) || providerList()[0];
const activeProviderId = (preferred) => {
  const list = providerList();
  const chosen = preferred || agentPrefs.provider;
  if (chosen && list.some((x) => x.id === chosen)) return chosen;
  const def = currentAgentState().default_provider || "offline";
  return list.some((x) => x.id === def) ? def : "offline";
};
const getProviderDefault = (id) => {
  const p = providerInfo(id);
  return p?.default_model || p?.models?.[0] || (id === "ollama" ? "qwen3:4b" : "");
};
const savedKeyCount = () =>
  providerList().filter((p) => p.remote && p.saved).length;
const isKeyError = (msg) =>
  /\b(api keys?|save a key|credential store|provider failed|refused|unauthorized|denied|rejected|different provider|access)\b/i.test(
    String(msg || ""),
  );
function renderStationRail() {
  const box = $("#station");
  if (!box || !db) return;
  const summary = stationProfile?.summary_text || "Local session";
  const sub = `Workshop v${db.version} · Fleet`;
  const warn =
    stationProfile?.station &&
    (!stationProfile.station.reference_ok || !stationProfile.station.runtime_ok);
  box.innerHTML = `<button type="button" id="stationBtn" class="stationBtn" title="Inspect station capabilities and hardware in Fleet">
    <span class="dot${warn ? " warn" : ""}"></span>
    <div><strong>${esc(summary)}</strong><small>${esc(sub)}</small></div>
  </button>`;
  const btnEl = $("#stationBtn");
  if (btnEl) btnEl.onclick = () => go("fleet");
}
function syncStudioMetaUI() {
  renderStationRail();
  if (tab === "home") {
    if ($("#capStrip")) renderCapStrip();
    if ($("#homeProvider")) syncAgentControls("home");
  } else if (tab === "design") {
    if ($("#designProvider")) syncAgentControls("design");
  } else if (tab === "engineering" || tab === "manufacturing") {
    renderAdaptBanner(tab === "engineering" ? "simulation" : "manufacturing");
  }
}
async function refreshStudioMeta() {
  const ticket = ++metaGeneration;
  const [profileRes, agentRes] = await Promise.all([
    api("station-profile").catch(() => null),
    api("agent", { action: "options" }).catch(() => null),
  ]);
  if (ticket !== metaGeneration) return;
  stationProfile = profileRes || fallbackStationProfile();
  agentState = agentRes || fallbackAgentState();
  syncStudioMetaUI();
}
async function api(op, params = {}, p = null) {
  const r = await fetch("/api", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + token,
    },
    body: JSON.stringify({ op, ...(p ? scope(p) : {}), ...params }),
  });
  if (!r.ok)
    throw Error((await r.json()).error || "Session expired. Restart cad app.");
  return r.headers.get("Content-Type") === "application/octet-stream"
    ? r.blob()
    : r.json();
}
function toast(msg) {
  clearTimeout(flash);
  $("#toast").textContent = msg;
  $("#toast").hidden = false;
  flash = setTimeout(() => ($("#toast").hidden = true), 5000);
}
function task(fn) {
  return async (e) => {
    const b = e?.currentTarget;
    if (b?.tagName === "BUTTON") {
      b.disabled = true;
      b.classList.add("busy");
    }
    try {
      await fn(e);
    } catch (err) {
      if (dialog.open && $("#dialogError"))
        $("#dialogError").textContent = err.message;
      else toast(err.message);
    } finally {
      if (b) {
        b.disabled = false;
        b.classList.remove("busy");
      }
    }
  };
}
const click = (s, fn) => {
  const el = $(s);
  if (el) el.onclick = task(fn);
};
function download(name, blob) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function cleanup() {
  clearTimeout(timer);
  for (const v of views) v.dispose();
  views = [];
}
async function geo(p, framing = false) {
  const key = p.name + ":" + p.revision + ":" + p.digest + ":" + framing;
  if (meshes.has(key)) return meshes.get(key);
  const { mesh } = p.kind === "assembly"
    ? await api("assembly-mesh", {}, p)
    : await api("mesh", { framing }, p);
  if (meshes.size >= 12) meshes.delete(meshes.keys().next().value);
  meshes.set(key, mesh);
  return mesh;
}
function showMesh(canvas, mesh, kind, live) {
  if (!canvas.isConnected) return;
  const viewer = view(canvas, mesh, kind, live);
  views.push(viewer);
  return viewer;
}
async function picture(el, p) {
  if (!p.digest) {
    el.innerHTML = icon("folder");
    return;
  }
  try {
    if (p.kind === "plan") {
      const x = await api("file", { file: "review.svg" }, p);
      el.innerHTML = `<img alt="Plan preview" src="${esc(svgURL(await x.text()))}">`;
    } else {
      const models = await geo(p);
      el.innerHTML = '<canvas aria-label="Isometric preview"></canvas>';
      showMesh(el.firstChild, p.kind === "assembly" ? placeParts(p, models, "Assembled") : models, p.kind, false);
    }
  } catch (e) {
    el.textContent = e.message;
  }
}
function nav() {
  $("#nav").innerHTML = entries(names)
    .map(
      ([k, v]) =>
        (({
          home: "<h4>Workspace</h4>",
          materials: "<h4>Production</h4>",
          skills: "<h4>System</h4>",
        })[k] || "") +
        `<button data-tab="${k}" ${tab === k ? 'aria-current="page"' : ""}>${icon(k)}${v}</button>`,
    )
    .join("");
  all("[data-tab]").forEach((b) => (b.onclick = () => go(b.dataset.tab)));
  renderStationRail();
  $("#bar").innerHTML =
    `${tiny("menu", "Navigation", "menu")}<strong>${names[tab]}</strong>${
      current
        ? `<span class="sep">/</span>${select(
            "switch",
            db.projects.map((x) => x.name),
            current.name,
            "Active project",
          )}`
        : ""
    }
 <div class="grow"></div>${db.demo ? '<span class="demo">Demo workspace</span>' : ""}${tiny("reload", "Refresh workspace", "refresh")}${btn("create", "New project", "plus", "primary")}`;
  click("#menu", () => document.body.classList.toggle("menu"));
  click("#reload", () => refresh());
  click("#create", () => newProject());
  if ($("#switch"))
    $("#switch").onchange = (e) =>
      go(tab === "home" ? "design" : tab, e.target.value);
}
async function refresh(name = current?.name, dest = tab, force = false) {
  if (
    !force &&
    dirty &&
    !confirm("Discard unsaved parameter changes and refresh?")
  ) {
    nav();
    return;
  }
  dirty = false;
  const opening = !db;
  db = await api("dashboard");
  if (agentState && agentState.demo !== Boolean(db.demo)) {
    agentState = null;
    stationProfile = null;
  }
  refreshStudioMeta();
  if (opening && db.start_project) {
    const start = db.projects.find(p => p.name === db.start_project);
    if (start && start.kind !== "unknown") {
      name = start.name;
      dest = "design";
    } else toast("Check the requested project in this workspace.");
  }
  active =
    active ||
    JSON.parse(sessionStorage.skills || "null") ||
    Object.keys(db.skills);
  current =
    db.projects.find(
      (p) => p.name === (name || sessionStorage.activeProject),
    ) || db.projects[0];
  await go(dest);
}
async function go(dest, name) {
  if (dirty && !confirm("Leave the preview and discard unsaved changes?")) {
    nav();
    return;
  }
  dirty = false;
  cleanup();
  document.body.classList.remove("menu");
  const ticket = ++generation;
  if (name) current = db.projects.find((x) => x.name === name);
  if (current) sessionStorage.activeProject = current.name;
  tab = dest;
  nav();
  window.scrollTo(0, 0);
  const p = current;
  try {
    if (tab === "home") return home();
    if (tab === "skills") return skills();
    if (tab === "fleet") return fleet();
    if (tab === "keys") return await apiKeys(ticket);
    if (tab === "benchmarks") return await benchmarks(ticket);
    if (tab === "materials") return await materials(p, ticket);
    if (p?.kind === "assembly") {
      if (tab === "design") return await assemblyDesign(p, ticket);
      screen.innerHTML = title(esc(p.title), "Assembly views, validation and exports are available in Design.", btn("backToDesign", "Open design", "design", "primary"));
      click("#backToDesign", () => go("design"));
      return;
    }
    if (!p?.digest) {
      screen.innerHTML =
        title(
          p ? label(p.name) : "No active project",
          p
            ? esc(p.error || p.status)
            : "Start with a template to access this workspace.",
        ) +
        (p?.sha
          ? btn("build", "Build design", "design", "primary")
          : btn("start", "New project", "plus", "primary"));
      click("#build", async () => {
        await api("build", {}, p);
        await refresh();
      });
      click("#start", newProject);
      return;
    }
    if (tab === "design") await design(p, ticket);
    if (tab === "history") await revisions(p, ticket);
    if (tab === "drawings") await drawings(p, ticket);
    if (tab === "manufacturing" || tab === "engineering")
      await work(p, ticket, tab);
  } catch (e) {
    if (generation === ticket) toast(e.message);
  }
}
async function apiKeys(ticket) {
  screen.innerHTML =
    title(
      "API keys",
      "Manage provider access for your user account on this computer.",
    ) + '<div id="keyStore" role="status"></div>';
  const store = $("#keyStore");
  if (db.demo) {
    store.innerHTML = note(
      "API keys are disabled in the demo. Start cad app --open in your personal workspace to manage keys.",
    );
    return;
  }
  store.textContent = "Checking the system credential store…";
  let data;
  try {
    data = await api("api-keys", { action: "list" });
  } catch (e) {
    store.innerHTML = note(e.message);
    return;
  }
  if (ticket !== generation) return;
  store.removeAttribute("role");
  store.innerHTML = `<section class="panel keyList">
    <div class="keyIntro"><h2>${icon("keys")} ${esc(data.store)}</h2>
    <p>Saving stays local. Test sends the saved key to the provider shown below for a read-only access check. No prompts, drawings or model calls are involved.</p></div>
    ${data.providers.map((p) => `<section class="keyRow" aria-label="${esc(p.name)}"></section>`).join("")}
    </section>
    <p class="keyHint">A successful test confirms access to the check endpoint. Model permissions, available credit and spending limits are separate. Removing a local key leaves it active at the provider.</p>
    ${data.gemini_override ? note("Gemini trials use GEMINI_API_KEY from the environment. Test always checks the saved key.") : ""}`;

  function draw(row, item, message = "") {
    const { name, provider, saved } = item;
    row.innerHTML = `<div class="row"><div class="grow">
      <div class="row"><h2>${esc(name)}</h2><span class="tag ${saved ? "good" : "emptyKey"}">${saved ? "Saved" : "Not saved"}</span></div>
      <p>${esc(item.host)}</p></div>
      <div class="actions">
      ${saved ? btn("test-" + provider, "Test", "check", "primary") : ""}
      ${btn("set-" + provider, saved ? "Replace" : "Add key", saved ? "" : "plus")}
      ${saved ? btn("remove-" + provider, "Remove", "", "removeKey") : ""}
      </div></div><p class="keyResult" role="status">${esc(message)}</p>`;
    const status = row.querySelector(".keyResult");
    async function change(action, params = {}) {
      const result = await api("api-keys", { action, provider, ...params });
      if (ticket !== generation) return;
      item.saved = result.saved;
      draw(row, item, result.saved ? "Saved locally. Choose Test to check access." : "Local copy removed.");
      if (action === "set" || action === "remove") refreshStudioMeta();
    }
    click("#set-" + provider, () => {
      dialog.innerHTML = `<div class="row"><h2>${saved ? "Replace" : "Add"} ${esc(name)} key</h2>
        <div class="grow"></div>${tiny("cancel", "Cancel", "close")}</div>
        <p>${saved ? "Saving replaces the existing local key." : "The key stays in " + esc(data.store) + "."} It won't be displayed again.</p>
        <label>API key<input type="password" autocomplete="off" id="newKey" autocapitalize="none" spellcheck="false" required></label>
        <p id="dialogError" role="alert"></p>
        ${btn("saveKey", saved ? "Replace key" : "Save key", "", "primary")}`;
      const input = $("#newKey");
      dialog.addEventListener("close", () => { input.value = ""; }, { once: true });
      click("#cancel", () => dialog.close());
      click("#saveKey", async () => {
        if (!input.reportValidity()) return;
        const pending = change("set", { key: input.value });
        input.value = "";
        input.disabled = $("#cancel").disabled = true;
        dialog.oncancel = (e) => e.preventDefault();
        try {
          await pending;
          dialog.close();
        } finally {
          dialog.oncancel = null;
          input.disabled = $("#cancel").disabled = false;
        }
      });
      input.onkeydown = (e) => {
        if (e.key === "Enter") $("#saveKey").click();
      };
      dialog.showModal();
      input.focus();
    });
    click("#remove-" + provider, async () => {
      if (confirm(`Remove the saved ${name} key from this computer? This leaves it active at the provider.`))
        await change("remove");
    });
    click("#test-" + provider, async () => {
      const buttons = row.querySelectorAll("button");
      buttons.forEach((b) => (b.disabled = true));
      status.className = "keyResult";
      status.textContent = `Checking ${name}…`;
      try {
        const result = await api("api-keys", { action: "test", provider });
        status.classList.add(result.passed ? "accepted" : "notice");
        status.textContent = result.message;
      } catch (e) {
        status.textContent = e.message;
      } finally {
        buttons.forEach((b) => (b.disabled = false));
      }
    });
  }
  all(".keyRow").forEach((row, i) => draw(row, data.providers[i]));
}
function agentControlsHtml(prefix) {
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
function syncAgentControls(prefix) {
  const providerEl = $("#" + prefix + "Provider");
  const modelEl = $("#" + prefix + "Model");
  const ollamaEl = $("#" + prefix + "Ollama");
  const listEl = $("#" + prefix + "OllamaList");
  const keysBtn = $("#" + prefix + "Keys");
  const hintEl = $("#" + prefix + "AgentHint");
  const reviewEl = $("#" + prefix + "Review");
  if (!providerEl) return;

  const state = currentAgentState();
  const list = state.providers || [];
  const selId = activeProviderId(agentPrefs.provider);
  providerEl.innerHTML = list
    .map((prov) => {
      let suffix = "";
      if (prov.id === "offline") suffix = "Local";
      else if (prov.id === "ollama") suffix = prov.ready ? "Local AI" : "Not detected";
      else if (state.demo) suffix = "Personal only";
      else suffix = prov.saved ? "Key saved" : "No key";
      return `<option value="${esc(prov.id)}" ${prov.id === selId ? "selected" : ""}>${esc(prov.name)} · ${esc(suffix)}</option>`;
    })
    .join("");
  providerEl.value = selId;

  const pInfo = providerInfo(selId);
  if (selId === "offline") {
    if (modelEl) modelEl.hidden = true;
    if (ollamaEl) ollamaEl.hidden = true;
  } else if (selId === "ollama") {
    if (modelEl) modelEl.hidden = true;
    if (ollamaEl) {
      ollamaEl.hidden = false;
      const models = pInfo?.models?.length ? pInfo.models : ["qwen3:4b"];
      if (listEl) {
        listEl.innerHTML = models.map((m) => `<option value="${esc(m)}">`).join("");
      }
      if (!ollamaEl.value && document.activeElement !== ollamaEl) {
        ollamaEl.value = agentPrefs.models.ollama || pInfo?.default_model || models[0] || "qwen3:4b";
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
        .map((m) => `<option value="${esc(m)}" ${m === chosenModel ? "selected" : ""}>${esc(m)}</option>`)
        .join("");
      if (chosenModel) modelEl.value = chosenModel;
    }
  }

  if (reviewEl) reviewEl.checked = Boolean(agentPrefs.review);

  if (keysBtn) {
    const n = savedKeyCount();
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
function bindAgentControls(prefix, { onClear }) {
  const providerEl = $("#" + prefix + "Provider");
  const modelEl = $("#" + prefix + "Model");
  const ollamaEl = $("#" + prefix + "Ollama");
  const reviewEl = $("#" + prefix + "Review");
  const keysBtn = $("#" + prefix + "Keys");
  const clearBtn = $("#" + (prefix === "design" ? "clearChat" : prefix + "Clear"));

  if (providerEl) {
    providerEl.onchange = () => {
      agentPrefs.provider = providerEl.value;
      if (ollamaEl && providerEl.value === "ollama") {
        const pInfo = providerInfo("ollama");
        ollamaEl.value = agentPrefs.models.ollama || pInfo?.default_model || "qwen3:4b";
      }
      syncAgentControls(prefix);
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
  syncAgentControls(prefix);
}
function renderThreadHtml(chat, emptyHtml) {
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
        r.next_tab && Object.hasOwn(names, r.next_tab)
          ? `<button type="button" class="jumpBtn" data-jump="${esc(r.next_tab)}">Open ${esc(names[r.next_tab])}</button>`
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
function bindThreadActions(node, chat) {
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
function reviewAgentDialog(r, p) {
  if (dialog.open) dialog.close();
  const cs = r.context_summary || {};
  const skillsList =
    Array.isArray(cs.skills) && cs.skills.length ? cs.skills.join(", ") : "None";
  const projectLabel = cs.project
    ? `${cs.project}${cs.kind ? ` (${cs.kind})` : ""}`
    : "Studio Home";
  const bytesText = Number.isFinite(cs.prompt_bytes)
    ? `${cs.prompt_bytes} bytes`
    : "Preview";
  dialog.innerHTML = `<div class="row">
    <h2>Review AI request</h2>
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
        api("agent", { action: "cancel", challenge: r.challenge }, p).catch(() => {});
      }
      if (dialog.open) dialog.close();
      resolve({ confirmed, remember });
    };
    dialog.addEventListener("close", () => finish(false), { once: true });
    click("#cancelAgentTop", () => finish(false));
    click("#cancelAgent", () => finish(false));
    click("#sendAgent", () => finish(true));
    dialog.showModal();
  });
}
async function submitAgent({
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
}) {
  const cleanMsg = message.trim();
  if (!cleanMsg) return;
  const provider = providerEl?.value || "offline";
  const model =
    provider === "offline"
      ? null
      : provider === "ollama"
        ? (ollamaEl?.value || "").trim() || getProviderDefault("ollama")
        : modelEl?.value || getProviderDefault(provider);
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
    if (ticket === generation && r.changes && onChanges) {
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
        skills: active,
        review,
      },
      p,
    );
    if (ticket !== generation) return;
    if (!r.challenge) {
      applyResult(r);
      return;
    }

    const choice = await reviewAgentDialog(r, p);
    if (ticket !== generation) return;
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
      if (ticket !== generation) return;
      if (choice.remember && agentState) {
        const list = (agentState.consented_providers ??= []);
        if (!list.includes(r.provider)) list.push(r.provider);
      }
      applyResult(confirmed);
    } catch (err) {
      if (chat[chat.length - 1] === pending) chat.pop();
      if (ticket === generation) pushError(err);
    }
  } catch (err) {
    if (ticket === generation) pushError(err);
  } finally {
    if (inputEl) inputEl.disabled = false;
    if (submitBtn) submitBtn.disabled = false;
    if (ticket === generation) {
      renderThread();
      inputEl?.focus();
    }
  }
}
function renderCapStrip() {
  const el = $("#capStrip");
  if (!el) return;
  const profile = stationProfile || fallbackStationProfile();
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
function renderAdaptBanner(area) {
  const container = $("#adaptBanner");
  if (!container) return;
  const profile = stationProfile || fallbackStationProfile();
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
      ${wf.command ? `<span>Command: <code>${esc(wf.command)}</code></span>` : ""}
      ${wf.optional_install ? `<span>Optional upgrade: <code>${esc(wf.optional_install)}</code></span>` : ""}
    </div>
  </section>`;
  const btnEl = $("#adaptFleetBtn");
  if (btnEl) btnEl.onclick = () => go("fleet");
}
function home() {
  const ticket = generation;
  screen.innerHTML =
    title(
      "Projects",
      db.demo
        ? "Temporary designs and sample stock. Changes are cleared when the server stops."
        : "Your local designs, sorted by recent activity.",
    ) +
    `<div class="studioHero">
      <section id="capStrip" class="panel capStrip"></section>
      <section id="homeAgentBar" class="panel agentBar">
        <div class="row agentHead"><h2>${icon("assistant")} Build something new</h2></div>
        ${agentControlsHtml("home")}
        <div class="chips" id="homeChips">${HOME_CHIPS.map((c) => `<button type="button" class="chipBtn" data-chip="${esc(c)}">${esc(c)}</button>`).join("")}</div>
        <div id="homeThread" aria-live="polite"></div>
        <form id="homeAsk"><input id="homeQuestion" aria-label="Ask the Studio agent" autocomplete="off" required maxlength="2000" placeholder="Describe a part, workbench, floor plan, or ask about this computer…"><button class="primary" aria-label="Send">${icon("send")}</button></form>
      </section>
    </div>` +
    `<div class="filters"><label class="search">${icon("search")}<input type="search" id="filter" aria-label="Search projects" placeholder="Search projects"></label>
 ${select("kind", ["All types", ...new Set(db.projects.map((p) => p.kind))])}<span class="grow"></span><span id="count"></span></div>
 <section id="cards"></section>`;
  renderCapStrip();
  const renderHomeThread = () => {
    const node = $("#homeThread");
    if (!node) return;
    node.innerHTML = renderThreadHtml(
      homeChat,
      `<p>Try a starter prompt above or ask <b>help</b> to see vetted templates and local capabilities.</p>`,
    );
    bindThreadActions(node, homeChat);
    node.scrollTop = node.scrollHeight;
  };
  bindAgentControls("home", {
    onClear: () => {
      homeChat = [];
      renderHomeThread();
    },
  });
  renderHomeThread();
  const runHomeAsk = (message) =>
    submitAgent({
      p: null,
      chat: homeChat,
      inputEl: $("#homeQuestion"),
      submitBtn: $("#homeAsk button"),
      providerEl: $("#homeProvider"),
      modelEl: $("#homeModel"),
      ollamaEl: $("#homeOllama"),
      reviewEl: $("#homeReview"),
      message,
      renderThread: renderHomeThread,
      ticket,
    });
  $("#homeAsk").onsubmit = task(async (e) => {
    e.preventDefault();
    const message = $("#homeQuestion").value;
    await runHomeAsk(message);
  });
  all("#homeChips [data-chip]").forEach((el) => {
    el.onclick = task(() => runHomeAsk(el.dataset.chip));
  });
  const render = () => {
    cleanup();
    const ps = db.projects.filter(
      (p) =>
        p.name.includes($("#filter").value.toLowerCase().replace(/ /g, "-")) &&
        ($("#kind").selectedIndex === 0 || p.kind === $("#kind").value),
    );
    $("#count").textContent =
      ps.length + " project" + (ps.length === 1 ? "" : "s");
    $("#cards").innerHTML =
      ps
        .map(
          (
            p,
          ) => `<button class="card" data-name="${esc(p.name)}"><div class="thumb grid"><div class="image">Loading…</div>${tag(p)}</div>
    <div class="cardtext"><small>${label(p.kind)} <span>·</span> ${dateOf(p)}</small><h2>${p.kind === "assembly" ? esc(p.title) : label(p.name)}${icon("arrow")}</h2><p>${size(p)}</p></div></button>`,
        )
        .join("") ||
      `<div class="empty">${icon("folder")}<h2>${db.projects.length ? "No matching projects" : "Start your first project"}</h2><p>${db.projects.length ? "Try another name or type." : "Choose a template to generate a working CAD model."}</p>${btn("first", "New project", "plus", "primary")}</div>`;
    click("#first", newProject);
    const observer = new IntersectionObserver(
      (items) =>
        items
          .filter((x) => x.isIntersecting)
          .forEach(({ target }) => {
            observer.unobserve(target);
            picture(
              target.querySelector(".image"),
              ps.find((p) => p.name === target.dataset.name),
            );
          }),
      { rootMargin: "120px" },
    );
    views.push({ dispose: () => observer.disconnect() });
    all(".card").forEach((el) => {
      el.onclick = () => go("design", el.dataset.name);
      observer.observe(el);
    });
  };
  $("#filter").oninput = render;
  $("#kind").onchange = render;
  render();
}
function newProject() {
  if (
    dirty &&
    !confirm("Discard the current preview when opening a new project?")
  )
    return;
  dialog.innerHTML = `<form id="createForm"><div class="row"><h2>New project</h2><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>
 <label>Project name<input id="projectName" required pattern="[a-z0-9][a-z0-9_\\-]{0,62}" placeholder="workshop-shelf" autocomplete="off"></label>
 <p>Lowercase letters, numbers, hyphens and underscores.</p>
 <label>Template${select("template", db.kinds)}</label><div id="options"></div>
 <p id="dialogError" role="alert"></p><button class="primary">Create and build</button></form>`;
  const change = () =>
    ($("#options").innerHTML = (
      {
        part: `<label>Part${select("part", db.parts, "plate")}</label><label>Fastener${select("fastener", db.hardware, "M4")}</label>`,
        wood: `<label>Family${select("family", db.families, "workbench")}</label>`,
        building: "units",
        plan: "units",
      }[$("#template").value] || ""
    ).replace(
      /^units$/,
      `<label>Units${select("units", ["in", "mm"], db.units)}</label>`,
    ));
  $("#template").onchange = change;
  change();
  click("#cancel", () => dialog.close());
  $("#createForm").onsubmit = task(async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    const data = { kind: $("#template").value, name: $("#projectName").value };
    for (const el of all("#options select")) data[el.id] = el.value;
    const button = form.querySelector(".primary");
    button.disabled = true;
    button.textContent = "Building…";
    let p;
    try {
      p = await api("new", data);
      await api("build", {}, p);
    } finally {
      button.disabled = false;
      button.textContent = "Create and build";
      if (p) {
        dialog.close();
        await refresh(p.name, "design", true);
      }
    }
  });
  dialog.showModal();
}
function downloads(p) {
  return `<div class="exports">${p.files.map((file) => `<button data-export="${esc(file)}">${icon("download")}${esc(file)}</button>`).join("")}</div>`;
}
function bindExports(p) {
  all("[data-export]").forEach(
    (el) =>
      (el.onclick = task(async () => {
        const file = el.dataset.export;
        download(p.name + "-" + file, await api(p.kind === "assembly" ? "assembly-file" : "file", { file }, p));
      })),
  );
}
function viewTools() {
  return `<div class="tools">${["Iso", "Top", "Front", "Right", "Edges"].map((k) => btn(k.toLowerCase(), k)).join("")}${tiny("out", "Zoom out", "minus")}${tiny("in", "Zoom in", "plus")}</div>`;
}
// All print meshes stay in their original print orientations. Only the
// assembled and exploded views apply the source's rigid-body placements.
function placeParts(p, models, mode) {
  if (typeof mode === "number") return [models[mode]];
  return models.flatMap((body, i) => {
    const part = p.parts[i];
    if (part.role === "coupon" || (mode === "Lids off" && part.role === "lid"))
      return [];
    const translation = part.offset.map(
      (x, j) => x + (mode === "Exploded" ? part.explode[j] : 0),
    );
    const points = body.points.map((point) =>
      part.axes.map((axis, j) => Math.sign(axis) * point[Math.abs(axis) - 1] + translation[j]),
    );
    return [{ ...body, points }];
  });
}
async function assemblyDesign(p, ticket) {
  const ready = p.status === "Current";
  const splits = p.parts.reduce((n, part) => n + (part.straight_edge_splits || 0), 0);
  const modes = ["Assembled", "Lids off", "Exploded"];
  const parts = p.parts.map((part, i) => {
    const dims = part.size_mm ? fmt(part.size_mm) + " mm" : label(part.role);
    return `<button class="component" data-part="${i}" ${ready ? "" : "disabled"}>
      <span class="swatch ${esc(part.role)}"></span><span>${esc(part.label)}<small>${dims}</small></span></button>`;
  });
  screen.innerHTML = title(
    esc(p.title),
    `${tag(p)} <span class="minor">Mesh assembly · Source ${esc(p.revision.slice(0, 8))}</span>`,
    ready ? btn("files", "Exports", "download") + btn("validate", "Validate", "check", "primary") : btn("build", "Build assembly", "design", "primary"),
  ) + `<div class="workbench">
    <section class="panel stage">
    ${ready ? `<div class="row assemblyViews">${modes.map((mode,i) => btn("mode"+i,mode)).join("")}</div>
      <div class="viewport grid">${viewTools()}<div id="object">Loading parts…</div>
      <div class="caption"><span id="size">${size(p)}</span></div></div>`
      : `<div class="empty grid">${icon("design")}<h2>${size(p)}</h2>
        <p>Expected assembled size</p><p>Choose <strong>Build assembly</strong> to check the meshes, position the parts and save a multi-object 3MF.</p></div>`}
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
      status.textContent = "Checking the individual meshes and building the assembly…";
      try {
        await api("assembly-build", {}, p);
        if (ticket === generation) await refresh(p.name, "design", true);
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
      status.textContent = "Validation passed. Source meshes, print bounds and assembled 3MF checked.";
    } catch (e) {
      status.textContent = "Validation failed. " + e.message;
    }
  });
  click("#files", () => {
    dialog.innerHTML = `<div class="row"><h2>Assembly exports</h2><div class="grow"></div>${tiny("cancel", "Close", "close")}</div><p>Inspect the assembled 3MF. Select individual print files for slicing.</p>${downloads(p)}`;
    bindExports(p);
    click("#cancel", () => dialog.close());
    dialog.showModal();
  });
  const saved = await geo(p);
  if (ticket !== generation) return;
  let viewer, shown = p, models = saved, viewMode = modes[0];
  function display(mode) {
    viewMode = mode;
    const part = shown.parts[mode];
    const caption = part ? part.label + " · Print orientation" : mode;
    $("#assemblyTitle").textContent = caption;
    $("#size").textContent = (shown !== p ? "Preview · " : "") + (part ? part.size_mm.join(" × ") + " mm" : "Assembled · " + shown.metrics.size_mm.join(" × ") + " mm");
    viewer?.dispose();
    views = views.filter((v) => v !== viewer);
    $("#object").innerHTML = '<canvas aria-label="3D assembly view"></canvas>';
    viewer = showMesh($("#object canvas"), placeParts(shown, models, mode), "assembly", true);
    modes.forEach((m,i) => $("#mode"+i).setAttribute("aria-pressed", String(mode === m)));
    all("[data-part]").forEach((b,i) => b.setAttribute("aria-pressed", String(mode === i)));
  }
  for (const key of ["iso", "top", "front", "right", "edges", "in", "out"])
    click("#" + key, () => viewer?.act(key));
  modes.forEach((m,i) => click("#mode"+i, () => display(m)));
  all("[data-part]").forEach((b,i) => b.onclick = () => display(i));
  display(modes[0]);
  if (p.edit_id) await assemblyEditor(p, ticket, (preview) => {
    shown = preview?.info || p;
    models = preview?.mesh || saved;
    const count = shown.parts.reduce((n, part) => n + (part.straight_edge_splits || 0), 0);
    $("#splitReport").hidden = !count;
    $("#splitReport").textContent = `${count} zero-area faces corrected by splitting adjacent faces at existing vertices. Source files preserved.`;
    status.textContent = preview ? "Viewing proposed geometry. Approve to create a new version and its exports." : "Showing saved geometry. Select a part to see its print orientation.";
    all("[data-part] small").forEach((el,i) => el.textContent = fmt(shown.parts[i].size_mm) + " mm");
    display(viewMode);
  });
}
async function assemblyEditor(p, ticket, show) {
  const panel = $("#assemblyEditor");
  const request = (action, data = {}) => api("assembly-edit", { action, ...data }, p);
  const { controls, runtime, providers } = await request("options");
  if (ticket !== generation) return;
  let preview = null;
  const commands = ["20 mm taller", "Add 1 vent", "Round the corners", "Add lid grips"];
  const version = p.edit_version;
  panel.innerHTML = `<div class="row"><h2>${icon("assistant")} Edit enclosure</h2><div class="grow"></div><span class="tag">v${version}</span></div>
    <fieldset id="editFields">
    <div id="proposal"></div>
    ${runtime.ready ? `<label for="planner">Edit with</label>
    <select id="planner"><option value="offline">Offline commands · No AI</option>
    ${providers.map(x => `<option value="${esc(x.id)}" ${x.ready ? "" : "disabled"}>${esc(x.name)} · ${x.remote ? "Cloud" : "Local AI"}</option>`).join("")}</select>
    <input id="localModel" aria-label="Installed Ollama model and tag" hidden>
    <p id="plannerNote"></p>
    <textarea id="instruction" rows="3" maxlength="1000" aria-label="Describe an enclosure change" placeholder="Make the enclosure 20 mm taller" spellcheck="false"></textarea>
    <div class="row examples">${commands.map(x => `<button type="button">${x}</button>`).join("")}</div>
    ${btn("planEdit", "Preview change", "design", "primary")}` : note(runtime.detail)}
    <p id="editProgress" role="status"></p>
    <details><summary>Available changes and limits</summary>
    <p>Use the commands below with values in range. Board connectors stay fixed.</p>
    ${entries(controls).map(([field,[title,v,low,high]]) => `<p><b>${esc(title)}</b><br>Saved ${v} · Range ${low}–${high}${field.endsWith("_mm") ? " mm" : ""}<br><small>${esc(commandExample(field, v, low, high))}</small></p>`).join("")}</details>
    ${version ? `<details id="restorePanel"><summary>Version history</summary>
    <p>Preview an older version, then approve to save it as v${version+1}.</p>
    <div class="row"><select id="version" aria-label="Previous version">${Array.from({length: version},(_,i)=>`<option value="${version-i-1}">v${version-i-1}${i===version-1 ? " · Original" : ""}</option>`).join("")}</select>
    ${btn("restoreVersion","Preview","history")}</div></details>` : ""}
    </fieldset>`;
  const fields = $("#editFields"), progress = $("#editProgress"), provider = $("#planner");
  const selected = () => providers.find(x => x.id === provider.value);
  function commandExample(field, value, low, high) {
    const example = value === high ? low : high;
    if (field === "rear_switch") return "Move the power switch to the " + (value ? "front" : "rear");
    const name = {height_mm: "height", lid_mm: "lid thickness", vent_width_mm: "vent width", vent_count: "vent count", corner_mm: "corner radius", gland_x_mm: "gland X", grip_mm: "grip depth"}[field];
    return "Set " + name + " to " + example + (field.endsWith("_mm") ? " mm" : "");
  }
  function providerChanged() {
    const item = selected();
    $("#localModel").hidden = item?.id !== "ollama";
    $("#localModel").value = item?.model || "";
    $("#plannerNote").textContent = item ? (item.id === "ollama" ? "" : item.model + " · ") + item.detail : "Use a short command or choose an AI provider above.";
    $("#planEdit").textContent = item ? "Review AI request" : preview ? "Revise preview" : "Preview change";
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
    if (ticket !== generation) return;
    preview = result;
    dirty = !!preview;
    $("#files").disabled = $("#validate").disabled = dirty;
    if ($("#restorePanel")) $("#restorePanel").hidden = dirty;
    if (provider) {
      providerChanged();
      $("#instruction").value = "";
      $("#instruction").placeholder = dirty ? "Revise this preview, e.g. 5 mm shorter" : "Make the enclosure 20 mm taller";
    }
    progressText("");
    const area = $("#proposal");
    if (!dirty) {
      area.innerHTML = "";
      show(null);
      return;
    }
    const checks = preview.checks;
    const diff = entries(controls).filter(([k,[,v]]) => v !== preview.values[k]);
    area.innerHTML = `<div class="row">${btn("savedView","Saved v"+version)}${btn("newView","Preview")}</div>
      <p class="minor">Unsaved · ${esc(preview.planner)}</p>
      ${diff.map(([k,[title,v]]) => `<p><strong>${esc(title)}</strong> · ${v} → ${preview.values[k]}${k.endsWith("_mm") ? " mm" : ""}</p>`).join("")}
      <p>${esc(preview.changed.join(", "))}</p>
      <p>Mesh, dimensions and bed fit checked. ${checks.web_mm} mm between slots. ${checks.sections} sampled sections.</p>
      ${checks.warnings.map(w => `<p class="warning">${esc(w)}</p>`).join("")}
      <div class="row">${btn("approveEdit","Approve v"+(version+1),"check","primary")}${btn("rejectEdit","Reject")}</div>
      ${provider ? "<h3>Revise this preview</h3>" : ""}`;
    $("#savedView").onclick = () => compare(false);
    $("#newView").onclick = () => compare(true);
    compare(true);
    $("#approveEdit").onclick = () => run("Verifying the approved files…", async () => {
      const saved = await request("approve", {token: preview.token});
      if (ticket === generation) {
        await refresh(p.name, "design", true);
        toast("Saved v" + saved.version + ". Earlier versions are in Version history.");
      }
    });
    $("#rejectEdit").onclick = () => run("Discarding…", async () => {
      await request("reject", {token: preview.token});
      present(null);
    });
    if (panel.getBoundingClientRect().top < 0) panel.scrollIntoView({block:"start"});
  }
  const building = "Rebuilding parts and checking fit locally. This can take a few minutes…";
  if (version) $("#restoreVersion").onclick = () => run("Checking the saved version…", async () =>
    present(await request("restore", {version: Number($("#version").value)})));
  if (!provider) return;
  provider.onchange = providerChanged;
  providerChanged();
  all("#assemblyEditor .examples button").forEach(b => b.onclick = () => {
    $("#instruction").value = b.textContent;
    $("#instruction").focus();
  });
  $("#planEdit").onclick = () => run(selected() ? "Preparing the request locally…" : building, async () => {
    const item = selected();
    const result = await request("prepare", {
      provider: provider.value, model: $("#localModel").value,
      message: $("#instruction").value.trim(), previous: preview?.token || null,
    });
    if (ticket !== generation) return;
    if (!result.challenge) return present(result);
    progressText("");
    dialog.innerHTML = `<h2>Review one ${item.remote ? "cloud" : "local"} request</h2>
      <p><strong>${esc(item.name)} · ${esc(result.model)}</strong></p>
      <p>${esc(item.detail)}</p>
      <p>Review the full Workshop prompt below. It includes your text and dimensions. Remove sensitive details before sending. Approval to save the result is separate.</p>
      <pre class="editPrompt">${esc(result.prompt)}</pre>
      <div class="row">${btn("cancelPlan","Cancel")}${btn("sendPlan",item.remote ? "Send once to "+esc(item.name) : "Run once locally","send","primary")}</div>`;
    let sent = false;
    dialog.addEventListener("close", () => {
      if (!sent) request("cancel", {challenge: result.challenge}).catch(() => {});
    }, {once: true});
    $("#cancelPlan").onclick = () => dialog.close();
    $("#sendPlan").onclick = () => {
      sent = true;
      dialog.close();
      return run("Waiting for the planner, then rebuilding and checking the parts locally…", async () =>
        present(await request("confirm", {challenge:result.challenge})));
    };
    dialog.showModal();
  });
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

async function recordRequirements(p, ticket) {
  const values = await api("intent-list", {}, p);
  if (ticket !== generation || dirty) return;
  const names = Object.keys(values).sort(
    (a, b) =>
      Number(!a.startsWith("step.")) - Number(!b.startsWith("step.")) ||
      a.localeCompare(b),
  );
  dialog.innerHTML = `<div class="row"><h2>Record requirements</h2><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>
    <p>Enter the values from the brief. Keep the current value to lock it. Source dimensions use the design units. STEP lengths are in millimeters.</p>
    <div id="targets"></div>
    ${btn("another", "Add requirement", "plus")}
    <p>Creates intent.json in this project. Saves and design releases must meet all recorded requirements.</p>
    <div id="dialogError" role="status"></div>
    ${btn("writeIntent", "Record requirements", "check", "primary")}`;
  function row() {
    const el = document.createElement("div");
    el.className = "intentRow";
    el.innerHTML = `<select aria-label="Measurement">${names.map((k) => `<option value="${esc(k)}">${esc(k)}</option>`).join("")}</select>
    <input type="number" step="any" aria-label="Required value" required><button type="button" aria-label="Remove requirement">${icon("close")}</button>`;
    const select = el.querySelector("select"),
      input = el.querySelector("input");
    const used = all("#targets select").map((x) => x.value);
    select.value = names.find((n) => !used.includes(n)) || names[0];
    select.onchange = () => {
      input.value = values[select.value];
    };
    select.onchange();
    el.querySelector("button").onclick = () => el.remove();
    $("#targets").append(el);
  }
  row();
  click("#cancel", () => dialog.close());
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
    dialog.close();
    await refresh(p.name, "design", true);
    toast("Requirements recorded.");
  });
  dialog.showModal();
}

async function design(p, ticket) {
  const fields = entries(p.parameters),
    plan = p.kind === "plan";
  screen.innerHTML =
    title(
      label(p.name),
      `${tag(p)} <span class="minor">${label(p.kind)} · Revision ${p.revisions.length}</span>`,
      btn("files", "Exports", "download") +
        btn("validate", "Validate", "check"),
    ) +
    `<div class="workbench"><div class="stage panel">
 <div class="viewport grid">${!plan ? viewTools() : ""}<div id="object">Generating view…</div>
 <div class="caption"><span id="size">${size(p)}</span>${p.kind === "building" ? btn("frame", "Show framing") : ""}</div></div>
 <div class="chat" id="designAgentBar"><div class="row chatHead"><h3>${icon("assistant")} Workshop assistant</h3><span class="grow"></span></div>
 ${agentControlsHtml("design")}
 <div class="chips" id="designChips">${DESIGN_CHIPS.map((c) => `<button type="button" class="chipBtn" data-chip="${esc(c)}">${esc(c)}</button>`).join("")}</div>
 <div id="thread" aria-live="polite"></div>
 <form id="ask"><input id="question" aria-label="Ask the assistant" autocomplete="off" required maxlength="2000" placeholder="Ask about dimensions or preview a change…"><button class="primary" aria-label="Send">${icon("send")}</button></form>
 </div></div>
 <section class="panel inspector"><h2>Parameters</h2><p>Source values · ${esc(p.units)}</p>
 <div class="fields">${
   fields
     .map(
       ([k, v], i) => `<label title="${esc(k)}" for="dim${i}">${label(
         k
           .split(".")
           .slice(-2)
           .filter((x) => x !== "dimensions" && x !== "parameters")
           .join(" · "),
       )}
 <input id="dim${i}" type="number" step="any" value="${v}" data-key="${esc(k)}"></label>`,
     )
     .join("") || "<p>No simple numeric fields in this design.</p>"
 }</div>
 <div id="intent">${requirementPanel(p.intent)}</div>
 ${p.intent && !p.intent.ok && fields.length ? btn("suggest", "Find correction", "search") : ""}
 <div id="preview" role="status">Edit a dimension to preview it.</div><div id="findings">${warnings(p.findings)}</div>
 <div class="actions">${btn("revert", "Reset")}${btn("save", "Save revision", null, "primary")}</div>
 <details><summary>Measurements</summary><div id="facts">${facts(p.metrics)}</div></details>
 ${details("Design assumptions", p.assumptions)}</section></div>`;
  if (!p.intent) click("#addIntent", () => recordRequirements(p, ticket));
  click("#files", () => {
    dialog.innerHTML = `<div class="row"><h2>Saved exports</h2><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>${downloads(p)}`;
    bindExports(p);
    click("#cancel", () => dialog.close());
    dialog.showModal();
  });
  bindValidation(p);
  let viewer,
    seq = 0,
    preview,
    framing = false;
  function display(models, drawing) {
    if (ticket !== generation) return;
    viewer?.dispose();
    const el = $("#object");
    if (plan) {
      el.innerHTML = `<img alt="Current plan" src="${esc(svgURL(drawing))}">`;
      return;
    }
    el.innerHTML =
      '<canvas aria-label="3D model. Drag to rotate, shift-drag to pan and scroll to zoom."></canvas>';
    viewer = showMesh(el.firstChild, models, p.kind, true);
    for (const key of ["iso", "top", "front", "right", "edges", "in", "out"])
      click("#" + key, () => viewer.act(key));
  }
  async function original(n) {
    const mesh = plan ? null : await geo(p, framing);
    const drawing = plan
      ? await (await api("file", { file: "review.svg" }, p)).text()
      : null;
    if (n === seq) display(mesh, drawing);
  }
  click("#frame", async () => {
    framing = !framing;
    $("#frame").textContent = framing ? "Show shell" : "Show framing";
    await original(++seq);
  });
  const inputs = all(".fields input");
  const changes = () =>
    Object.fromEntries(
      inputs
        .filter(
          (i) => i.value === "" || +i.value !== p.parameters[i.dataset.key],
        )
        .map((i) => [i.dataset.key, i.value]),
    );
  function change() {
    clearTimeout(timer);
    const vals = changes(),
      n = ++seq;
    dirty = !!Object.keys(vals).length;
    $("#save").disabled = true;
    $("#revert").disabled = !dirty;
    $("#validate").disabled = dirty;
    if ($("#suggest")) $("#suggest").disabled = dirty;
    if (p.intent) $("#intent").innerHTML = requirementPanel(p.intent);
    else $("#addIntent").disabled = dirty;
    $("#files").disabled = dirty;
    if ($("#frame")) {
      $("#frame").disabled = dirty;
      framing = false;
      $("#frame").textContent = "Show framing";
    }
    $("#preview").textContent = dirty ? "Regenerating…" : "Saved dimensions";
    $("#preview").className = "";
    $("#facts").innerHTML = facts(p.metrics);
    $("#size").innerHTML = size(p);
    $("#findings").innerHTML = warnings(p.findings);
    if (!dirty) {
      $("#object").classList.remove("pending");
      original(n).catch((e) => toast(e.message));
      return;
    }
    $("#object").classList.add("pending");
    timer = setTimeout(async () => {
      try {
        const r = await api("preview", { changes: vals }, p);
        if (ticket !== generation || seq !== n) return;
        display(r.mesh, r.drawing);
        preview = r.preview;
        $("#facts").innerHTML = facts(r.metrics);
        $("#size").innerHTML = "Preview · " + size(r);
        $("#findings").innerHTML = warnings(r.findings);
        if (r.intent) $("#intent").innerHTML = requirementPanel(r.intent);
        const blocked = r.intent && !r.intent.ok;
        $("#preview").textContent = blocked
          ? "Correction required · Unsaved"
          : "Preview ready · Unsaved";
        $("#preview").className = blocked ? "problem" : "";
        $("#save").disabled = !!blocked;
      } catch (e) {
        if (ticket === generation && seq === n) {
          $("#preview").textContent = e.message;
          $("#preview").className = "problem";
          await original(n);
        }
      } finally {
        if (ticket === generation && seq === n)
          $("#object").classList.remove("pending");
      }
    }, 480);
  }
  click("#suggest", () => {
    dialog.innerHTML = `<div class="row"><h2>Find a correction</h2><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>
      <p>Select up to eight continuous dimensions the solver may change. Workshop rebuilds temporary designs and checks every requirement. This can take several minutes.</p>
      <div class="allowed">${fields.map(([k, v]) => `<label><input type="checkbox" value="${esc(k)}">${esc(k)} · ${fmt(v)}</label>`).join("")}</div>
      <div id="dialogError" role="status"></div>${btn("solve", "Calculate preview", "check", "primary")}`;
    click("#cancel", () => dialog.close());
    click("#solve", async () => {
      const variables = all(".allowed input:checked").map((e) => e.value);
      if (!variables.length || variables.length > 8)
        throw Error("Choose one to eight dimensions.");
      $("#dialogError").textContent = "Rebuilding and measuring candidates…";
      const r = await api("intent-propose", { variables }, p);
      if (!dialog.open || ticket !== generation || dirty) return;
      if (!r.ok)
        throw Error(
          "No verified correction with these inputs. " +
            r.review.corrections[0],
        );
      for (const input of inputs)
        if (Object.hasOwn(r.changes, input.dataset.key))
          input.value = r.changes[input.dataset.key];
      dialog.close();
      change();
    });
    dialog.showModal();
  });
  inputs.forEach((i) => (i.oninput = change));
  click("#revert", () => {
    for (const el of inputs) el.value = p.parameters[el.dataset.key];
    change();
  });
  click("#save", async () => {
    inputs.forEach((i) => (i.disabled = true));
    $("#revert").disabled = true;
    $("#question").disabled = true;
    try {
      await api("save", { changes: changes(), preview }, p);
      await refresh(p.name, "design", true);
      toast("Revision saved and validated.");
    } finally {
      inputs.forEach((i) => (i.disabled = false));
      if (ticket === generation) {
        $("#revert").disabled = false;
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
    );
    bindThreadActions(node, chat);
    node.scrollTop = node.scrollHeight;
  };
  bindAgentControls("design", {
    onClear: () => {
      chat.length = 0;
      thread();
    },
  });
  thread();
  const runDesignAsk = (message) =>
    submitAgent({
      p,
      chat,
      inputEl: $("#question"),
      submitBtn: $("#ask button"),
      providerEl: $("#designProvider"),
      modelEl: $("#designModel"),
      ollamaEl: $("#designOllama"),
      reviewEl: $("#designReview"),
      message,
      renderThread: thread,
      onChanges: (changesMap) => {
        let matched = false;
        for (const i of inputs) {
          if (Object.hasOwn(changesMap, i.dataset.key)) {
            i.value = changesMap[i.dataset.key];
            matched = true;
          }
        }
        if (matched) change();
      },
      ticket,
    });
  $("#ask").onsubmit = task(async (e) => {
    e.preventDefault();
    const message = $("#question").value;
    await runDesignAsk(message);
  });
  all("#designChips [data-chip]").forEach((el) => {
    el.onclick = task(() => runDesignAsk(el.dataset.chip));
  });
  await original(seq);
}
async function drawings(p, ticket) {
  const files = ["review.svg", ...p.files.filter((n) => n.endsWith(".pdf"))];
  screen.innerHTML =
    title(
      label(p.name),
      "Saved dimensions and drawing sheets",
      select("document", files) + btn("download", "Download", "download"),
    ) +
    `<section class="panel"><div class="paperbar row">${btn("prev", "Previous")}<span id="page"></span>${btn("next", "Next")}<div class="grow"></div>${tiny("less", "Zoom out", "minus")}${btn("fit", "Fit")}${tiny("more", "Zoom in", "plus")}</div><div class="paper grid"><img id="sheet" alt="Dimensioned drawing"></div></section>`;
  let index = 0,
    n = 0,
    zoom = 100;
  const zoomTo = (z) => {
    zoom = Math.min(500, Math.max(40, z));
    $("#sheet").style.width = zoom + "%";
    $("#fit").textContent = zoom + "%";
  };
  async function render() {
    const file = $("#document").value,
      i = ++n;
    $("#prev").disabled = $("#next").disabled = true;
    $("#page").textContent = "Rendering…";
    let src,
      count = 1;
    if (file.endsWith(".pdf")) {
      const data = await api("sheet", { file, page: index }, p);
      src = "data:image/png;base64," + data.image;
      count = data.count;
    } else src = svgURL(await (await api("file", { file }, p)).text());
    if (ticket !== generation || n !== i) return;
    $("#sheet").src = src;
    $("#page").textContent = `Sheet ${index + 1} of ${count}`;
    $("#prev").disabled = !index;
    $("#next").disabled = index >= count - 1;
  }
  $("#document").onchange = task(() => {
    index = 0;
    zoomTo(100);
    return render();
  });
  click("#prev", () => {
    index--;
    return render();
  });
  click("#next", () => {
    index++;
    return render();
  });
  click("#more", () => zoomTo(zoom + 25));
  click("#less", () => zoomTo(zoom - 25));
  click("#fit", () => zoomTo(100));
  click("#download", async () => {
    const file = $("#document").value;
    download(file, await api("file", { file }, p));
  });
  await render();
}
async function revisions(p, ticket) {
  const earlier = p.revisions.slice(0, -1).reverse();
  screen.innerHTML =
    title(
      label(p.name),
      "Compare a saved build with the current revision.",
      earlier.length
        ? select("base", earlier, null, "Baseline revision") +
            btn("restore", "Restore as new", null, "primary")
        : "",
    ) +
    `<div id="comparison">${earlier.length ? "Comparing verified revisions…" : note("One saved revision. Edit a parameter and save to compare builds.")}</div>
  <section class="panel pad"><h2>Build history</h2>${table(
    ["Revision", "Build ID"],
    [...p.revisions].reverse().map((v, i) => [p.revisions.length - i, v]),
  )}</section>`;
  if (!earlier.length) return;
  let baseline,
    n = 0;
  async function compare() {
    const base = $("#base").value,
      i = ++n;
    $("#restore").disabled = true;
    $("#comparison").textContent = "Comparing verified revisions…";
    const r = await api("compare", { base }, p);
    if (ticket !== generation || i !== n) return;
    baseline = r.diff.before.record_sha256;
    $("#restore").disabled = false;
    $("#comparison").innerHTML =
      `<div class="tiles">${["before", "after"].map((which, i) => `<section class="panel pad"><h3>${i ? "Current" : "Baseline"} · Revision ${p.revisions.indexOf(r.diff[which].revision) + 1}</h3><img class="compare" alt="${which}" src="${esc(svgURL(r[which]))}"></section>`).join("")}</div>
    <section class="panel pad"><h2>Changed measurements</h2>
    ${
      entries(r.diff.metrics).length
        ? table(
            ["Property", "Before", "After"],
            entries(r.diff.metrics).map(([k, v]) => [k, v.before, v.after]),
          )
        : "<p>No measured changes.</p>"
    }
    ${warnings(r.diff.findings)}${details("Full comparison", r.diff)}</section>`;
  }
  $("#base").onchange = task(compare);
  click("#restore", async () => {
    const base = $("#base").value;
    if (
      !confirm(
        "Replace design.toml with " +
          base +
          " and rebuild? Previous builds will remain available.",
      )
    )
      return;
    await api("restore", { base, baseline }, p);
    await refresh();
    toast("Restored as a new revision.");
  });
  await compare();
}
async function materials(p, ticket) {
  screen.innerHTML = title("Materials", "Reading the station catalog…");
  const data = await api("materials");
  if (ticket !== generation) return;
  const canPlan =
    p?.digest && ["part", "wood", "cabinet", "building"].includes(p.kind);
  screen.innerHTML =
    title(
      "Materials",
      "Read-only stock and price history" +
        (db.demo ? " · Synthetic inventory" : ""),
    ) +
    `<div class="stats">${["items", "active_lots", "quotes"].map((k) => `<div class="panel pad"><small>${label(k)}</small><h1>${data.summary[k]}</h1></div>`).join("")}</div>
 ${
   canPlan
     ? `<section class="panel pad"><h2>${label(p.name)} · Cost estimate</h2>
 <p>Stock stays unreserved. Check unpriced quantities and the dates of quotes.</p>
 <div class="actions">${select("currency", [...new Set(["USD", ...data.prices.map((x) => x.currency)])])}
 ${p.kind === "part" ? "" : btn("cut", "Generate cut plan")}${btn("estimate", "Estimate quantities", null, "primary")}</div><div id="budget"></div></section>`
     : note(
         "Choose a checked part, wood, cabinet or building project for a cost estimate.",
       )
 }
 <section class="panel pad"><div class="row"><h2>Catalog</h2><div class="grow"></div><label class="search">${icon("search")}<input type="search" id="lookup" aria-label="Find materials" placeholder="Name or code"></label></div>
 <div id="inventory"></div>${details("Inventory lots", data.lots)}${details("Price history", data.prices)}</section>`;
  const find = () => {
    const items = data.items.filter((x) =>
      JSON.stringify(x)
        .toLowerCase()
        .includes($("#lookup").value.toLowerCase()),
    );
    $("#inventory").innerHTML = table(
      ["ID", "Item", "Category", "On hand", "Quotes"],
      items.map((x) => [
        x.id,
        x.name,
        x.category,
        data.lots
          .filter((l) => l.id === x.id)
          .reduce((a, b) => a + b.quantity, 0),
        data.prices.filter((l) => l.id === x.id).length,
      ]),
    );
  };
  $("#lookup").oninput = find;
  find();
  click("#cut", async () => {
    const data = await api("cut", {}, p);
    if (ticket === generation) $("#budget").innerHTML = facts(data);
  });
  click("#estimate", async () => {
    const r = await api("estimate", { currency: $("#currency").value }, p);
    if (ticket !== generation) return;
    $("#budget").innerHTML =
      table(
        ["Item", "Required", "Available", "Short"],
        r.lines.map((l) => [l.id, l.quantity, l.available, l.shortage]),
      ) +
      `<h3>Priced subtotal · ${esc(r.currency)} ${esc(r.subtotal)}</h3>` +
      (r.unpriced?.length ? note("Unpriced: " + r.unpriced.join(", ")) : "") +
      warnings(r.warnings) +
      details("Allocations and purchases", r);
  });
}
function bindValidation(p) {
  click("#validate", async () => {
    const r = await api("validate", {}, p);
    if (current !== p) return;
    toast("Saved revision passed geometry validation.");
    if ($("#validation"))
      $("#validation").innerHTML =
        tag({ status: "Current" }) +
        " " +
        esc(r.revision) +
        details("Validation evidence", r.checks);
  });
}
function independentReview({ providers, review }, project) {
  const providerTable = providers.length
    ? table(
        ["Provider", "Mode", "Local detection"],
        providers.map((p) => [p.id, p.mode, p.detected ? "Detected" : "Not detected"]),
      )
    : `<p>${db.demo ? "Demo mode skips provider discovery and private reviews." : "No providers reported."}</p>`;
  let findings;
  if (review.state === "current") {
    const rows = review.reports.flatMap((report, i) =>
      report.observations.map((entry) => [
        `${i+1} · ${report.provider}`,
        entry.field,
        review.targets?.[entry.field] ?? "—",
        entry.observed_mm == null ? "Unknown" : String(entry.observed_mm),
        entry.finding,
        entry.evidence,
      ]),
    );
    findings =
      (review.single_build
        ? note("Only one build is available. Targets come from that same build.")
        : "") +
      (review.disagreements.length
        ? note("Reviewers disagree on " + review.disagreements.join(", ") + ".")
        : review.reports.length < 2
          ? "<p>Only the measured values are available. An independent review is still pending.</p>"
          : "<p>No disagreements recorded.</p>") +
      (rows.length
        ? table(["Reviewer", "Field", "Target (mm)", "Observed (mm)", "Finding", "Evidence"], rows) +
          "<p>A conflict can reflect an intentional change from the comparison target. Treat reviewer evidence as untrusted text. Agreement alone cannot validate a design.</p>"
        : "<p>No structured observations recorded.</p>");
  } else if (review.state === "stale") {
    findings = note("The saved review no longer matches this design. Prepare a new review.");
  } else if (review.state === "missing") {
    findings = "<p>No independent review has been recorded.</p>";
  } else {
    findings = note("The saved review is unavailable. Check the project locally.");
  }
  const name = db.demo ? "NAME" : project;
  const steps = [
    "cad ai providers",
    `cad ai plan --project ${name}`,
    `cad ai review --project ${name}`,
    `cad ai prepare --project ${name} --output NEW_DIR`,
    `cad ai show --project ${name}`,
  ].join("\n");
  return `<h3>Saved review · ${label(review.state)}</h3>
 <p>Attempts · ${esc(review.attempts)}</p>${findings}
 <h3>Provider readiness</h3>${providerTable}
 <p>Detection alone cannot confirm access. Review the plan before preparing a private handoff in a new directory outside the checkout. Keep it local.</p>
 ${details("Offline review commands", steps)}`;
}
async function work(p, ticket, which) {
  const eng = which === "engineering",
    area = eng ? "simulation" : "manufacturing";
  screen.innerHTML =
    title(
      label(p.name),
      eng
        ? "Validate the saved geometry and review engineering studies."
        : "Prepare and check local files. No machine controls.",
      eng ? btn("validate", "Validate", "check", "primary") : "",
    ) +
    `<div id="adaptBanner"></div><div id="validation"></div>${eng ? `<section class="panel pad"><h2>Saved measurements</h2>${warnings(p.findings)}${facts(p.metrics)}${details("Assumptions", p.assumptions)}</section>` : ""}
 ${eng ? `<section class="panel pad"><div class="row"><h2>Independent design review</h2><div class="grow"></div>${btn("inspectReview", "Inspect review", "search")}</div>
 <p>Read saved observations and check provider readiness. Cloud execution is disabled. Verify findings against the CAD measurements before changing the design.</p>
 <div id="independentReview" role="status"></div></section>` : ""}
 <section class="panel pad" id="jobs">Loading workflows…</section>
 ${!eng ? `<section class="panel pad"><h2>Saved exports</h2>${downloads(p)}</section>` : ""}`;
  renderAdaptBanner(area);
  bindValidation(p);
  bindExports(p);
  click("#inspectReview", async () => {
    const panel = $("#independentReview");
    panel.textContent = "Reading the local review…";
    try {
      const data = await api("ai-review", {}, p);
      if (ticket === generation)
        panel.innerHTML = independentReview(data, p.name);
    } catch (error) {
      if (ticket === generation) panel.innerHTML = note(error.message);
    }
  });
  const { keys } = await api("options", { area }, p);
  if (ticket !== generation) return;
  if (!keys.length) {
    $("#jobs").innerHTML = note(
      "No compatible " + area + " workflows for this template.",
    );
    return;
  }
  $("#jobs").innerHTML =
    `<div class="row"><h2>${eng ? "Simulation study" : "Fabrication process"}</h2><div class="grow"></div>${select("process", keys)}</div>
 <p>${eng ? "Screening calculations require independent engineering review." : "Verify stock, allowances and machine settings before fabrication."}</p>
 <div id="job"></div>`;
  let seq = 0;
  async function choose() {
    const key = $("#process").value,
      n = ++seq;
    const run = (action, extras = {}) =>
      api("process", { key, area, action, ...extras }, p);
    $("#job").textContent = "Reading settings…";
    const s = await run("settings");
    if (ticket !== generation || n !== seq) return;
    $("#job").innerHTML =
      `<h3>${s.ready ? "Current settings" : "Example settings"} · src/${eng ? "" : "manufacturing/"}${esc(key)}.toml</h3>
   <pre>${esc(s.text)}</pre><div class="actions">${s.ready ? btn("run", eng ? "Run screening" : "Prepare package", null, "primary") + btn("check", "Verify latest", "check") : btn("init", "Create settings", "plus", "primary")}</div><div id="result"></div>`;
    click("#init", async () => {
      await run("init");
      if (ticket === generation && n === seq) await choose();
    });
    for (const action of ["run", "check"])
      click("#" + action, async () => {
        $("#result").textContent = "Validating inputs and results…";
        try {
          const r = await run(action, { settings: s.sha });
          if (ticket !== generation || n !== seq) return;
          const a = r.result;
          $("#result").innerHTML =
            `<h3>Verified files · ${esc(r.folder)}</h3>${warnings(a.warnings)}
       ${facts(a.metrics || {})}${details("Results and checks", a)}${a.archive_sha256 ? btn("zip", "Download package", "download") : ""}`;
          click("#zip", async () =>
            download(
              p.name + "-" + key + ".zip",
              await run("package", {
                settings: s.sha,
                archive: a.archive_sha256,
              }),
            ),
          );
        } catch (e) {
          if (ticket === generation && n === seq)
            $("#result").innerHTML = note(e.message);
        }
      });
  }
  $("#process").onchange = task(choose);
  await choose();
}
function skills() {
  screen.innerHTML =
    title(
      "Skills",
      "Select the built-in guides available to the assistant in this tab.",
    ) +
    `<div class="tiles">${entries(db.skills)
      .map(
        ([
          k,
          v,
        ]) => `<section class="panel pad"><div class="row"><h2>${label(k)}</h2><div class="grow"></div><label class="row"><input type="checkbox" value="${esc(k)}" ${active.includes(k) ? "checked" : ""}>Enabled</label></div>
 <p>${esc(v.description)}</p>${details("Read guide", v.guide)}</section>`,
      )
      .join("")}</div>`;
  all(".tiles input").forEach(
    (el) =>
      (el.onchange = () => {
        active = all(".tiles input:checked").map((x) => x.value);
        sessionStorage.skills = JSON.stringify(active);
      }),
  );
}
const launcherFor = (os) => (os === "Windows" ? ".\\cad.cmd" : "./cad");
function hardwarePanel(data) {
  const { os, cpu, ram, gpus, vulkan } = data.inventory;
  const memory = (n) =>
    Number.isFinite(n) ? (n / 1024).toFixed(1) + " GiB" : "Unknown";
  const graphics = gpus.length
    ? table(
        ["Graphics adapter", "VRAM", "Driver"],
        gpus.map((g) => [
          g.model || "Unknown",
          memory(g.vram_mib),
          g.driver || "Unknown",
        ]),
      )
    : "<p>No graphics adapters reported.</p>";
  const adapters = vulkan.devices?.map((d) =>
    [d.model, d.api_version].filter(Boolean).join(" · "),
  );
  const system = facts({
    System: os === "Darwin" ? "macOS" : os || "Unknown",
    Processor: cpu.model || "Unknown",
    "Cores / threads": `${cpu.physical_cores ?? "—"} / ${cpu.logical_cores ?? "—"}`,
    "RAM available / total": `${ram.available_estimate ? "≈ " : ""}${memory(ram.available_mib)} / ${memory(ram.total_mib)}`,
    "Vulkan runtime": vulkan.version || "Unknown",
    "Vulkan devices": adapters?.join(", ") || (vulkan.available === false ? "None detected" : "Unknown"),
  });
  const launcher = launcherFor(os);
  const advice = data.blender
    ? `To test devices and save the selection, run <code>${launcher} hardware-probe --save</code> in the checkout, then inspect again.`
    : `Blender was not found. Check the installation with <code>${launcher} doctor --profile render</code>.`;
  const verified = data.current && data.tests[data.selected]?.ok;
  const renderer = facts({
    "Stock Blender": data.blender ? data.version || "Detected" : "Missing",
    "Cycles device": data.blender ? data.selected || "Unknown" : "Unavailable",
    "Render check": verified ? "Verified" : "No current verification",
    ...(data.vulkan_test && {
      "EEVEE Vulkan": data.vulkan_test.ok
        ? "Verified on " + data.vulkan_test.model
        : "Unverified",
    }),
    ...(data.current && {
      "Checked at": data.verified_at || "Unknown",
      Engines: data.engines.join(", ") || "Unknown",
    }),
  });
  const checks = data.current
    ? entries(data.tests).map(([backend, result]) => [
        backend,
        data.devices[backend]?.join(", ") || "—",
        result.ok ? "Passed" : result.error || "Failed",
        result.ok ? result.iteration_ms ?? "—" : "—",
      ])
    : [];
  return `<div class="tiles"><div><h3>This computer</h3>${system}${graphics}</div>
 <div><h3>Project renders</h3>${renderer}<p>${advice}</p></div></div>
 ${checks.length ? table(["Cycles backend", "Devices", "Render check", "Iteration (ms)"], checks) : ""}`;
}
function capabilityPanel(data, estimates) {
  const { capabilities: c, resources: r, recommend: plan } = data;
  const list = (items) => items.map((s) => `<p>${esc(s)}</p>`).join("");
  const percent = (n) => (Number.isFinite(n) ? n.toFixed(1) + "%" : "Unknown");
  const mib = (n) =>
    Number.isFinite(n) ? n.toLocaleString() + " MiB" : "Unknown";
  const availability = facts({
    "CPU use": percent(r.cpu_percent),
    "RAM available / total": `${mib(r.ram_available_mib)} / ${mib(r.ram_total_mib)}`,
    "RAM use": percent(r.ram_used_percent),
    "Disk free": mib(r.disk_free_mib),
    "Temporary space free": mib(r.temp_free_mib),
    "VRAM free": mib(r.gpu_free_mib),
    "GPU use": percent(r.gpu_used_percent),
  });
  const advice = facts({
    "Suggested parallel jobs": plan.max_jobs,
    ...(plan.renderer && { "Suggested renderer": plan.renderer }),
    "Capability store": c.store,
    "Renderer setting": c.mode,
    "Selected device": c.selected,
    "Verified backends": (c.current && c.verified.join(", ")) || "None",
    "EEVEE Vulkan": c.current && c.vulkan_verified ? "Verified" : "Unverified",
  });
  const software = entries(data.inventory.software).map(([name, app]) => [
    name,
    app.installed ? "Detected" : "Not found",
    app.version || "—",
    app.matches_pin == null ? "—" : app.matches_pin ? "Yes" : "No",
  ]);
  const measurement = (n) => (Number.isFinite(n) ? +n.toFixed(1) : "—");
  const history = data.benchmarks.items.map((item) => [
    item.recorded_at.slice(0, 19).replace("T", " "),
    item.backend,
    item.kind === "probe" ? "Probe" : `${item.pairs}/${item.requested} pairs`,
    item.ok ? "Passed" : "Failed",
    item.current ? "Current" : "Historical",
    measurement(item.preview_ms),
    measurement(item.iteration_ms),
    Number.isFinite(item.iteration_change_percent)
      ? percent(item.iteration_change_percent)
      : "—",
    measurement(item.peak_ram_mib),
    measurement(item.peak_vram_mib),
  ]);
  const columns = [
    "Recorded (UTC)", "Backend", "Test", "Result", "Evidence", "Preview (ms)",
    "Iteration (ms)", "Iteration vs CPU", "Peak RSS (MiB)", "Peak VRAM (MiB)",
  ];
  const launcher = launcherFor(data.inventory.os);
  const command = [
    launcher,
    "machine recommend",
    plan.task,
    ...entries(estimates).map(([k, n]) => `--${k.replace("_", "-")} ${n}`),
  ].join(" ");
  return `<div class="tiles"><div>
 <h3>${label(plan.task)} <span class="tag ${plan.status === "ready" ? "good" : ""}">${plan.status === "check" ? "Needs review" : label(plan.status)}</span></h3>
 ${list(plan.reasons)}${advice}
 ${plan.next_steps.length ? "<h3>Next steps</h3>" + list(plan.next_steps) : ""}
 </div><div><h3>Available resources</h3>${availability}
 ${data.limitations.items.length ? "<h3>Limitations</h3>" + list(data.limitations.items) : ""}
 </div></div>
 <h3>Render history</h3>
 ${history.length ? table(columns, history) +
   "<p>Campaign times are medians of passing pairs. A negative change means a faster edit, save and render cycle than on CPU. Peak RSS measures process memory. Historical results cannot verify a device.</p>"
   : "<p>No local measurements recorded.</p>"}
 <details><summary>Software inventory</summary>${table(["Tool", "Installation", "Version", "Matches pin"], software)}</details>
 ${details("Repeat this check from the command line", command)}
 ${["missing", "stale"].includes(c.store) ? `<p>To update the local record, run <code>${launcher} machine refresh</code> in the checkout.</p>` : ""}`;
}
function queuePanel({ items, counts }, demo) {
  if (demo)
    return "<p>No demo jobs. Open <code>cad app</code> in the intended workspace to inspect its private queue.</p>";
  if (!items.length)
    return "<p>No jobs in this workspace. Use <code>cad jobs list</code> to check from the command line.</p>";
  const positions = new Map(items.map((job, i) => [job.id, i]));
  const previous = (id) => {
    if (!id) return "";
    const link = positions.has(id)
      ? `<button type="button" data-attempt="${positions.get(id)}" aria-label="Show previous attempt ${esc(id)}">${esc(id)}</button>`
      : `<code>${esc(id)}</code>`;
    return `<small>Retry of ${link}</small>`;
  };
  const when = (time) => esc(time.slice(0, 19).replace("T", " "));
  const rows = items.map((job) => {
    const task = [label(job.task), esc(job.study), job.native && "Native"]
      .filter(Boolean).join(" · ");
    const estimates = [job.ram_mib, job.vram_mib, job.disk_mib]
      .map((n) => esc(n ?? "—")).join(" / ");
    return `<tr tabindex="-1">
 <td><code>${esc(job.id)}</code>${previous(job.retry_of)}</td>
 <td><strong>${esc(job.project)}</strong><small>${task}</small></td>
 <td><span class="tag ${job.status === "succeeded" ? "good" : ""}">${label(job.status)}</span>
 ${job.reason ? `<p>${esc(job.reason)}</p>` : ""}</td>
 <td>${esc(job.renderer || "—")}${job.cpu ? "<small>CPU requested</small>" : ""}
 ${job.recorded_renderer ? `<small>Verified ${esc(job.recorded_renderer)}</small>` : ""}</td>
 <td>${estimates}</td>
 <td>${when(job.updated)}<small>Created ${when(job.created)}</small></td>
 <td>${Number.isFinite(job.elapsed_s) ? job.elapsed_s.toFixed(1) : "—"}</td>
 </tr>`;
  });
  return `${facts(counts)}
 <p>Showing ${items.length} recent jobs. A dash means no value was recorded.</p>
 <div class="scroll"><table aria-label="Recent local jobs"><thead><tr>
 <th>Job ID</th><th>Project and task</th><th>Status and reason</th><th>Approved renderer</th>
 <th>RAM / VRAM / disk estimates (MiB)</th><th>Updated (UTC)</th><th>Elapsed (s)</th>
 </tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}
function fmtCloudSeconds(s) {
  if (!Number.isFinite(s)) return "—";
  const rounded = Math.max(0, Math.round(s));
  if (rounded < 60) return `${rounded}s`;
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return secs ? `${mins}m ${secs}s` : `${mins}m`;
}
function cloudOverrunBadge(level) {
  if (level === "critical" || level === "hard_timeout")
    return '<span class="tag cloudCritTag">Critical</span>';
  if (level === "warning")
    return '<span class="tag cloudWarnTag">Warning</span>';
  if (level === "notice")
    return '<span class="tag cloudNoticeTag">Notice</span>';
  return '<span class="tag good">OK</span>';
}
function cloudStatusBadge(status) {
  if (status === "succeeded" || status === "staged" || status === "submitted")
    return `<span class="tag good">${label(status)}</span>`;
  if (
    ["failed", "timed_out", "hung_killed", "rejected", "cancelled"].includes(
      status,
    )
  )
    return `<span class="tag cloudCritTag">${label(status)}</span>`;
  if (status === "running")
    return `<span class="tag cloudRunTag">${label(status)}</span>`;
  if (status === "approved")
    return `<span class="tag cloudApprovedTag">${label(status)}</span>`;
  return `<span class="tag">${label(status)}</span>`;
}
function cloudSpecSummary(job) {
  if (job.task === "simulation") {
    const bits = [label(job.study || "structural"), job.compute || job.gpu_tier];
    if (job.native) bits.push("Native");
    if (job.spot) bits.push("Spot");
    return esc(bits.join(" · "));
  }
  const res = Array.isArray(job.size) ? job.size.join("×") : "640×400";
  const bits = [
    job.device || "OPTIX",
    `${res} @ ${job.samples ?? 24}`,
  ];
  if (job.high_mem) bits.push("High-mem");
  if (job.spot) bits.push("Spot");
  if (job.assembly) bits.push("Assembly");
  if (job.framing) bits.push("Framing");
  return esc(bits.join(" · "));
}
function renderCloudReadiness(statusData) {
  if (!statusData || statusData.demo) return "";
  const tools = statusData.tools || {};
  const toolChip = (key, name) => {
    const info = tools[key] || {};
    const ok = Boolean(info.available);
    return `<span class="capChip cloudReadyChip ${ok ? "status-ready" : ""}">
      <strong>${esc(name)}</strong>
      <span class="tag ${ok ? "good" : ""}">${ok ? "Ready" : "Not found"}</span>
    </span>`;
  };
  const providers = statusData.providers || {};
  const colabNote = providers.colab?.note || "";
  const gcpNote = providers["gcp-batch"]?.note || "";
  return `<div class="cloudReadinessRow">
    ${toolChip("colab", "colab")}
    ${toolChip("gcloud", "gcloud")}
    ${toolChip("uv", "uv")}
    <span class="capChip cloudReadyChip status-ready">
      <strong>${statusData.wsl_required ? "WSL required" : "No WSL required"}</strong>
      <span class="tag good">${esc(statusData.platform || "Native")}</span>
    </span>
  </div>
  <details class="cloudNotes"><summary>Provider &amp; GPU tier details</summary>
    <p><strong>Google Colab:</strong> ${esc(colabNote)} <code>${esc(providers.colab?.install_hint || "uv tool install google-colab-cli")}</code></p>
    <p><strong>Cloud Batch:</strong> ${esc(gcpNote)} <code>${esc(providers["gcp-batch"]?.install_hint || "gcloud auth login")}</code></p>
  </details>`;
}
function renderCloudAlertsBanner(alerts) {
  const unacked = (alerts || []).filter((a) => !a.acknowledged);
  if (!unacked.length) return "";
  const rows = unacked
    .map(
      (a) => `<div class="cloudAlertRow">
        <div class="row">
          <span class="tag ${a.severity === "critical" ? "cloudCritTag" : "cloudWarnTag"}">${esc(a.severity)} · ${label(a.kind)}</span>
          <code>${esc(a.job_id)}</code>
          <span class="grow">${esc(a.message)}</span>
          <small>${esc((a.created || "").slice(0, 19).replace("T", " "))}</small>
          <button type="button" data-ack-alert="${esc(a.id)}">Acknowledge</button>
        </div>
      </div>`,
    )
    .join("");
  return `<div class="cloudAlertsBanner" role="alert">
    <div class="row">
      <h3>Overrun &amp; Watchdog Alerts (${unacked.length})</h3>
      <div class="grow"></div>
      ${btn("ackAllCloudAlerts", "Acknowledge All", "check")}
    </div>
    ${rows}
  </div>`;
}
function renderCloudPendingCards(items) {
  const pending = (items || []).filter((j) => j.status === "pending_approval");
  if (!pending.length) return "";
  const cards = pending
    .map((j) => {
      const ai = j.requested_by === "ai";
      return `<article class="cloudPendingCard ${ai ? "isAi" : ""}">
        <div class="row">
          <span class="tag ${ai ? "cloudAiTag" : "good"}">${ai ? "Requested by AI" : "Requested by Human"}</span>
          <span class="tag">${esc(j.provider)} · ${esc(j.gpu_tier)}</span>
          <span class="tag">${label(j.task)}</span>
        </div>
        <div class="row cloudPendingHead">
          <strong>${esc(j.project)}</strong>
          <code>${esc(j.id)}</code>
        </div>
        <dl>
          <div><dt>Spec</dt><dd>${cloudSpecSummary(j)}</dd></div>
          <div><dt>Revision</dt><dd><code>${esc(j.revision || "—")}</code>${j.source_sha256 ? ` <small>(${esc(j.source_sha256.slice(0, 12))})</small>` : ""}</dd></div>
          <div><dt>Expected / Warn</dt><dd>${fmtCloudSeconds(j.expected_s)} / ${fmtCloudSeconds(j.warn_s)}</dd></div>
          <div><dt>Critical / Hard-kill</dt><dd>${fmtCloudSeconds(j.critical_s)} / ${fmtCloudSeconds(j.hard_timeout_s)}</dd></div>
        </dl>
        <div class="actions">
          <button type="button" class="primary" data-verify-cloud="${esc(j.id)}">${icon("check")}Verify &amp; Approve</button>
          <button type="button" data-reject-cloud="${esc(j.id)}">${icon("close")}Reject</button>
        </div>
      </article>`;
    })
    .join("");
  return `<div class="cloudPendingSection">
    <h3>Pending Human Verification (${pending.length})</h3>
    <div class="cloudPendingGrid">${cards}</div>
  </div>`;
}
function renderCloudJobsTable(items) {
  if (!items.length)
    return "<p>No cloud GPU jobs recorded in this workspace yet.</p>";
  const when = (time) => (time ? esc(time.slice(0, 19).replace("T", " ")) : "—");
  const rows = items.map((job) => {
    const ai = job.requested_by === "ai";
    const canRun = job.status === "approved";
    const canKill = job.status === "running" || Boolean(job.session_active);
    const canPreview =
      job.status === "succeeded" &&
      job.task === "studio_render" &&
      Boolean(job.receipt?.output_name);
    const canRepropose = [
      "failed",
      "cancelled",
      "rejected",
      "timed_out",
      "hung_killed",
    ].includes(job.status);
    const batchJobId = job.receipt?.batch_job_id;
    const gcsOutputUri = job.receipt?.gcs_output_uri;
    const actionHtml = [
      canRun
        ? `<button type="button" class="primary cloudRowBtn" data-run-cloud="${esc(job.id)}">Run Approved</button>`
        : "",
      canPreview
        ? `<button type="button" class="cloudRowBtn" data-preview-cloud="${esc(job.id)}">Preview renders</button>`
        : "",
      canRepropose
        ? `<button type="button" class="cloudRowBtn" data-repropose-cloud="${esc(job.id)}">Re-propose</button>`
        : "",
      canKill
        ? `<button type="button" class="cloudRowBtn removeKey" data-kill-cloud="${esc(job.id)}">Kill &amp; Stop GPU</button>`
        : "",
    ]
      .filter(Boolean)
      .join(" ");
    return `<tr>
      <td><code>${esc(job.id)}</code><strong>${esc(job.project)}</strong><small>${label(job.task)} · ${cloudSpecSummary(job)}</small></td>
      <td><span class="tag ${ai ? "cloudAiTag" : "good"}">${ai ? "AI" : "Human"}</span>${job.approved_by ? `<small>By ${esc(job.approved_by)}</small>` : ""}</td>
      <td>${cloudStatusBadge(job.status)}${batchJobId ? `<small${gcsOutputUri ? ` title="${esc(gcsOutputUri)}"` : ""}>Batch: <code>${esc(batchJobId)}</code></small>` : ""}${job.error ? `<p class="problem">${esc(job.error)}</p>` : job.rejected_reason ? `<p>${esc(job.rejected_reason)}</p>` : ""}</td>
      <td>${esc(job.provider)} · <strong>${esc(job.gpu_tier)}</strong>${job.session_active ? `<small>Session active: <code>${esc(job.session_id || "colab")}</code></small>` : ""}</td>
      <td>${fmtCloudSeconds(job.elapsed_s)} / ${fmtCloudSeconds(job.expected_s)}<small>Updated ${when(job.updated)}</small></td>
      <td>${cloudOverrunBadge(job.overrun_level)}</td>
      <td>${esc(job.progress_stage || "—")}${job.last_heartbeat ? `<small>HB ${when(job.last_heartbeat)}</small>` : ""}</td>
      <td><div class="cloudRowActions">${actionHtml || (job.status === "pending_approval" ? "<small>Verify above</small>" : "—")}</div></td>
    </tr>`;
  });
  return `<h3>Active &amp; Recent Cloud Jobs</h3>
    <div class="scroll"><table aria-label="Cloud GPU jobs"><thead><tr>
      <th>Job ID &amp; project</th><th>Requested by</th><th>Status</th><th>Provider / GPU</th>
      <th>Elapsed / expected</th><th>Overrun</th><th>Progress stage</th><th>Actions</th>
    </tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}
function openCloudApproveDialog(job, gpuTiers, onApproved) {
  if (dialog.open) dialog.close();
  dialog.classList.remove("cloudPreviewDialog");
  const tierInfo = gpuTiers?.[job.gpu_tier];
  const directSpend = job.provider === "colab" && job.task === "studio_render";
  dialog.innerHTML = `<form id="cloudApproveForm">
    <div class="row"><h2>Verify &amp; Approve Cloud GPU Job</h2><div class="grow"></div>${tiny("cancelCloudApproveTop", "Close", "close")}</div>
    <p><span class="tag ${job.requested_by === "ai" ? "cloudAiTag" : "good"}">${job.requested_by === "ai" ? "Requested by AI" : "Requested by Human"}</span>
    <strong>${esc(job.project)}</strong> · <code>${esc(job.id)}</code></p>
    <p class="notice">${directSpend
      ? "Approving unlocks dispatch on Google Colab, which consumes Colab compute units until the render completes or the watchdog stops the runtime."
      : "This provider/task stages a hash-pinned offline kit locally; no cloud charges occur until you submit the staged bundle manually."}</p>
    ${facts({
      Task: label(job.task),
      Provider: job.provider,
      "GPU tier": tierInfo ? `${job.gpu_tier} (${tierInfo.vram_gib} GiB VRAM)` : job.gpu_tier,
      Spec: cloudSpecSummary(job),
      Revision: `${job.revision || "—"}${job.source_sha256 ? ` (${job.source_sha256.slice(0, 12)})` : ""}`,
      "Expected / Notice": `${fmtCloudSeconds(job.expected_s)} / ${fmtCloudSeconds(job.notice_s)}`,
      "Warning / Critical": `${fmtCloudSeconds(job.warn_s)} / ${fmtCloudSeconds(job.critical_s)}`,
      "Hard-kill / Heartbeat": `${fmtCloudSeconds(job.hard_timeout_s)} / ${fmtCloudSeconds(job.heartbeat_timeout_s)}`,
    })}
    ${tierInfo ? `<p>${esc(tierInfo.summary)}</p>` : ""}
    <div class="cloudCodeBox">Verification code: <code>${esc(job.approval_code || "")}</code></div>
    <label>Enter verification code<input id="cloudApprovalCodeInput" required autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="Type ${esc(job.approval_code || "")}"></label>
    <label class="row rememberRow"><input type="checkbox" id="cloudApproveConfirm" required><span>I reviewed the GPU tier, watchdog timeouts, and project revision, and approve this job.</span></label>
    <p id="dialogError" role="alert"></p>
    <div class="row dialogActions">
      ${btn("cancelCloudApprove", "Cancel")}
      <button type="submit" id="confirmCloudApprove" class="primary">${icon("check")}Approve Cloud Job</button>
    </div>
  </form>`;
  click("#cancelCloudApproveTop", () => dialog.close());
  click("#cancelCloudApprove", () => dialog.close());
  $("#cloudApproveForm").onsubmit = task(async (e) => {
    e.preventDefault();
    const code = $("#cloudApprovalCodeInput").value.trim();
    if (!code || code !== job.approval_code) {
      $("#dialogError").textContent = "Enter the exact verification code shown above.";
      $("#cloudApprovalCodeInput").focus();
      return;
    }
    const submitBtn = $("#confirmCloudApprove");
    submitBtn.disabled = true;
    try {
      await api("cloud-jobs", {
        action: "approve",
        job_id: job.id,
        approval_code: code,
      });
      dialog.close();
      toast(`Approved cloud job ${job.id}.`);
      await onApproved();
    } finally {
      if (submitBtn.isConnected) submitBtn.disabled = false;
    }
  });
  dialog.showModal();
  $("#cloudApprovalCodeInput").focus();
}
function openCloudRejectDialog(job, onRejected) {
  if (dialog.open) dialog.close();
  dialog.classList.remove("cloudPreviewDialog");
  dialog.innerHTML = `<form id="cloudRejectForm">
    <div class="row"><h2>Reject Cloud GPU Job</h2><div class="grow"></div>${tiny("cancelCloudRejectTop", "Close", "close")}</div>
    <p>Reject <strong>${esc(job.project)}</strong> (<code>${esc(job.id)}</code>) without running or spending credits.</p>
    <label>Reason (optional)<input id="cloudRejectReason" maxlength="300" placeholder="Rejected by operator"></label>
    <p id="dialogError" role="alert"></p>
    <div class="row dialogActions">
      ${btn("cancelCloudReject", "Cancel")}
      <button type="submit" id="confirmCloudReject" class="primary">Reject Job</button>
    </div>
  </form>`;
  click("#cancelCloudRejectTop", () => dialog.close());
  click("#cancelCloudReject", () => dialog.close());
  $("#cloudRejectForm").onsubmit = task(async (e) => {
    e.preventDefault();
    const reason = $("#cloudRejectReason").value.trim();
    const submitBtn = $("#confirmCloudReject");
    submitBtn.disabled = true;
    try {
      await api("cloud-jobs", {
        action: "reject",
        job_id: job.id,
        reason,
      });
      dialog.close();
      toast(`Rejected cloud job ${job.id}.`);
      await onRejected();
    } finally {
      if (submitBtn.isConnected) submitBtn.disabled = false;
    }
  });
  dialog.showModal();
  $("#cloudRejectReason").focus();
}
function openCloudPreviewDialog(data) {
  if (dialog.open) dialog.close();
  const fmtMs = (ms) =>
    Number.isFinite(ms)
      ? ms >= 1000
        ? `${(ms / 1000).toFixed(2)} s`
        : `${Math.round(ms)} ms`
      : "—";
  const gpuInfo = data.gpu_info;
  const gpuModel =
    typeof gpuInfo === "string"
      ? gpuInfo
      : gpuInfo?.gpu || gpuInfo?.name || "—";
  const metrics = data.metrics || {};
  const peakVram = Number.isFinite(metrics.used_mib)
    ? Number.isFinite(gpuInfo?.vram_mib)
      ? `${Math.round(metrics.used_mib)} / ${Math.round(gpuInfo.vram_mib)} MiB`
      : `${Math.round(metrics.used_mib)} MiB`
    : Number.isFinite(gpuInfo?.vram_mib)
      ? `${Math.round(gpuInfo.vram_mib)} MiB total`
      : "—";
  const resText = Array.isArray(data.size)
    ? `${data.size.join(" × ")} @ ${data.samples ?? "—"} samples`
    : "—";
  const checkBadges = entries(data.checks || {})
    .map(
      ([key, passed]) =>
        `<span class="tag ${passed ? "good" : "cloudCritTag"}">${label(key)}: ${passed ? "Pass" : "Fail"}</span>`,
    )
    .join("");
  const heroSrc = String(data.hero_data_url || "").startsWith(
    "data:image/png;base64,",
  )
    ? esc(data.hero_data_url)
    : "";
  const detailSrc = String(data.detail_data_url || "").startsWith(
    "data:image/png;base64,",
  )
    ? esc(data.detail_data_url)
    : "";

  dialog.classList.add("cloudPreviewDialog");
  dialog.addEventListener(
    "close",
    () => dialog.classList.remove("cloudPreviewDialog"),
    { once: true },
  );
  dialog.innerHTML = `<div class="row cloudPreviewHeader">
      <div>
        <h2>Cloud Studio Render Preview</h2>
        <p class="cloudPreviewSub"><strong>${esc(data.project)}</strong> · <code>${esc(data.job_id)}</code> · <code>${esc(data.output_name)}</code></p>
      </div>
      <div class="grow"></div>
      ${tiny("closeCloudPreviewTop", "Close", "close")}
    </div>
    ${facts({
      "GPU model": gpuModel,
      Backend: data.device || "—",
      Resolution: resText,
      "First render": fmtMs(metrics.first_render),
      "Warm render": fmtMs(metrics.warm_render),
      "Peak VRAM": peakVram,
    })}
    ${checkBadges ? `<div class="cloudPreviewChecks" aria-label="Render checks">${checkBadges}</div>` : ""}
    <div class="cloudPreviewGrid">
      <figure class="cloudPreviewFigure">
        <figcaption>Hero view (<code>hero.png</code>)</figcaption>
        <img src="${heroSrc}" alt="Hero studio render">
      </figure>
      <figure class="cloudPreviewFigure">
        <figcaption>Detail view (<code>detail.png</code>)</figcaption>
        <img src="${detailSrc}" alt="Detail studio render">
      </figure>
    </div>
    <div class="row dialogActions">
      ${btn("closeCloudPreview", "Close")}
    </div>`;
  click("#closeCloudPreviewTop", () => dialog.close());
  click("#closeCloudPreview", () => dialog.close());
  dialog.showModal();
}
function fleet() {
  const ticket = generation;
  const projectNames = (db.projects || [])
    .filter((p) => p.kind !== "unknown")
    .map((p) => p.name);
  const defaultProject =
    projectNames.includes(current?.name) ? current.name : projectNames[0] || "";
  const studyOptions = [
    "structural",
    "optimization",
    "motion",
    "airflow",
    "thermal",
    "energy",
    "solid_thermal",
    "circuit",
  ];
  screen.innerHTML =
    title(
      "Fleet",
      "Compare station checks across computers using portable JSON reports.",
      btn("scan", "Check this computer", "refresh", "primary"),
    ) +
    `<section class="panel pad"><h2>Installation reports</h2><p>Use a fresh report on each computer. Imported reports stay in memory until the tab closes.</p>
 <div class="actions"><label class="import">Import reports<input type="file" id="import" accept=".json" multiple></label>${btn("clear", "Clear")}</div>
 <div id="stations"></div></section>
 <section class="panel pad" id="cloudGpuSection"><div class="row"><div><h2>Cloud GPU Compute</h2>
 <p>Approval-gated Colab &amp; Cloud Batch workflows with watchdog overrun protection. No WSL required.</p></div><div class="grow"></div>
 <div class="actions"><span id="cloudCuPill" class="tag cloudCuPill" hidden aria-live="polite"></span>${btn("checkCloudUsage", "Check CU Balance", "engineering")}${btn("refreshCloudGpu", "Refresh", "refresh")}${btn("sweepCloudGpu", "Sweep Lingering", "close")}</div></div>
 <div id="cloudGpuLive" role="status">Loading cloud GPU status…</div>
 ${
   db.demo
     ? ""
     : `<form id="cloudProposeForm" class="cloudProposeForm">
       <h3>Propose Cloud GPU Job</h3>
       <div class="cloudFormGrid">
         <label>Project${projectNames.length ? select("cloudProject", projectNames, defaultProject, "Cloud job project") : '<select id="cloudProject" disabled><option value="">No projects</option></select>'}</label>
         <label>Task<select id="cloudTask" aria-label="Cloud task"><option value="studio_render">Studio render</option><option value="simulation">Simulation</option></select></label>
         <label>Provider<select id="cloudProvider" aria-label="Cloud provider"><option value="colab">Google Colab</option><option value="gcp-batch">Cloud Batch</option></select></label>
         <label>GPU tier<select id="cloudGpuTier" aria-label="GPU tier"><option value="T4">T4 (16 GiB)</option><option value="L4" selected>L4 (24 GiB)</option><option value="G4">G4 (48 GiB)</option><option value="A100">A100 (40 GiB)</option><option value="H100">H100 (80 GiB)</option><option value="CPU" hidden>CPU (Simulation)</option></select></label>
         <label class="cloudStudioField">Resolution<input id="cloudSize" list="cloudSizePresets" value="640x400" pattern="\\s*\\d+\\s*[xX]\\s*\\d+\\s*" required><datalist id="cloudSizePresets"><option value="640x400"><option value="1280x800"><option value="1920x1080"><option value="3840x2160"></datalist></label>
         <label class="cloudStudioField">Samples<input id="cloudSamples" type="number" min="8" max="1024" step="1" value="24" required></label>
         <label class="cloudSimField" hidden>Study${select("cloudStudy", studyOptions, "structural", "Simulation study")}</label>
         <label>Expected minutes (optional)<input id="cloudExpectedMinutes" type="number" min="1" max="180" step="1" placeholder="Auto"></label>
       </div>
       <div class="row cloudFormFooter">
         <label class="row cloudSimField" hidden><input type="checkbox" id="cloudNative"><span>Native solver</span></label>
         <div class="grow"></div>
         <button type="submit" id="proposeCloudBtn" class="primary" ${projectNames.length ? "" : "disabled"}>Propose Cloud GPU Job</button>
       </div>
     </form>`
 }</section>
 <section class="panel pad"><div class="row"><h2>Local job queue</h2><div class="grow"></div>
 ${btn("refreshJobs", "Refresh queue", "refresh")}</div>
 <p>${db.demo ? "Demo mode keeps the private queue hidden." : "Refresh to read up to 50 recent jobs in this workspace. Queue details stay out of installation reports."}</p>
 <div id="queueStatus" role="status"></div>
 <details><summary>Manage jobs from the command line</summary>
 <p>Check the active workspace with <code>cad workspace show</code>. Review the queue with <code>cad jobs list</code> and check availability with <code>cad jobs plan</code>.</p>
 <p>Use <code>cad jobs run</code> to process queued jobs. To retry an attempt, run <code>cad jobs retry ID</code> with its job ID. Add <code>--cpu</code> for a separate CPU render attempt.</p></details></section>
 <section class="panel pad"><div class="row"><h2>Hardware and rendering</h2><div class="grow"></div>
 ${btn("inspectHardware", "Inspect hardware", "fleet")}</div>
 <p>Read local hardware and saved Blender checks. These details stay out of installation reports.</p>
 <div id="hardwareStatus" role="status"></div></section>
 <section class="panel pad"><h2>Machine capabilities</h2>
 <p>Check this computer before starting a job. Enter optional estimates in MiB per job. This check runs no jobs and saves no data.</p>
 <div id="jobNeeds" class="actions"><label>Task${select("jobTask", db.tasks, "render", "Task")}</label>
 ${["RAM", "VRAM", "Disk"].map((name) =>
   `<label>${name} (MiB)<input name="${name.toLowerCase()}_mib" type="number" min="1" max="2147483647" step="1" inputmode="numeric"></label>`,
 ).join("")}
 ${btn("checkCapacity", "Check availability", "check")}</div>
 <div id="capabilityStatus" role="status"></div></section>`;
  let cloudStatusCache = null;
  const syncProposeFields = () => {
    const isSim = $("#cloudTask")?.value === "simulation";
    all(".cloudStudioField").forEach((el) => (el.hidden = isSim));
    all(".cloudSimField").forEach((el) => (el.hidden = !isSim));
    if ($("#cloudSize")) $("#cloudSize").disabled = isSim;
    if ($("#cloudSamples")) $("#cloudSamples").disabled = isSim;
    const cpuOpt = $('#cloudGpuTier option[value="CPU"]');
    if (cpuOpt) {
      cpuOpt.hidden = !isSim;
      if (!isSim && $("#cloudGpuTier").value === "CPU")
        $("#cloudGpuTier").value = "L4";
    }
  };
  if ($("#cloudTask")) {
    $("#cloudTask").onchange = syncProposeFields;
    syncProposeFields();
  }
  const loadCloudGpu = async () => {
    const liveEl = $("#cloudGpuLive");
    if (!liveEl || ticket !== generation) return;
    clearTimeout(timer);
    try {
      const [st, listData] = await Promise.all([
        cloudStatusCache
          ? Promise.resolve(cloudStatusCache)
          : api("cloud-jobs", { action: "status" }),
        api("cloud-jobs", { action: "list" }),
      ]);
      if (ticket !== generation || !liveEl.isConnected) return;
      if (st?.demo || listData?.demo || db.demo) {
        if ($("#sweepCloudGpu")) $("#sweepCloudGpu").disabled = true;
        if ($("#checkCloudUsage")) $("#checkCloudUsage").disabled = true;
        liveEl.innerHTML = note(
          "Demo mode keeps cloud GPU job management disabled. Open cad app in your personal workspace to propose, approve, and run cloud GPU jobs.",
        );
        return;
      }
      cloudStatusCache = st;
      if (Array.isArray(st?.studies) && $("#cloudStudy")) {
        const prev = $("#cloudStudy").value;
        $("#cloudStudy").innerHTML = st.studies
          .map(
            (s) =>
              `<option value="${esc(s)}" ${s === prev ? "selected" : ""}>${label(s)}</option>`,
          )
          .join("");
      }
      const items = listData.items || [];
      const alerts = listData.alerts || [];
      liveEl.innerHTML =
        renderCloudReadiness(st) +
        renderCloudAlertsBanner(alerts) +
        renderCloudPendingCards(items) +
        renderCloudJobsTable(items);

      const jobMap = new Map(items.map((j) => [j.id, j]));
      click("#ackAllCloudAlerts", async () => {
        const res = await api("cloud-jobs", {
          action: "ack-alert",
          ack_all: true,
        });
        toast(`Acknowledged ${res.acknowledged} alert(s).`);
        await loadCloudGpu();
      });
      liveEl.querySelectorAll("[data-ack-alert]").forEach((button) => {
        button.onclick = task(async () => {
          await api("cloud-jobs", {
            action: "ack-alert",
            alert_id: Number(button.dataset.ackAlert),
          });
          await loadCloudGpu();
        });
      });
      liveEl.querySelectorAll("[data-verify-cloud]").forEach((button) => {
        button.onclick = () => {
          const job = jobMap.get(button.dataset.verifyCloud);
          if (job)
            openCloudApproveDialog(job, st?.gpu_tiers, loadCloudGpu);
        };
      });
      liveEl.querySelectorAll("[data-reject-cloud]").forEach((button) => {
        button.onclick = () => {
          const job = jobMap.get(button.dataset.rejectCloud);
          if (job) openCloudRejectDialog(job, loadCloudGpu);
        };
      });
      liveEl.querySelectorAll("[data-run-cloud]").forEach((button) => {
        button.onclick = task(async () => {
          const jobId = button.dataset.runCloud;
          await api("cloud-jobs", { action: "run", job_id: jobId });
          toast(`Started cloud job ${jobId}.`);
          await loadCloudGpu();
        });
      });
      liveEl.querySelectorAll("[data-preview-cloud]").forEach((button) => {
        button.onclick = task(async () => {
          const jobId = button.dataset.previewCloud;
          const previewData = await api("cloud-jobs", {
            action: "preview",
            job_id: jobId,
          });
          openCloudPreviewDialog(previewData);
        });
      });
      liveEl.querySelectorAll("[data-repropose-cloud]").forEach((button) => {
        button.onclick = task(async () => {
          const job = jobMap.get(button.dataset.reproposeCloud);
          if (!job) return;
          const payload = {
            action: "propose",
            project: job.project,
            task: job.task,
            provider: job.provider,
          };
          if (job.task === "studio_render") {
            if (job.gpu_tier) payload.gpu_tier = job.gpu_tier;
            if (job.device) payload.device = job.device;
            if (job.size != null) payload.size = job.size;
            if (job.samples != null) payload.samples = job.samples;
            if (typeof job.assembly === "boolean")
              payload.assembly = job.assembly;
            if (typeof job.framing === "boolean") payload.framing = job.framing;
            if (typeof job.high_mem === "boolean")
              payload.high_mem = job.high_mem;
            if (typeof job.spot === "boolean") payload.spot = job.spot;
            if (job.auth) payload.auth = job.auth;
          } else {
            if (job.study) payload.study = job.study;
            if (job.compute || job.gpu_tier)
              payload.compute = job.compute || job.gpu_tier;
            if (typeof job.native === "boolean") payload.native = job.native;
            if (typeof job.spot === "boolean") payload.spot = job.spot;
          }
          if (Number.isInteger(job.expected_s) && job.expected_s >= 60) {
            payload.expected_s = job.expected_s;
          }
          const res = await api("cloud-jobs", payload);
          toast(
            `Re-proposed cloud job ${res.job.id} (pending human verification).`,
          );
          await loadCloudGpu();
        });
      });
      liveEl.querySelectorAll("[data-kill-cloud]").forEach((button) => {
        button.onclick = task(async () => {
          const jobId = button.dataset.killCloud;
          if (
            !confirm(
              `Stop any active remote GPU session and cancel cloud job ${jobId}?`,
            )
          )
            return;
          await api("cloud-jobs", { action: "kill", job_id: jobId });
          toast(`Stopped cloud job ${jobId}.`);
          await loadCloudGpu();
        });
      });

      if (items.some((j) => j.status === "running")) {
        timer = setTimeout(() => {
          if (ticket === generation && liveEl.isConnected) loadCloudGpu();
        }, 4000);
      }
    } catch (error) {
      if (ticket === generation && liveEl.isConnected)
        liveEl.innerHTML = note(error.message);
    }
  };
  click("#checkCloudUsage", async () => {
    const pill = $("#cloudCuPill");
    const res = await api("cloud-jobs", { action: "usage" });
    if (!pill || ticket !== generation) return;
    if (res?.available) {
      const bal = Number.isFinite(Number(res.balance_cu))
        ? Number(res.balance_cu).toFixed(2)
        : "—";
      const rate = Number.isFinite(Number(res.usage_rate_per_hr))
        ? Number(res.usage_rate_per_hr).toFixed(2)
        : "—";
      const activeCount = Number.isFinite(Number(res.active_assignments))
        ? Number(res.active_assignments)
        : 0;
      pill.className = "tag good cloudCuPill";
      pill.textContent = `${bal} CU · ${rate}/hr · ${activeCount} active`;
      pill.removeAttribute("title");
    } else {
      pill.className = "tag cloudCuPill isUnavailable";
      pill.textContent = res?.demo ? "Demo mode" : "CU unavailable";
      if (res?.error) {
        pill.title = res.error;
        toast(res.error);
      }
    }
    pill.hidden = false;
  });
  click("#refreshCloudGpu", async () => {
    cloudStatusCache = null;
    await loadCloudGpu();
  });
  click("#sweepCloudGpu", async () => {
    const res = await api("cloud-jobs", { action: "sweep" });
    const nSwept = (res.swept || []).length;
    const nStopped = (res.stopped_sessions || []).length;
    const nErr = (res.errors || []).length;
    toast(
      `Sweep complete: ${nSwept} lingering job(s), ${nStopped} session(s) stopped${nErr ? `, ${nErr} error(s)` : ""}.`,
    );
    await loadCloudGpu();
  });
  if ($("#cloudProposeForm")) {
    $("#cloudProposeForm").onsubmit = task(async (e) => {
      e.preventDefault();
      const form = e.currentTarget;
      if (!form.reportValidity()) return;
      const taskKind = $("#cloudTask").value;
      const payload = {
        action: "propose",
        project: $("#cloudProject").value,
        task: taskKind,
        provider: $("#cloudProvider").value,
      };
      if (taskKind === "studio_render") {
        payload.gpu_tier = $("#cloudGpuTier").value;
        payload.size = $("#cloudSize").value.trim();
        payload.samples = $("#cloudSamples").valueAsNumber;
      } else {
        payload.compute = $("#cloudGpuTier").value;
        payload.study = $("#cloudStudy").value;
        payload.native = $("#cloudNative").checked;
      }
      if ($("#cloudExpectedMinutes").value)
        payload.expected_minutes = $("#cloudExpectedMinutes").valueAsNumber;
      const submitBtn = $("#proposeCloudBtn");
      submitBtn.disabled = true;
      try {
        const res = await api("cloud-jobs", payload);
        toast(`Proposed cloud job ${res.job.id} (pending verification).`);
        await loadCloudGpu();
      } finally {
        if (submitBtn.isConnected) submitBtn.disabled = false;
      }
    });
  }
  loadCloudGpu();
  click("#refreshJobs", async () => {
    const panel = $("#queueStatus");
    panel.textContent = "Reading the queue…";
    try {
      panel.innerHTML = queuePanel(await api("jobs"), db.demo);
      const rows = panel.querySelectorAll("tbody tr");
      panel.querySelectorAll("[data-attempt]").forEach((button) => {
        button.onclick = () => {
          const row = rows[Number(button.dataset.attempt)];
          row.focus();
          row.scrollIntoView({ block: "center" });
        };
      });
    } catch (error) {
      panel.innerHTML = note(error.message);
    }
  });
  const results = $("#capabilityStatus");
  const fields = all("#jobNeeds select, #jobNeeds input");
  fields.forEach((field) => (field.oninput = () => results.replaceChildren()));
  click("#checkCapacity", async () => {
    const estimates = {};
    for (const input of all("#jobNeeds input")) {
      if (!input.reportValidity()) return;
      if (input.value) estimates[input.name] = input.valueAsNumber;
    }
    fields.forEach((field) => (field.disabled = true));
    results.textContent = "Checking this computer…";
    try {
      const data = await api("capabilities", {
        task: $("#jobTask").value,
        ...estimates,
      });
      results.innerHTML = capabilityPanel(data, estimates);
    } catch (error) {
      results.innerHTML = note(error.message);
    } finally {
      fields.forEach((field) => (field.disabled = false));
    }
  });
  click("#inspectHardware", async () => {
    const panel = $("#hardwareStatus");
    panel.textContent = "Reading local hardware…";
    try {
      panel.innerHTML = hardwarePanel(await api("hardware-info"));
    } catch (error) {
      panel.innerHTML = note(error.message);
    }
  });
  const show = async () => {
    if (!$("#stations")) return;
    $("#stations").innerHTML = reports
      .map(
        (
          r,
          i,
        ) => `<div class="stationRow"><strong>${esc(r.system)}</strong><span>v${esc(r.release)}</span><span>${esc(r.checked_utc)}</span>
   <span class="tag ${r.ok ? "good" : ""}">${r.ok ? "Passed" : "Check"}</span>${btn("report" + i, "JSON", "download")}</div>${details("Report " + (i + 1), r)}`,
      )
      .join("");
    reports.forEach((r, i) =>
      click("#report" + i, () =>
        download(
          "station-" + (i + 1) + ".json",
          new Blob([JSON.stringify(r, null, 2)], { type: "application/json" }),
        ),
      ),
    );
    if (reports.length >= 2) {
      const n = reports.length,
        r = await api("stations", { reports });
      if ($("#stations") && n === reports.length)
        $("#stations").insertAdjacentHTML(
          "beforeend",
          r.ok
            ? "<h3>All installation checks match.</h3>"
            : note(
                "Differences: " +
                  (r.differences.join(", ") || "none") +
                  ". Failed reports: " +
                  (r.failed_reports.join(", ") || "none"),
              ),
        );
    }
  };
  click("#scan", async () => {
    reports.unshift(await api("fleet"));
    await show();
  });
  click("#clear", () => {
    reports = [];
    return show();
  });
  $("#import").onchange = task(async (e) => {
    const files = [...e.target.files];
    e.target.value = "";
    if (!files.length) return;
    if (files.length + reports.length > 25 || files.some((f) => f.size > 60000))
      throw Error("Import up to 25 reports, maximum 60 KB each.");
    const data = await Promise.all(
      files.map(async (f) =>
        JSON.parse((await f.text()).replace(/^\uFEFF/, "")),
      ),
    );
    await api("stations", {
      reports: data.length === 1 ? [data[0], data[0]] : data,
    });
    reports.push(...data);
    await show();
  });
  return show();
}
window.addEventListener("beforeunload", (e) => {
  if (dirty) {
    e.preventDefault();
    e.returnValue = true;
  }
});
refresh().catch((e) => (screen.innerHTML = note(e.message)));

function visionComparison(summary) {
  // Keep small measured costs distinct from zero and unknown readings.
  const metric = (n) => (Number.isFinite(n) ? String(n) : "Unavailable");
  const measured = (n, places) =>
    Number.isFinite(n) && n >= 10 ** -places ? n.toFixed(places) : metric(n);
  const missing = [];
  const rows = summary.providers.map((p) => {
    const gaps = [];
    const model = p.model || "Unavailable";
    if (p.missing > 0) gaps.push(`${p.missing} missing`);
    if (p.failed > 0) gaps.push(`${p.failed} failed or timed out`);
    if (p.invalid > 0) gaps.push(`${p.invalid} invalid`);
    if (!Number.isFinite(p.median_seconds)) gaps.push("time unavailable");
    if (!Number.isFinite(p.peak_rss_mib)) gaps.push("memory unavailable");
    else if (p.rss_samples < p.total)
      gaps.push(`memory sampled for ${p.rss_samples} of ${p.total} attempts`);
    if (!Number.isFinite(p.cost_usd)) gaps.push("cost unavailable");
    if (gaps.length)
      missing.push(`${p.provider} · ${model} · ${gaps.join(", ")}`);
    let checks = p.passed ? "Passed" : "Did not pass";
    if (typeof p.passed !== "boolean") checks = "Unavailable";
    else if (p.missing > 0) checks = "Incomplete";
    return [
      p.provider,
      model,
      `${metric(p.completed)} / ${metric(p.total)}`,
      `${metric(p.correct)} / ${metric(p.fields)}`,
      metric(p.unknown),
      metric(p.missed),
      metric(p.false_positives),
      checks,
      p.citation_flags?.length ? p.citation_flags.join(", ") : "None recorded",
    ];
  });
  const columns = [
    "Provider", "Model", "Scored attempts", "Correct fields", "Unknown readings",
    "Missed defects", "False positives", "Numeric checks", "Disputed citations",
  ];
  const usage = summary.providers.map((p) => [
    p.provider, p.transport || "Unavailable", measured(p.median_seconds, 3),
    measured(p.peak_rss_mib, 1), metric(p.cost_usd),
  ]);
  const paired = summary.providers
    .filter((p) => p.provider !== "codex" && p.paired_fields > 0)
    .map((p) => [
      p.provider,
      `${metric(p.paired_fields)} / ${metric(p.fields)}`,
      p.comparable ? "Complete" : "Partial",
      p.gains.join(", ") || "None",
      p.regressions.join(", ") || "None",
    ]);
  return `<h3>Offline replay · ${label(summary.status)}</h3>
 ${rows.length ? table(columns, rows) : note("No provider results were recorded.")}
  <h3>Timing and resources</h3>
  ${table(["Provider", "Client", "Median (s)", "Peak RSS (MiB)", "Cost (USD)"], usage)}
  ${missing.length ? "<details><summary>Missing evidence and failed attempts</summary>" + missing.map(note).join("") + "</details>" : ""}
 ${paired.length ? `<details><summary>Paired fields against Codex</summary>
 <p>Only fields scored for both providers contribute to gains and regressions.</p>
 ${table(["Provider", "Paired fields", "Coverage", "Gains", "Regressions"], paired)}</details>` : ""}
 ${summary.notes.map((s) => `<p>${esc(s)}</p>`).join("")}`;
}

function bindVisionComparison() {
  const input = $("#visionFile");
  const panel = $("#visionStatus");
  input.onchange = task(async () => {
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    input.disabled = true;
    panel.textContent = "Replaying the vision report locally…";
    try {
      if (file.size > 1048576)
        throw Error("Choose a vision report up to 1 MiB.");
      const text = new TextDecoder("utf-8", { fatal: true }).decode(
        await file.arrayBuffer(),
      );
      if (!panel.isConnected) return;
      const summary = await api("vision-comparison", { text });
      panel.innerHTML = visionComparison(summary);
    } catch (error) {
      panel.innerHTML = note(error.message);
    } finally {
      input.disabled = false;
    }
  });
}

// Six-challenge reports live in the authenticated server session.
let selectedRun, baselineRun;
async function benchmarks(ticket) {
  const request = (action, params = {}) =>
    api("benchmark", { action, ...params });
  const live = () => generation === ticket;
  const get = (action, params = {}) =>
    request(action, { id: selectedRun, ...params });
  const data = await request("catalog");
  if (!live()) return;
  const { runs, tasks: cases } = data;
  if (!runs.some((x) => x.id === selectedRun)) selectedRun = runs.at(-1)?.id;
  if (!runs.some((x) => x.id === baselineRun)) baselineRun = runs[0]?.id;
  const options = (id, name, chosen) =>
    `<select id="${id}" aria-label="${name}">${runs.map((r) => `<option value="${esc(r.id)}" ${r.id === chosen ? "selected" : ""}>${esc([r.agent, r.model, r.trial, r.id.slice(0, 6)].join(" · "))}</option>`).join("")}</select>`;
  screen.innerHTML =
    title(
      "Agent benchmarks",
      `Six CAD challenges · ${esc(data.suite)} · Independent of your project files`,
      btn("pack", "Challenge pack", "download"),
    ) +
    `<section class="panel pad benchIntro"><div><h2>Test a new agent or skill</h2>
 <p>Give each participant the same pack. Load a completed submission to regenerate its designs or open a saved result.</p></div>
 <div class="actions">${btn("control", "Run reference", "check")}<label class="import">Load JSON<input id="entry" type="file" accept=".json" aria-label="Load a benchmark submission or report"></label></div></section>
 <div id="benchStatus" role="status"></div>
 <section class="panel pad">
 <div class="benchIntro"><div><div class="row"><h2>Vision comparison</h2><span class="tag">Experimental</span></div>
 <p>Replay a local drawing qualification report.json up to 1 MiB. This offline check contacts no providers and saves no report.</p></div>
 <label class="import">Load vision report<input id="visionFile" type="file" accept=".json" aria-label="Load vision report"></label></div>
 <div id="visionStatus" role="status"></div>
 <details><summary>Offline qualification commands</summary>
 <p>Prepare the public drawings, then score collected attempts. Use separate new output folders outside the checkout.</p>
 <pre>cad ai qualify pack --output NEW_DIRECTORY
cad ai qualify run FOLDER --output NEW_DIRECTORY</pre></details>
 </section>
 ${
   !runs.length
     ? `<div class="tiles">${entries(cases)
         .map(
           ([k, v], i) =>
             `<section class="panel pad"><small>0${i + 1} / ${label(k)}</small><h2>${esc(v.title)}</h2><p>${esc(v.prompt)}</p></section>`,
         )
         .join("")}</div>`
     : `<section class="panel pad benchHead"><div class="row">${options("runSelect", "Selected run", selectedRun)}<span class="grow"></span>${btn("saveBench", "Save JSON", "download")}${btn("htmlBench", "HTML report", "download")}${btn("replay", "Recheck", "refresh")}</div>
 <div id="benchmarkResult"></div></section>
 <section class="panel pad"><h2>Compare trials</h2><p>Choose a baseline. Rankings require six passes, visual scores, elapsed time and cost. Save reports before clearing this session.</p>
 <div class="actions">${options("baseRun", "Baseline run", baselineRun)}${runs.length > 1 ? btn("compareBench", "Save comparison", "download") : ""}${btn("clearBench", "Clear session")}</div><div id="benchmarkDiff"></div></section>
 <div id="reviewSheets"></div>`
 }
 `;
  async function perform(operation) {
    const status = $("#benchStatus");
    status.textContent = "Checking entries against the workshop engine…";
    $("#control").disabled = $("#entry").disabled = true;
    try {
      const r = await operation();
      if (!live()) return;
      selectedRun = r.sha256;
      await benchmarks(ticket);
    } catch (e) {
      if (live()) {
        status.innerHTML = note(e.message);
        $("#entry").disabled = false;
        $("#control").disabled = false;
      }
    }
  }
  click("#control", () => perform(() => request("reference")));
  bindVisionComparison();
  click("#pack", async () =>
    download("workshop-challenges.zip", await request("pack")),
  );
  $("#entry").onchange = task(async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > 1048576)
      throw Error("Choose a submission or saved report up to 1 MiB.");
    await perform(async () => request("load", { text: await file.text() }));
  });
  if (!runs.length) return;
  const run = await get("show");
  if (!live() || run.sha256 !== selectedRun) return;
  const s = run.summary,
    meta = run.entry;
  const status = run.reference
    ? "Reference control · excluded from rankings"
    : s.qualified
      ? "All checks passed · ranked trial"
      : "Unranked · check results and missing scores";
  const stat = (name, value) =>
    `<div><small>${name}</small><b>${value}</b></div>`;
  $("#benchmarkResult").innerHTML =
    `<div class="benchScores">${stat("Technical", fmt(s.technical) + " / 70")}${stat("Passed", s.passed.length + " / 6")}${stat("Overall", (s.overall ?? "—") + " / 100")}</div>
 <h3>${esc(meta.agent)} · ${esc(meta.model)} · ${esc(meta.skill)}</h3><p>${status}</p>
 ${table(
   ["Measure", "Accuracy", "Fabrication", "Visual", "Time", "Cost"],
   [
     ["Points", ...Object.keys(data.weights).map((k) => s.points[k] ?? "—")],
     ["Maximum", ...Object.values(data.weights)],
   ],
 )}
 <p>Reported seconds · ${fmt(meta.seconds ?? "—")} &nbsp; USD · ${fmt(meta.cost_usd ?? "—")} &nbsp; Engine evaluation · ${fmt(run.evaluation_seconds)} s</p>
 <p id="verification" role="status"></p>
 ${run.reference ? "" : btn("preflight", "Check brief", "check")}<div id="feedback" role="status"></div>`;
  if (!run.reference)
    click("#preflight", async () => {
      const node = $("#feedback");
      node.textContent = "Rebuilding the design and checking the brief…";
      const feedback = await get("feedback");
      const rows = entries(feedback.cases).flatMap(([key, c]) =>
        c.corrections.map((text) => [key, text]),
      );
      node.innerHTML = rows.length
        ? table(["Task", "Correction requested"], rows)
        : "<p>All recorded requirements passed.</p>";
      node.insertAdjacentHTML(
        "beforeend",
        btn("downloadCorrections", "Save review", "download"),
      );
      click("#downloadCorrections", () =>
        download(
          "feedback.json",
          new Blob([JSON.stringify(feedback, null, 2)], {
            type: "application/json",
          }),
        ),
      );
    });
  $("#runSelect").onchange = task((e) => {
    selectedRun = e.target.value;
    return go("benchmarks");
  });
  click("#saveBench", async () =>
    download(`trial-${run.sha256.slice(0, 10)}.json`, await get("json")),
  );
  click("#htmlBench", async () =>
    download("scorecard.html", await get("html")),
  );
  click("#replay", async () => {
    const node = $("#verification");
    node.textContent = "Rebuilding submitted designs…";
    const v = await get("verify");
    node.textContent =
      (v.ok
        ? "All measurement evidence reproduced."
        : "Different evidence in " + v.changed_cases.join(", ")) +
      (v.different_engine ? " Engine fingerprints differ." : "");
  });
  click("#clearBench", async () => {
    if (
      !confirm(
        "Clear all benchmark reports in this session? Save a copy of each report you need first.",
      )
    )
      return;
    await request("clear");
    await go("benchmarks");
  });
  $("#baseRun").onchange = task((e) => {
    baselineRun = e.target.value;
    return go("benchmarks");
  });
  click("#compareBench", async () =>
    download(
      "comparison.html",
      await request("comparison-html", { baseline: baselineRun }),
    ),
  );
  if (runs.length > 1) {
    const diff = await request("compare", { baseline: baselineRun });
    if (!live() || run.sha256 !== selectedRun) return;
    $("#benchmarkDiff").innerHTML =
      table(
        ["Agent", "Model", "Trial", "Pass", "Technical", "Δ", "Total", "Rank"],
        diff.rows.map((r, i) => [
          r.agent,
          r.model,
          r.trial,
          r.summary.passed.length + "/6",
          r.summary.technical,
          r.delta,
          r.summary.overall ?? "—",
          r.rank ?? "—",
        ]),
      ) +
      diff.rows
        .slice(1)
        .map((r) =>
          details(
            r.agent +
              " · " +
              r.trial +
              (r.different_engine ? " · Different engine" : ""),
            r.changes,
          ),
        )
        .join("");
  }
  const reviewable = !run.reference && !run.ratings;
  $("#reviewSheets").innerHTML =
    (reviewable
      ? `<section class="panel pad"><div class="row"><h2>Visual review</h2><div class="grow"></div>${btn("blind", "Anonymous sheets", "download")}</div>
 <p>Give one point per criterion. Share only the anonymous sheets with the reviewer.</p>
 <ol>${data.rubric.map((v) => `<li>${esc(v)}</li>`).join("")}</ol></section>`
      : "") +
    `<div class="tiles">${entries(cases)
      .map(([k, v], i) => {
        const c = run.cases[k],
          passed = s.scores[k].passed;
        return `<section class="panel pad"><div class="row"><small>0${i + 1}</small><h2>${esc(v.title)}</h2><span class="grow"></span><span class="tag ${passed ? "good" : ""}">${passed ? "Passed" : "Review"}</span></div>
  ${c.drawing ? `<img class="compare" alt="${esc(v.title)}" src="data:image/svg+xml;base64,${esc(c.drawing)}">` : note(c.error)}
  <p>${esc(meta.captions[k])}</p>
  ${reviewable ? `<label class="row">Visual / 5 <select data-rating="${k}">${c.drawing ? '<option value="">Score</option>' : ""}${(c.drawing ? [0, 1, 2, 3, 4, 5] : [0]).map((n) => `<option>${n}</option>`).join("")}</select></label>` : run.ratings ? `<p>Visual · ${fmt(run.ratings[k])} / 5</p>` : ""}
  <details ${passed ? "" : "open"}><summary>${c.checks.length} checks · ${fmt(s.scores[k].accuracy)}% accuracy</summary>
  ${table(
    ["Check", "Observed", "Target", "Result"],
    c.checks.map((x) => [
      x.label,
      x.actual,
      x.expected,
      x.passed ? "Pass" : "Fail",
    ]),
  )}</details></section>`;
      })
      .join("")}</div>` +
    (reviewable
      ? btn("rateBench", "Create scored copy", "check", "primary")
      : "");
  click("#blind", async () => download("review.html", await get("blind")));
  click("#rateBench", async () => {
    const fields = all("[data-rating]");
    if (fields.some((el) => el.value === ""))
      throw Error("Rate all six drawings.");
    const ratings = Object.fromEntries(
      fields.map((el) => [el.dataset.rating, +el.value]),
    );
    await perform(() => get("review", { ratings }));
  });
}
