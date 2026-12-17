// CAD Workshop Web Studio ES module entrypoint and router.

import {
  getAgentState,
  setAgentState,
  syncAgentControls,
} from "./js/agent.js";
import {
  abortPending,
  api,
  clearReadCache,
  getAuthState,
  isAbortError,
  logout,
  subscribeEvents,
} from "./js/api.js";
import {
  getStationProfile,
  renderAdaptBanner,
  renderCapStrip,
  renderStationRail,
  setStationProfile,
} from "./js/shared.js";
import {
  $,
  all,
  btn,
  click,
  entries,
  esc,
  icon,
  label,
  navNames,
  note,
  select,
  tiny,
  title,
  toast,
} from "./js/ui.js";
import { renderAssemblyDesign, renderDesign } from "./js/views/design.js";
import {
  renderApiKeys,
  renderDrawings,
  renderMaterials,
  renderRevisions,
  renderSkills,
  renderWork,
} from "./js/views/engineering.js";
import { renderBenchmarks, renderFleet } from "./js/views/fleet.js";
import { newProject, renderHome } from "./js/views/home.js";
import { renderPacket } from "./js/views/packet.js";

const screen = $("#screen");

let db;
let current;
let tab = "home";
let generation = 0;
let views = [];
let timer;
let dirty = false;
let active;
let metaGeneration = 0;
let eventStream = null;
let syncStatus = "connecting";
let sseRefreshTimer = null;

const SYNC_LABELS = {
  live: "Live",
  connecting: "Connecting…",
  reconnecting: "Reconnecting…",
  closed: "Offline",
};

function updateSyncBadge() {
  const badge = $("#liveSyncBadge");
  if (!badge) return;
  const state = SYNC_LABELS[syncStatus] ? syncStatus : "connecting";
  badge.className = `liveBadge ${state}`;
  badge.title = `Live workspace sync (${SYNC_LABELS[state]})`;
  badge.innerHTML = `<span class="syncDot"></span>${esc(SYNC_LABELS[state])}`;
}

function serveControlsHtml() {
  const auth = getAuthState();
  if (!auth?.serve) return "";
  const state = SYNC_LABELS[syncStatus] ? syncStatus : "connecting";
  const subject = auth.subject || "owner";
  return `<span id="liveSyncBadge" class="liveBadge ${state}" title="Live workspace sync (${esc(SYNC_LABELS[state])})"><span class="syncDot"></span>${esc(SYNC_LABELS[state])}</span><span class="authUser" title="Signed in as ${esc(subject)}">${esc(subject)}</span><button type="button" id="signOut" class="signOut">Sign out</button>`;
}

function ensureEventStream() {
  const auth = getAuthState();
  if (!auth?.serve || !auth?.authenticated || eventStream) return;
  eventStream = subscribeEvents({
    onStatus: (status) => {
      syncStatus = status;
      updateSyncBadge();
    },
    onEvent: (_eventType, payload) => {
      if (dirty) {
        toast("Workspace updated in another session. Refresh when ready.");
        return;
      }
      const target = payload?.project;
      if (
        target &&
        current?.name === target &&
        payload?.sha &&
        payload?.revision &&
        payload.sha === current.sha &&
        payload.revision === current.revision
      ) {
        return;
      }
      if (
        !target ||
        target === current?.name ||
        tab === "home" ||
        payload?.op === "new"
      ) {
        clearTimeout(sseRefreshTimer);
        sseRefreshTimer = setTimeout(() => {
          refresh(current?.name, tab, true).catch(() => {});
        }, 200);
      }
    },
  });
}

function schedule(fn, delayMs) {
  clearTimeout(timer);
  timer = null;
  if (typeof fn === "function") {
    timer = setTimeout(fn, delayMs);
  }
}

function cleanup() {
  clearTimeout(timer);
  timer = null;
  abortPending();
  for (const v of views) v?.dispose?.();
  views.length = 0;
}

function removeView(v) {
  const idx = views.indexOf(v);
  if (idx !== -1) views.splice(idx, 1);
}

function syncStudioMetaUI() {
  renderStationRail(db, go);
  if (tab === "home") {
    if ($("#capStrip")) renderCapStrip(db, go);
    if ($("#homeProvider")) syncAgentControls("home", { db, go });
  } else if (tab === "design") {
    if ($("#designProvider")) syncAgentControls("design", { db, go });
  } else if (tab === "engineering" || tab === "manufacturing") {
    renderAdaptBanner(tab === "engineering" ? "simulation" : "manufacturing", db, go);
  }
}

async function refreshStudioMeta() {
  const ticket = ++metaGeneration;
  const [profileRes, agentRes] = await Promise.all([
    api("station-profile", {}, null, { global: true }).catch(() => null),
    api("agent", { action: "options" }, null, { global: true }).catch(() => null),
  ]);
  if (ticket !== metaGeneration) return;
  if (profileRes) setStationProfile(profileRes);
  if (agentRes) setAgentState(agentRes);
  syncStudioMetaUI();
}

