// Projects home view: station capability strip, Studio AI bar, project grid, and New Project modal.

import {
  agentControlsHtml,
  bindAgentControls,
  bindThreadActions,
  clearHomeChat,
  homeChat,
  renderThreadHtml,
  submitAgent,
} from "../agent.js";
import { api, geo, isAbortError } from "../api.js";
import { placeParts, renderCapStrip, showMesh } from "../shared.js";
import {
  $,
  all,
  btn,
  click,
  closeDialog,
  confirmAction,
  confirmDialog,
  dateOf,
  esc,
  getUnits,
  icon,
  label,
  openDialog,
  select,
  size,
  svgURL,
  tag,
  task,
  tiny,
  title,
  toast,
} from "../ui.js";

const HOME_CHIPS = [
  "Design an M6 mounting plate",
  "Build a garage workbench",
  "Draft a metric floor plan",
  "What can this computer do?",
];

const MAX_THUMB_CACHE = 64;
const thumbCache = new Map();

function cacheThumb(key, url) {
  if (thumbCache.has(key)) thumbCache.delete(key);
  while (thumbCache.size >= MAX_THUMB_CACHE) {
    thumbCache.delete(thumbCache.keys().next().value);
  }
  thumbCache.set(key, url);
}

async function picture(el, p, views, signal) {
  if (!p.digest) {
    el.innerHTML = icon("folder");
    return;
  }
  const cacheKey = `${p.name}:${p.digest}:${p.kind}`;
  const cached = thumbCache.get(cacheKey);
  if (cached) {
    if (!el.isConnected) return;
    el.innerHTML = `<img alt="${p.kind === "plan" ? "Plan preview" : "Isometric preview"}" src="${esc(cached)}">`;
    return;
  }
  try {
    if (p.kind === "plan") {
      const x = await api("file", { file: "review.svg" }, p, {
        abortKey: "thumb:" + p.name,
        signal,
      });
      if (!el.isConnected) return;
      const url = svgURL(await x.text());
      cacheThumb(cacheKey, url);
      el.innerHTML = `<img alt="Plan preview" src="${esc(url)}">`;
    } else {
      const models = await geo(p, false, {
        abortKey: "thumb:" + p.name,
        signal,
      });
      if (!el.isConnected) return;
      el.innerHTML = '<canvas aria-label="Isometric preview"></canvas>';
      const canvas = el.firstChild;
      const viewer = showMesh(
        canvas,
        p.kind === "assembly" ? placeParts(p, models, "Assembled") : models,
        p.kind,
        false,
        views,
      );
      try {
        const url =
          viewer && typeof viewer.snapshot === "function"
            ? viewer.snapshot("image/png")
            : canvas.toDataURL("image/png");
        if (
          typeof url === "string" &&
          url.startsWith("data:image/png") &&
          url.length > 200
        ) {
          cacheThumb(cacheKey, url);
        }
      } catch {}
    }
  } catch (e) {
    if (!isAbortError(e) && el.isConnected) el.textContent = e.message;
  }
}

const NAME_PATTERN = /^[a-z0-9][a-z0-9_-]{0,62}$/;

function suggestedCopyName(name) {
  const base = String(name || "project").slice(0, 58).replace(/[-_]+$/, "") || "project";
  return `${base}-copy`.slice(0, 63);
}

