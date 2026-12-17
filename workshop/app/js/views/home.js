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
} from "../ui.js";

const HOME_CHIPS = [
  "Design an M6 mounting plate",
  "Build a garage workbench",
  "Draft a metric floor plan",
  "What can this computer do?",
];

async function picture(el, p, views, signal) {
  if (!p.digest) {
    el.innerHTML = icon("folder");
    return;
  }
  try {
    if (p.kind === "plan") {
      const x = await api("file", { file: "review.svg" }, p, {
        abortKey: "thumb:" + p.name,
        signal,
      });
      if (!el.isConnected) return;
      el.innerHTML = `<img alt="Plan preview" src="${esc(svgURL(await x.text()))}">`;
    } else {
      const models = await geo(p, false, {
        abortKey: "thumb:" + p.name,
        signal,
      });
      if (!el.isConnected) return;
      el.innerHTML = '<canvas aria-label="Isometric preview"></canvas>';
      showMesh(
        el.firstChild,
        p.kind === "assembly" ? placeParts(p, models, "Assembled") : models,
        p.kind,
        false,
        views,
      );
    }
  } catch (e) {
    if (!isAbortError(e) && el.isConnected) el.textContent = e.message;
  }
}

export function newProject(ctx) {
  const { db, isDirty, refresh } = ctx;
  if (
    isDirty() &&
    !confirm("Discard the current preview when opening a new project?")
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
        wood: `<label>Family${select("family", db.families, "workbench")}</label>`,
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
        .map(
          (
            p,
          ) => `<button type="button" class="card" data-name="${esc(p.name)}"><div class="thumb grid"><div class="image">Loading…</div>${tag(p)}</div>
    <div class="cardtext"><small>${label(p.kind)} <span>·</span> ${dateOf(p)}</small><h2>${p.kind === "assembly" ? esc(p.title) : label(p.name)}${icon("arrow")}</h2><p>${size(p, units)}</p></div></button>`,
        )
        .join("") ||
      `<div class="empty">${icon("folder")}<h2>${db.projects.length ? "No matching projects" : "Start your first project"}</h2><p>${db.projects.length ? "Try another name or type." : "Choose a template to generate a working CAD model."}</p>${btn("first", "New project", "plus", "primary")}</div>`;
    click("#first", () => newProject(ctx));

    const thumbAbort = new AbortController();
    const pendingThumbs = [];
    let running = 0;
    const pumpThumbs = () => {
      while (running < 2 && pendingThumbs.length && !thumbAbort.signal.aborted) {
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
            pendingThumbs.push({ el: x.target.querySelector(".image"), proj });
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
  };

  $("#filter").oninput = render;
  $("#kind").onchange = render;
  render();
}