function nav() {
  $("#nav").innerHTML = entries(navNames)
    .map(
      ([k, v]) =>
        (({
          home: "<h4>Workspace</h4>",
          materials: "<h4>Production</h4>",
          skills: "<h4>System</h4>",
        })[k] || "") +
        `<button type="button" data-tab="${k}" ${tab === k ? 'aria-current="page"' : ""}>${icon(k)}${v}</button>`,
    )
    .join("");
  all("[data-tab]").forEach((b) => (b.onclick = () => go(b.dataset.tab)));
  renderStationRail(db, go);
  $("#bar").innerHTML =
    `${tiny("menu", "Navigation", "menu")}<strong>${navNames[tab]}</strong>${
      current
        ? `<span class="sep">/</span>${select(
            "switch",
            db.projects.map((x) => x.name),
            current.name,
            "Active project",
          )}`
        : ""
    }
 <div class="grow"></div>${db.demo ? '<span class="demo">Demo workspace</span>' : ""}${serveControlsHtml()}${tiny("reload", "Refresh workspace", "refresh")}${btn("create", "New project", "plus", "primary")}`;
  click("#menu", () => {
    const open = document.body.classList.toggle("menu");
    const backdrop = $("#railBackdrop");
    if (backdrop) backdrop.hidden = !open;
  });
  click("#signOut", () => logout());
  click("#reload", () => refresh());
  click("#create", () => newProject(ctx));
  if ($("#switch")) {
    $("#switch").onchange = (e) =>
      go(tab === "home" ? "design" : tab, e.target.value);
  }
}

const ctx = {
  screen,
  get db() {
    return db;
  },
  views,
  go,
  refresh,
  cleanup,
  removeView,
  schedule,
  refreshStudioMeta,
  getGeneration: () => generation,
  getCurrent: () => current,
  isDirty: () => dirty,
  setDirty: (val) => {
    dirty = Boolean(val);
  },
  activeSkills: () => active,
  setActiveSkills: (next) => {
    active = next;
  },
};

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
  clearReadCache();
  const opening = !db;
  db = await api("dashboard");
  const agentState = getAgentState();
  if (agentState && agentState.demo !== Boolean(db.demo)) {
    setAgentState(null);
    setStationProfile(null);
  }
  if (opening && db.start_project) {
    const start = db.projects.find((p) => p.name === db.start_project);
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
  ensureEventStream();
  // Load slow station capability profile after the active view renders so it never blocks 3D meshes.
  refreshStudioMeta();
}

async function go(dest, name) {
  if (dirty && !confirm("Leave the preview and discard unsaved changes?")) {
    nav();
    return;
  }
  dirty = false;
  cleanup();
  ctx.views = views;
  document.body.classList.remove("menu");
  if ($("#railBackdrop")) $("#railBackdrop").hidden = true;
  const ticket = ++generation;
  if (name) current = db.projects.find((x) => x.name === name);
  if (current) sessionStorage.activeProject = current.name;
  tab = dest;
  nav();
  window.scrollTo(0, 0);
  const p = current;
  try {
    if (tab === "home") return renderHome(ctx);
    if (tab === "skills") return renderSkills(ctx);
    if (tab === "fleet") return renderFleet(ctx);
    if (tab === "keys") return await renderApiKeys(ticket, ctx);
    if (tab === "benchmarks") return await renderBenchmarks(ticket, ctx);
    if (tab === "materials") return await renderMaterials(p, ticket, ctx);
    if (p?.kind === "assembly") {
      if (tab === "design") return await renderAssemblyDesign(p, ticket, ctx);
      if (tab === "packet") return await renderPacket(p, ticket, ctx);
      screen.innerHTML = title(
        esc(p.title),
        "Assembly views, validation and exports are available in Design.",
        btn("backToDesign", "Open design", "design", "primary"),
      );
      click("#backToDesign", () => go("design"));
      return;
    }
    if (tab === "packet") return await renderPacket(p, ticket, ctx);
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
      click("#start", () => newProject(ctx));
      return;
    }
    if (tab === "design") await renderDesign(p, ticket, ctx);
    if (tab === "history") await renderRevisions(p, ticket, ctx);
    if (tab === "drawings") await renderDrawings(p, ticket, ctx);
    if (tab === "manufacturing" || tab === "engineering")
      await renderWork(p, ticket, tab, ctx);
  } catch (e) {
    if (!isAbortError(e) && generation === ticket) toast(e.message);
  }
}

$("#railBackdrop")?.addEventListener("click", () => {
  document.body.classList.remove("menu");
  $("#railBackdrop").hidden = true;
});

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.body.classList.contains("menu")) {
    document.body.classList.remove("menu");
    if ($("#railBackdrop")) $("#railBackdrop").hidden = true;
  }
});

window.addEventListener("beforeunload", (e) => {
  if (dirty) {
    e.preventDefault();
    e.returnValue = true;
  }
});

refresh().catch((e) => (screen.innerHTML = note(e.message)));