export function openDuplicateDialog(project, ctx) {
  if (!project?.name) return;
  if (project.kind === "assembly") {
    toast("Mesh assemblies cannot be duplicated.");
    return;
  }
  const { refresh } = ctx;
  const html = `<form id="duplicateForm"><div class="row"><h1 class="dialogTitle" id="dupProjectTitle">Duplicate project</h1><div class="grow"></div>${tiny("cancelDup", "Close", "close")}</div>
 <p>Create an editable copy of <strong>${esc(project.name)}</strong> with its inputs and settings.</p>
 <label>New project name<input id="dupProjectName" required pattern="[a-z0-9][a-z0-9_\\-]{0,62}" value="${esc(suggestedCopyName(project.name))}" autocomplete="off" autofocus></label>
 <p>Lowercase letters, numbers, hyphens and underscores.</p>
 <p id="dialogError" role="alert"></p>
 <div class="confirmActions">${btn("cancelDupBtn", "Cancel")}<button type="submit" class="primary">${icon("duplicate")}Duplicate</button></div></form>`;

  openDialog(html, {
    closedBy: "any",
    labelledBy: "dupProjectTitle",
    focusSelector: "#dupProjectName",
  });
  $("#dupProjectName")?.select?.();
  click("#cancelDup", () => closeDialog());
  click("#cancelDupBtn", () => closeDialog());

  $("#duplicateForm").onsubmit = task(async (e) => {
    e.preventDefault();
    const newName = ($("#dupProjectName").value || "").trim();
    if (!NAME_PATTERN.test(newName)) {
      $("#dialogError").textContent = "Use lowercase letters, numbers, hyphens and underscores.";
      return;
    }
    if (newName === project.name) {
      $("#dialogError").textContent = "Choose a different name for the copy.";
      return;
    }
    const submitBtn = $("#duplicateForm button[type='submit']");
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Duplicating…";
    }
    try {
      const res = await api("project-manage", {
        action: "duplicate",
        name: project.name,
        new_name: newName,
      });
      closeDialog("duplicated");
      toast(`Duplicated ${project.name} as ${newName}.`);
      await refresh(res?.project?.name || newName, undefined, true);
    } finally {
      if (submitBtn?.isConnected) {
        submitBtn.disabled = false;
        submitBtn.innerHTML = `${icon("duplicate")}Duplicate`;
      }
    }
  });
}

export function openRenameDialog(project, ctx) {
  if (!project?.name) return;
  if (project.kind === "assembly") {
    toast("Mesh assemblies cannot be renamed.");
    return;
  }
  const { refresh } = ctx;
  const html = `<form id="renameForm"><div class="row"><h1 class="dialogTitle" id="renProjectTitle">Rename project</h1><div class="grow"></div>${tiny("cancelRen", "Close", "close")}</div>
 <p>Rename <strong>${esc(project.name)}</strong>. Any prior build outputs are preserved in <code>.cad/archive/</code>.</p>
 <label>New project name<input id="renProjectName" required pattern="[a-z0-9][a-z0-9_\\-]{0,62}" value="${esc(project.name)}" autocomplete="off" autofocus></label>
 <p>Lowercase letters, numbers, hyphens and underscores.</p>
 <p id="dialogError" role="alert"></p>
 <div class="confirmActions">${btn("cancelRenBtn", "Cancel")}<button type="submit" class="primary">${icon("rename")}Rename</button></div></form>`;

  openDialog(html, {
    closedBy: "any",
    labelledBy: "renProjectTitle",
    focusSelector: "#renProjectName",
  });
  $("#renProjectName")?.select?.();
  click("#cancelRen", () => closeDialog());
  click("#cancelRenBtn", () => closeDialog());

  $("#renameForm").onsubmit = task(async (e) => {
    e.preventDefault();
    const newName = ($("#renProjectName").value || "").trim();
    if (!NAME_PATTERN.test(newName)) {
      $("#dialogError").textContent = "Use lowercase letters, numbers, hyphens and underscores.";
      return;
    }
    if (newName === project.name) {
      $("#dialogError").textContent = "Enter a new project name.";
      return;
    }
    const submitBtn = $("#renameForm button[type='submit']");
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Renaming…";
    }
    try {
      const res = await api("project-manage", {
        action: "rename",
        name: project.name,
        new_name: newName,
      });
      closeDialog("renamed");
      toast(`Renamed ${project.name} to ${newName}.`);
      await refresh(res?.project?.name || newName, undefined, true);
    } finally {
      if (submitBtn?.isConnected) {
        submitBtn.disabled = false;
        submitBtn.innerHTML = `${icon("rename")}Rename`;
      }
    }
  });
}

