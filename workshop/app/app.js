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
  applySettingsSnapshot,
  loadWorkspaceSettings,
  onSettingsChange,
} from "./js/settings.js";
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
  getUnits,
  icon,
  label,
  navNames,
  note,
  select,
  setUnits,
  tiny,
  title,
  toast,
} from "./js/ui.js";
import { renderAssemblyDesign, renderDesign } from "./js/views/design.js";
import {
  renderSettings,
  renderDrawings,
  renderMaterials,
  renderRevisions,
  renderSkills,
  renderWork,
} from "./js/views/engineering.js";
import { renderBenchmarks, renderFleet } from "./js/views/fleet.js";
import { newProject, renderHome } from "./js/views/home.js";
import { renderPacket } from "./js/views/packet.js";
import { renderZen } from "./js/views/zen.js";

const screen = $("#screen");

const ZEN_STAGES = [
  { id: "design", num: "1", label: "Design" },
  { id: "fff", num: "2", label: "Form · Fit · Function" },
  { id: "instructions", num: "3", label: "Instructions" },
  { id: "build", num: "4", label: "Build" },
];

function requestedInitialTab() {
  try {
    const params = new URLSearchParams(location.search);
    const qTab = params.get("tab");
    if (qTab === "settings") return "keys";
    if (qTab && Object.hasOwn(navNames, qTab)) return qTab;
    if (location.hash.startsWith("#tab=")) {
      const hTab = location.hash.slice(5).split("&")[0];
      if (hTab === "settings") return "keys";
      if (Object.hasOwn(navNames, hTab)) return hTab;
    }
  } catch {}
  return "zen";
}

function requestedInitialStage() {
  try {
    const qStage = new URLSearchParams(location.search).get("stage");
    if (qStage && ZEN_STAGES.some((s) => s.id === qStage)) return qStage;
  } catch {}
  return "design";
}

