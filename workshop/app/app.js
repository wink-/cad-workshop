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
  conversations = {};
const meshes = new Map();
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
  const { mesh } = await api("mesh", { framing }, p);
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
      showMesh(el.firstChild, models, p.kind, false);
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
  $("#station").innerHTML =
    `<span class="dot"></span><div>Local session<small>Workshop v${esc(db.version)}</small></div>`;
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
  db = await api("dashboard");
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
    if (tab === "materials") return await materials(p, ticket);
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
function home() {
  screen.innerHTML =
    title(
      "Projects",
      db.demo
        ? "Temporary designs and sample stock. Changes are cleared when the server stops."
        : "Your local designs, sorted by recent activity.",
    ) +
    `<div class="filters"><label class="search">${icon("search")}<input type="search" id="filter" aria-label="Search projects" placeholder="Search projects"></label>
 ${select("kind", ["All types", ...new Set(db.projects.map((p) => p.kind))])}<span class="grow"></span><span id="count"></span></div>
 <section id="cards"></section>`;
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
    <div class="cardtext"><small>${label(p.kind)} <span>·</span> ${dateOf(p)}</small><h2>${label(p.name)}${icon("arrow")}</h2><p>${size(p)}</p></div></button>`,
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
        download(p.name + "-" + file, await api("file", { file }, p));
      })),
  );
}
function viewTools() {
  return `<div class="tools">${["Iso", "Top", "Front", "Right", "Edges"].map((k) => btn(k.toLowerCase(), k)).join("")}${tiny("out", "Zoom out", "minus")}${tiny("in", "Zoom in", "plus")}</div>`;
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
 <div class="chat"><div class="row"><h3>${icon("assistant")} Workshop assistant</h3><span class="grow"></span><small>${db.model ? esc(db.model) : "Local commands"}</small></div>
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
 <div id="preview" role="status">Edit a dimension to preview it.</div><div id="findings">${warnings(p.findings)}</div>
 <div class="actions">${btn("revert", "Reset")}${btn("save", "Save revision", null, "primary")}</div>
 <details><summary>Measurements</summary><div id="facts">${facts(p.metrics)}</div></details>
 ${details("Design assumptions", p.assumptions)}</section></div>`;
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
        $("#preview").textContent = "Preview ready · Unsaved";
        $("#save").disabled = false;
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
    node.innerHTML =
      chat.map((r) => `<p class="${r.role}">${esc(r.content)}</p>`).join("") ||
      `<p>Ask about this build or try <b>${fields.length ? "set " + esc(fields.find(([k]) => k.includes("width"))?.[0] || fields[0][0]) + " to …" : "help"}</b></p>`;
    node.scrollTop = node.scrollHeight;
  };
  thread();
  $("#ask").onsubmit = task(async (e) => {
    e.preventDefault();
    const el = $("#question"),
      message = el.value.trim();
    if (!message) return;
    el.disabled = true;
    el.value = "";
    const history = chat
      .slice(-8)
      .map((x) => ({ ...x, content: x.content.slice(0, 4000) }));
    chat.push({ role: "user", content: message });
    thread();
    try {
      const r = await api("chat", { message, history, skills: active }, p);
      chat.push({ role: "assistant", content: r.text });
      if (ticket === generation && r.changes) {
        for (const i of inputs)
          if (i.dataset.key in r.changes) i.value = r.changes[i.dataset.key];
        change();
      }
    } finally {
      el.disabled = false;
      if (ticket === generation) {
        el.focus();
        thread();
      }
    }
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
    `<div id="validation"></div>${eng ? `<section class="panel pad"><h2>Saved measurements</h2>${warnings(p.findings)}${facts(p.metrics)}${details("Assumptions", p.assumptions)}</section>` : ""}
 <section class="panel pad" id="jobs">Loading workflows…</section>
 ${!eng ? `<section class="panel pad"><h2>Saved exports</h2>${downloads(p)}</section>` : ""}`;
  bindValidation(p);
  bindExports(p);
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
function fleet() {
  screen.innerHTML =
    title(
      "Fleet",
      "Compare station checks across computers using portable JSON reports.",
      btn("scan", "Check this computer", "refresh", "primary"),
    ) +
    `<section class="panel pad"><h2>Installation reports</h2><p>Use a fresh report on each computer. Imported reports stay in memory until the tab closes.</p>
 <div class="actions"><label class="import">Import reports<input type="file" id="import" accept=".json" multiple></label>${btn("clear", "Clear")}</div>
 <div id="stations"></div></section>`;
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