export async function openArchiveDialog(project, ctx) {
  if (!project?.name) return;
  const { refresh, getCurrent } = ctx;
  const choice = await confirmDialog({
    title: "Archive project?",
    message: `Move "${project.name}" into .cad/archive/? The folder is never deleted and can be restored manually later.`,
    confirmLabel: "Archive project",
    cancelLabel: "Cancel",
    tone: "danger",
  });
  if (choice !== "confirm") return;
  const res = await api("project-manage", {
    action: "archive",
    name: project.name,
  });
  const wasActive = getCurrent()?.name === project.name;
  if (wasActive) {
    try {
      sessionStorage.removeItem("activeProject");
    } catch {}
  }
  toast(`Archived ${project.name} to .cad/archive/${res?.archive_name || project.name}.`);
  await refresh(undefined, wasActive ? "home" : undefined, true);
}

export async function newProject(ctx) {
  const { db, isDirty, refresh } = ctx;
  if (
    isDirty() &&
    !(await confirmAction(
      "Discard the current preview when opening a new project?",
      {
        title: "Discard preview?",
        confirmLabel: "Discard & continue",
        cancelLabel: "Stay",
        tone: "danger",
      },
    ))
  ) {
    return;
  }
  const html = `<form id="createForm"><div class="row"><h1 class="dialogTitle" id="newProjectTitle">New project</h1><div class="grow"></div>${tiny("cancel", "Close", "close")}</div>
 <label>Project name<input id="projectName" required pattern="[a-z0-9][a-z0-9_\\-]{0,62}" placeholder="workshop-shelf" autocomplete="off" autofocus></label>
 <p>Lowercase letters, numbers, hyphens and underscores.</p>
 <label>Template${select("template", db.kinds)}</label><div id="options"></div>
 <p id="dialogError" role="alert"></p><button type="submit" class="primary">Create and build</button></form>`;

  openDialog(html, {
    closedBy: "any",
    labelledBy: "newProjectTitle",
    focusSelector: "#projectName",
  });

  const change = () => {
    $("#options").innerHTML = (
      {
        part: `<label>Part${select("part", db.parts, "plate")}</label><label>Fastener${select("fastener", db.hardware, "M4")}</label>`,
        wood: `<label>Family${select("family", db.families, "workbench")}</label><label>Units${select("units", ["in", "mm"], db.units)}</label>`,
        building: "units",
        plan: "units",
      }[$("#template").value] || ""
    ).replace(
      /^units$/,
      `<label>Units${select("units", ["in", "mm"], db.units)}</label>`,
    );
  };
  $("#template").onchange = change;
  change();
  click("#cancel", () => closeDialog());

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
        closeDialog("created");
        await refresh(p.name, "design", true);
      }
    }
  });
}