let db;
let current;
let tab = requestedInitialTab();
let zenStage = requestedInitialStage();
let zenNewConcept = false;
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
  if (!auth?.authenticated || eventStream) return;
  eventStream = subscribeEvents({
    onStatus: (status) => {
      syncStatus = status;
      updateSyncBadge();
      if (status === "live") window.dispatchEvent(new Event("zen-draft-change"));
    },
    onEvent: (eventType, payload) => {
      if (eventType === "designer_changed") {
        window.dispatchEvent(new Event("zen-draft-change"));
        return;
      }
      if (eventType === "settings_changed") {
        if (payload && typeof payload === "object" && payload.settings) {
          applySettingsSnapshot(payload);
        }
        return;
      }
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

function syncZenTabBar() {
  const tabs = all("#zenTabs [role='tab']");
  for (const el of tabs) {
    const activeTab = el.dataset.zenStage === zenStage;
    el.setAttribute("aria-selected", String(activeTab));
    el.tabIndex = activeTab ? 0 : -1;
  }
}

function syncZenUnitsBar(units = getUnits(db?.units)) {
  for (const el of all("[data-zen-unit]")) {
    el.setAttribute("aria-pressed", String(el.dataset.zenUnit === units));
  }
}

function zenBrandSvg() {
  return `<svg width="24" height="24" viewBox="0 0 36 36" fill="none" aria-hidden="true">
    <path d="m18 1 15 8.5-15 8.7L3 9.5Z" fill="#1e5f56" />
    <path d="M3 12.6 16.5 20v15L3 27Z" fill="#2d7b70" />
    <path d="M33 12.6 19.5 20v15L33 27Z" fill="#6ba89e" />
    <path d="m11 9.5 7-4 7 4-7 4Z" fill="#f5f3ee" />
  </svg>`;
}

const railPreference = "cad_workshop_sidebar_collapsed";
try {
  document.body.classList.toggle("railCollapsed", localStorage.getItem(railPreference) === "1");
} catch {
  // The sidebar also works without browser storage.
}

function syncRailToggle() {
  const toggle = $("#railToggle");
  const collapsed = document.body.classList.contains("railCollapsed");
  toggle.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
  toggle.setAttribute("aria-label", toggle.title);
  toggle.setAttribute("aria-expanded", String(!collapsed));
}

function nav() {
  document.body.classList.toggle("zen-mode", tab === "zen");
  $("#nav").innerHTML = entries(navNames)
    .map(
      ([k, v]) =>
        (({
          zen: "<h4>Workspace</h4>",
          materials: "<h4>Production</h4>",
          skills: "<h4>System</h4>",
        })[k] || "") +
        `<button type="button" data-tab="${k}" ${tab === k ? 'aria-current="page"' : ""}>${icon(k === "keys" ? "settings" : k)}<span>${esc(v)}</span></button>`,
    )
    .join("");
  all("[data-tab]").forEach((b) => (b.onclick = () => go(b.dataset.tab)));
  renderStationRail(db, go);

  if (tab === "zen") {
    const units = getUnits(current?.units || db?.units);
    const projectOptions = [
      `<option value="" ${!current ? "selected" : ""}>New concept</option>`,
      ...(db?.projects || []).map(
        (x) =>
          `<option value="${esc(x.name)}" ${current?.name === x.name ? "selected" : ""}>${esc(x.title || label(x.name))}</option>`,
      ),
    ].join("");
    $("#bar").innerHTML = `<div class="zenTopLeft">
      <div class="zenBrand">${zenBrandSvg()}<span class="zenBrandName">CAD Workshop</span></div>
      <span class="sep" aria-hidden="true">/</span>
      <select id="zenSwitch" class="zenProjectSelect" aria-label="Active project">${projectOptions}</select>
    </div>
    <div class="zenStepper" id="zenTabs" role="tablist" aria-label="Design workflow">
      ${ZEN_STAGES.map(
        (s) =>
          `<button type="button" class="zenTab" role="tab" id="zenTab-${s.id}" data-zen-stage="${s.id}" aria-controls="zenStagePanel" aria-selected="${zenStage === s.id}" tabindex="${zenStage === s.id ? "0" : "-1"}"><span class="zenTabNum">${s.num}.</span> <span>${esc(s.label)}</span></button>`,
      ).join("")}
    </div>
    <div class="zenTopRight">
      ${db?.demo ? '<span class="demo">Demo</span>' : ""}
      ${serveControlsHtml()}
      <div class="zenUnitSwitch" role="group" aria-label="Measurement units">
        <button type="button" class="zenUnitBtn" data-zen-unit="in" aria-pressed="${units === "in"}">in</button>
        <button type="button" class="zenUnitBtn" data-zen-unit="mm" aria-pressed="${units === "mm"}">mm</button>
      </div>
      <button type="button" id="zenSettingsBtn" class="zenQuietBtn" aria-label="Settings" title="Settings">${icon("settings")}<span>Settings</span></button>
      <button type="button" id="zenAdvancedBtn" class="zenQuietBtn">Advanced Studio</button>
    </div>`;

    click("#signOut", () => logout());
    const zenSwitch = $("#zenSwitch");
    if (zenSwitch) {
      zenSwitch.onchange = (e) => {
        const val = e.target.value;
        if (!val) {
          zenNewConcept = true;
          current = null;
          sessionStorage.removeItem("activeProject");
          zenStage = "design";
          go("zen");
        } else {
          zenNewConcept = false;
          go("zen", val);
        }
      };
    }

    const tabList = $("#zenTabs");
    const tabButtons = all("[role='tab']", tabList);
    tabButtons.forEach((btnEl) => {
      btnEl.onclick = () => {
        const next = btnEl.dataset.zenStage;
        if (next && next !== zenStage) {
          zenStage = next;
          go("zen");
        }
      };
    });
    if (tabList) {
      tabList.addEventListener("keydown", (e) => {
        const idx = tabButtons.indexOf(document.activeElement);
        if (idx === -1) return;
        let nextIdx = null;
        if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabButtons.length;
        else if (e.key === "ArrowLeft")
          nextIdx = (idx - 1 + tabButtons.length) % tabButtons.length;
        else if (e.key === "Home") nextIdx = 0;
        else if (e.key === "End") nextIdx = tabButtons.length - 1;
        if (nextIdx !== null) {
          e.preventDefault();
          const targetBtn = tabButtons[nextIdx];
          targetBtn.focus();
          targetBtn.click();
        }
      });
    }

    all("[data-zen-unit]").forEach((btnEl) => {
      btnEl.onclick = () => {
        const next = setUnits(btnEl.dataset.zenUnit);
        syncZenUnitsBar(next);
      };
    });

    click("#zenSettingsBtn", () => go("keys"));
    click("#zenAdvancedBtn", () => {
      go(current?.digest ? "design" : "home");
    });
    return;
  }

  $("#bar").innerHTML =
    `<button type="button" id="railToggle" class="tiny" aria-controls="rail">${icon("sidebar")}</button>
    ${tiny("menu", "Navigation", "menu")}<strong>${navNames[tab]}</strong>${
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
  syncRailToggle();
  click("#railToggle", () => {
    const collapsed = document.body.classList.toggle("railCollapsed");
    syncRailToggle();
    try {
      localStorage.setItem(railPreference, collapsed ? "1" : "0");
    } catch {
      // Keep the choice for this page when persistence is unavailable.
    }
  });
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
  setCurrentProject: (proj, opts = {}) => {
    if (!proj) {
      zenNewConcept = true;
      current = null;
      sessionStorage.removeItem("activeProject");
    } else {
      zenNewConcept = false;
      current = proj;
      sessionStorage.activeProject = proj.name;
      if (db?.projects) {
        const idx = db.projects.findIndex((p) => p.name === proj.name);
        if (idx >= 0) db.projects[idx] = proj;
        else db.projects.unshift(proj);
      }
    }
    if (opts.refreshNav !== false) nav();
  },
  getZenStage: () => zenStage,
  setZenStage: (nextStage, opts = {}) => {
    if (!ZEN_STAGES.some((s) => s.id === nextStage)) return;
    zenStage = nextStage;
    if (opts.render === false) {
      syncZenTabBar();
      return;
    }
    return go("zen");
  },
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
  await loadWorkspaceSettings({ demo: Boolean(db?.demo) }).catch(() => null);
  const agentState = getAgentState();
  if (agentState && agentState.demo !== Boolean(db.demo)) {
    setAgentState(null);
    setStationProfile(null);
  }
  if (opening && db.start_project) {
    const start = db.projects.find((p) => p.name === db.start_project);
    if (start && start.kind !== "unknown") {
      name = start.name;
      zenNewConcept = false;
      if (dest === "zen") {
        zenStage = start.digest ? "fff" : "design";
      }
    } else toast("Check the requested project in this workspace.");
  }
  active =
    active ||
    JSON.parse(sessionStorage.skills || "null") ||
    Object.keys(db.skills);
  current = zenNewConcept
    ? null
    : db.projects.find(
        (p) => p.name === (name || sessionStorage.activeProject),
      ) || db.projects[0];
  await go(dest);
  ensureEventStream();
  // Load slow station capability profile after the active view renders so it never blocks 3D meshes.
  refreshStudioMeta();
}

async function go(dest, name, settingsSection) {
  if (dirty && !confirm("Leave the preview and discard unsaved changes?")) {
    nav();
    return;
  }
  dirty = false;
  cleanup();
  ctx.views = views;
  closeRailDrawer();
  const ticket = ++generation;
  if (name) {
    zenNewConcept = false;
    current = db.projects.find((x) => x.name === name);
  }
  if (current) sessionStorage.activeProject = current.name;
  tab = Object.hasOwn(navNames, dest) ? dest : "zen";
  nav();
  window.scrollTo(0, 0);
  const p = current;
  try {
    if (tab === "zen") return await renderZen(p, ticket, ctx);
    if (tab === "home") return renderHome(ctx);
    if (tab === "skills") return renderSkills(ctx);
    if (tab === "fleet") return renderFleet(ctx);
    if (tab === "keys") return await renderSettings(ticket, ctx, settingsSection);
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

function closeRailDrawer() {
  document.body.classList.remove("menu");
  $("#railBackdrop").hidden = true;
}

$("#railBackdrop")?.addEventListener("click", closeRailDrawer);
window.matchMedia("(775px < width <= 900px)").addEventListener("change", closeRailDrawer);

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.body.classList.contains("menu")) {
    closeRailDrawer();
    $("#menu")?.focus();
  }
});

window.addEventListener("beforeunload", (e) => {
  if (dirty) {
    e.preventDefault();
    e.returnValue = true;
  }
});

onSettingsChange(({ changedKeys }) => {
  if (!db || !changedKeys.length) return;
  const unitsChanged =
    changedKeys.includes("units.display_units") ||
    changedKeys.includes("units.imperial_precision");
  const rolesChanged = changedKeys.some((k) => k.startsWith("ai_roles."));
  if (unitsChanged) {
    nav();
    if (tab === "home") {
      const inp = $("#homeInput");
      const draft = inp ? inp.value : "";
      const hadFocus = Boolean(inp && document.activeElement === inp);
      renderHome(ctx);
      const nextInp = $("#homeInput");
      if (nextInp) {
        if (draft) nextInp.value = draft;
        if (hadFocus) nextInp.focus();
      }
    } else if (tab === "packet" && !dirty && current) {
      go("packet", current.name);
    }
  }
  if (rolesChanged) {
    if (tab === "home" && $("#homeProvider")) {
      syncAgentControls("home", { db, go });
    } else if (tab === "design" && $("#designProvider")) {
      syncAgentControls("design", { db, go });
    }
  }
});

refresh().catch((e) => (screen.innerHTML = note(e.message)));