export function renderHome(ctx) {
  const {
    screen,
    db,
    go,
    refresh,
    cleanup,
    views,
    activeSkills,
    getGeneration,
  } = ctx;
  const ticket = getGeneration();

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

  renderCapStrip(db, go);

  const renderHomeThread = () => {
    const node = $("#homeThread");
    if (!node) return;
    node.innerHTML = renderThreadHtml(
      homeChat,
      `<p>Try a starter prompt above or ask <b>help</b> to see vetted templates and local capabilities.</p>`,
      db,
    );
    bindThreadActions(node, homeChat, { go, refresh });
    node.scrollTop = node.scrollHeight;
  };

  bindAgentControls("home", {
    db,
    go,
    onClear: () => {
      clearHomeChat();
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
      getGeneration,
      activeSkills: activeSkills(),
      db,
    });

  $("#homeAsk").onsubmit = task(async (e) => {
    e.preventDefault();
    await runHomeAsk($("#homeQuestion").value);
  });

  all("#homeChips [data-chip]").forEach((el) => {
    el.onclick = task(() => runHomeAsk(el.dataset.chip));
  });

  const units = getUnits(db.units);
  let disposeLocalThumbs = null;
  const render = () => {
    if (disposeLocalThumbs) {
      disposeLocalThumbs();
      disposeLocalThumbs = null;
    }
    const q = $("#filter").value.toLowerCase().replace(/ /g, "-");
    const ps = db.projects.filter(
      (p) =>
        p.name.includes(q) &&
        ($("#kind").selectedIndex === 0 || p.kind === $("#kind").value),
    );
    $("#count").textContent =
      ps.length + " project" + (ps.length === 1 ? "" : "s");
    $("#cards").innerHTML =
      ps
        .map((p) => {
          const isAsm = p.kind === "assembly";
          const manageBtns = [
            !isAsm
              ? `<button type="button" class="cardMenuBtn" data-manage-action="duplicate" data-manage-name="${esc(p.name)}" title="Duplicate ${esc(p.name)}" aria-label="Duplicate ${esc(p.name)}">${icon("duplicate")}</button>`
              : "",
            !isAsm
              ? `<button type="button" class="cardMenuBtn" data-manage-action="rename" data-manage-name="${esc(p.name)}" title="Rename ${esc(p.name)}" aria-label="Rename ${esc(p.name)}">${icon("rename")}</button>`
              : "",
            `<button type="button" class="cardMenuBtn" data-manage-action="archive" data-manage-name="${esc(p.name)}" title="Archive ${esc(p.name)}" aria-label="Archive ${esc(p.name)}">${icon("archive")}</button>`,
          ].join("");
          return `<div class="cardWrap"><button type="button" class="card" data-name="${esc(p.name)}"><div class="thumb grid"><div class="image"></div>${tag(p)}</div>
    <div class="cardtext"><small>${label(p.kind)} <span>·</span> ${dateOf(p)}</small><h2>${isAsm ? esc(p.title) : label(p.name)}${icon("arrow")}</h2><p>${p.error ? esc(p.error) : size(p, units)}</p></div></button><div class="cardActions" aria-label="Manage ${esc(p.name)}">${manageBtns}</div></div>`;
        })
        .join("") ||
      `<div class="empty">${icon("folder")}<h2>${db.projects.length ? "No matching projects" : "Start your first project"}</h2><p>${db.projects.length ? "Try another name or type." : "Choose a template to generate a working CAD model."}</p>${btn("first", "New project", "plus", "primary")}</div>`;
    click("#first", () => newProject(ctx));

    const thumbAbort = new AbortController();
    const pendingThumbs = [];
    let running = 0;
    const pumpThumbs = () => {
      while (running < 4 && pendingThumbs.length && !thumbAbort.signal.aborted) {
        const job = pendingThumbs.shift();
        running++;
        picture(job.el, job.proj, views, thumbAbort.signal).finally(() => {
          running--;
          pumpThumbs();
        });
      }
    };
    const observer = new IntersectionObserver(
      (items) => {
        for (const x of items) {
          if (!x.isIntersecting) continue;
          observer.unobserve(x.target);
          const proj = ps.find((p) => p.name === x.target.dataset.name);
          if (proj) {
            const imgEl = x.target.querySelector(".image");
            if (imgEl && !imgEl.querySelector("img, canvas")) {
              const cacheKey = `${proj.name}:${proj.digest}:${proj.kind}`;
              if (!thumbCache.has(cacheKey)) imgEl.textContent = "Loading…";
            }
            pendingThumbs.push({ el: imgEl, proj });
          }
        }
        pumpThumbs();
      },
      { rootMargin: "120px" },
    );
    const disposer = {
      dispose: () => {
        observer.disconnect();
        thumbAbort.abort();
        pendingThumbs.length = 0;
      },
    };
    disposeLocalThumbs = disposer.dispose;
    views.push(disposer);
    all(".card").forEach((el) => {
      el.onclick = () => go("design", el.dataset.name);
      observer.observe(el);
    });
    all("[data-manage-action]", $("#cards")).forEach((el) => {
      el.onclick = task(async (e) => {
        e.stopPropagation();
        const proj = db.projects.find((p) => p.name === el.dataset.manageName);
        if (!proj) return;
        const act = el.dataset.manageAction;
        if (act === "duplicate") openDuplicateDialog(proj, ctx);
        else if (act === "rename") openRenameDialog(proj, ctx);
        else if (act === "archive") await openArchiveDialog(proj, ctx);
      });
    });
  };

  $("#filter").oninput = render;
  $("#kind").onchange = render;
  render();
}
