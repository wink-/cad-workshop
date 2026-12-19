// Engineering, Drawings, History/Revisions, Materials, Manufacturing, Skills, and Settings views.

import { api } from "../api.js";
import {
  bindEnclosurePlanner,
  getAllSettings,
  getSettingsSchema,
  isSettingsHydrated,
  loadWorkspaceSettings,
  onSettingsChange,
  resetSettings,
  updateSettings,
} from "../settings.js";
import {
  cacheProbedModels,
  getCachedProbedModels,
  getModelRoles,
  renderModelOptionsHtml,
  resetModelRoles,
  setAgentState,
  setRoleConfig,
} from "../agent.js";
import {
  bindExports,
  bindValidation,
  downloads,
  renderAdaptBanner,
} from "../shared.js";
import { bindSmartTable, renderSmartTable } from "../table.js";
import {
  $,
  all,
  btn,
  click,
  closeDialog,
  details,
  download,
  entries,
  esc,
  facts,
  icon,
  label,
  note,
  openDialog,
  select,
  svgURL,
  table,
  tag,
  task,
  tiny,
  title,
  toast,
  warnings,
} from "../ui.js";

export async function renderDrawings(p, ticket, ctx) {
  const { screen, getGeneration } = ctx;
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
      const data = await api("sheet", { file, page: index }, p, {
        abortKey: "sheet",
      });
      src = "data:image/png;base64," + data.image;
      count = data.count;
    } else {
      src = svgURL(
        await (await api("file", { file }, p, { abortKey: "sheet" })).text(),
      );
    }
    if (ticket !== getGeneration() || n !== i) return;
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

export async function renderRevisions(p, ticket, ctx) {
  const { screen, getGeneration, refresh } = ctx;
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
    const r = await api("compare", { base }, p, { abortKey: "compare" });
    if (ticket !== getGeneration() || i !== n) return;
    baseline = r.diff.before.record_sha256;
    $("#restore").disabled = false;
    $("#comparison").innerHTML =
      `<div class="tiles">${["before", "after"].map((which, idx) => `<section class="panel pad"><h3>${idx ? "Current" : "Baseline"} · Revision ${p.revisions.indexOf(r.diff[which].revision) + 1}</h3><img class="compare" alt="${which}" src="${esc(svgURL(r[which]))}"></section>`).join("")}</div>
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

export async function renderMaterials(p, ticket, ctx) {
  const { screen, db, getGeneration } = ctx;
  screen.innerHTML = title("Materials", "Reading the station catalog…");
  const data = await api("materials");
  if (ticket !== getGeneration()) return;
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
 <section class="panel pad"><div class="row"><h2>Catalog</h2><div class="grow"></div></div>
 <div id="inventory"></div>${details("Inventory lots", data.lots)}${details("Price history", data.prices)}</section>`;

  const rows = data.items.map((x) => [
    x.id,
    x.name,
    x.category,
    data.lots.filter((l) => l.id === x.id).reduce((a, b) => a + b.quantity, 0),
    data.prices.filter((l) => l.id === x.id).length,
  ]);
  $("#inventory").innerHTML = renderSmartTable({
    id: "catalog-table",
    caption: "Catalog items",
    filterPlaceholder: "Search name or code…",
    columns: [
      { key: 0, label: "ID", type: "text", isRowHeader: true },
      { key: 1, label: "Item", type: "text" },
      { key: 2, label: "Category", type: "text" },
      { key: 3, label: "On hand", type: "number" },
      { key: 4, label: "Quotes", type: "number" },
    ],
    rows,
  });
  bindSmartTable($("#inventory"));

  click("#cut", async () => {
    const cutData = await api("cut", {}, p);
    if (ticket === getGeneration()) $("#budget").innerHTML = facts(cutData);
  });
  click("#estimate", async () => {
    const r = await api("estimate", { currency: $("#currency").value }, p);
    if (ticket !== getGeneration()) return;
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

function independentReview({ providers, review }, project, db) {
  const providerTable = providers.length
    ? table(
        ["Provider", "Mode", "Local detection"],
        providers.map((item) => [
          item.id,
          item.mode,
          item.detected ? "Detected" : "Not detected",
        ]),
      )
    : `<p>${db.demo ? "Demo mode skips provider discovery and private reviews." : "No providers reported."}</p>`;
  let findings;
  if (review.state === "current") {
    const rows = review.reports.flatMap((report, i) =>
      report.observations.map((entry) => [
        `${i + 1} · ${report.provider}`,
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
        ? table(
            [
              "Reviewer",
              "Field",
              "Target (mm)",
              "Observed (mm)",
              "Finding",
              "Evidence",
            ],
            rows,
          ) +
          "<p>A conflict can reflect an intentional change from the comparison target. Treat reviewer evidence as untrusted text. Agreement alone cannot validate a design.</p>"
        : "<p>No structured observations recorded.</p>");
  } else if (review.state === "stale") {
    findings = note(
      "The saved review no longer matches this design. Prepare a new review.",
    );
  } else if (review.state === "missing") {
    findings = "<p>No independent review has been recorded.</p>";
  } else {
    findings = note(
      "The saved review is unavailable. Check the project locally.",
    );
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

function assemblyInspection(result, project) {
  const command = `<code>cad assembly ${esc(project)} --all-studies</code>`;
  if (result.state !== "current") {
    const message = {
      stale: "The assembly or checked revision has changed.",
      invalid: "The saved inspection is incomplete or unavailable.",
      missing: "This model has no saved native inspection.",
    };
    return `<h2>SolidCraft assembly</h2><p>${message[result.state]} Run ${command} locally to inspect it.</p>`;
  }
  const clashes = result.static || result.motion.some((r) => r.collisions);
  return `<div class="row"><h2>SolidCraft ${esc(result.version)} · Assembly inspection</h2></div>
    <p>${esc(result.solids)} solids · ${esc(result.joints)} joints · ${esc(result.static)} static interferences</p>
    ${clashes ? note("Review the interfering pairs in inspection.json.") : ""}
    ${result.motion.length ? table(["Saved study", "Samples", "Colliding pairs"],
      result.motion.map((r) => [r.study, r.samples, r.collisions])) :
      "<p>Only the saved pose was checked.</p>"}
    <p>Run ${command} to refresh all studies. Contact between samples can be missed.</p>`;
}

export async function renderWork(p, ticket, which, ctx) {
  const { screen, db, go, getGeneration, getCurrent } = ctx;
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
 ${eng ? '<section class="panel pad" id="assemblyInspection" hidden></section>' : ""}
 <section class="panel pad" id="jobs">Loading workflows…</section>
 ${!eng ? `<section class="panel pad"><h2>Saved exports</h2>${downloads(p)}</section>` : ""}`;
  renderAdaptBanner(area, db, go);
  bindValidation(p, getCurrent);
  bindExports(p);
  click("#inspectReview", async () => {
    const panel = $("#independentReview");
    panel.textContent = "Reading the local review…";
    try {
      const data = await api("ai-review", {}, p);
      if (ticket === getGeneration())
        panel.innerHTML = independentReview(data, p.name, db);
    } catch (error) {
      if (ticket === getGeneration()) panel.innerHTML = note(error.message);
    }
  });
  const { keys, assembly } = await api("options", { area }, p);
  if (ticket !== getGeneration()) return;
  if (eng && assembly) {
    $("#assemblyInspection").innerHTML = assemblyInspection(assembly, p.name);
    $("#assemblyInspection").hidden = false;
  }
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
    if (ticket !== getGeneration() || n !== seq) return;
    $("#job").innerHTML =
      `<h3>${s.ready ? "Current settings" : "Example settings"} · src/${eng ? "" : "manufacturing/"}${esc(key)}.toml</h3>
   <pre>${esc(s.text)}</pre><div class="actions">${s.ready ? btn("run", eng ? "Run screening" : "Prepare package", null, "primary") + btn("check", "Verify latest", "check") : btn("init", "Create settings", "plus", "primary")}</div><div id="result"></div>`;
    click("#init", async () => {
      await run("init");
      if (ticket === getGeneration() && n === seq) await choose();
    });
    for (const action of ["run", "check"])
      click("#" + action, async () => {
        $("#result").textContent = "Validating inputs and results…";
        try {
          const r = await run(action, { settings: s.sha });
          if (ticket !== getGeneration() || n !== seq) return;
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
          if (ticket === getGeneration() && n === seq)
            $("#result").innerHTML = note(e.message);
        }
      });
  }
  $("#process").onchange = task(choose);
  await choose();
}

export function renderSkills(ctx) {
  const { screen, db, activeSkills, setActiveSkills } = ctx;
  const active = activeSkills();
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
        const next = all(".tiles input:checked").map((x) => x.value);
        setActiveSkills(next);
        sessionStorage.skills = JSON.stringify(next);
      }),
  );
}

export async function renderSettings(ticket, ctx, initialSection = "workspacePrefsCard") {
  const { screen, db, views, getGeneration, refreshStudioMeta } = ctx;
  const sections = [
    ["workspacePrefsCard", "Workspace", "ruler"],
    ["modelRolesCard", "Model roles", "design"],
    ["subEnginesCard", "Subscriptions", "assistant"],
    ["keyStore", "API keys", "keys"],
  ];
  screen.innerHTML = `<div class="settingsPage">
    ${title(
      "Settings",
      "Workspace preferences, AI models and connections",
      btn("settingsBackToZen", "Back to Zen", "zen"),
    )}
    <div class="settingsNav" role="group" aria-label="Settings sections">
      ${sections.map(([id, name, glyph]) =>
        `<button type="button" aria-controls="${id}" aria-pressed="false">${icon(glyph)}${name}</button>`
      ).join("")}
    </div>
    <section id="workspacePrefsCard" class="panel workspacePrefsCard" aria-label="Workspace preferences" hidden></section>
    <section id="modelRolesCard" class="panel modelRolesCard" aria-label="Model roles" hidden></section>
    <section id="subEnginesCard" class="panel subEngineCard" aria-label="Subscriptions" hidden></section>
    <section id="keyStore" aria-label="API keys" role="status" hidden></section>
  </div>`;

  click("#settingsBackToZen", () => ctx.go("zen"));
  const buttons = all(".settingsNav button", screen);
  let keysLoaded = false;
  const selectSection = (id) => {
    for (const button of buttons) {
      const panel = $("#" + button.getAttribute("aria-controls"), screen);
      panel.hidden = panel.id !== id;
      button.setAttribute("aria-pressed", String(!panel.hidden));
    }
    if (id === "keyStore" && !keysLoaded) {
      keysLoaded = true;
      loadKeyStore();
    }
  };

  const subCard = $("#subEnginesCard");
  const rolesCard = $("#modelRolesCard");
  const prefsCard = $("#workspacePrefsCard");
  const store = $("#keyStore");

  const defaultEngineStubs = [
    {
      id: "opencode",
      name: "OpenCode (ACP)",
      category: "subscription",
      auth_route: "Subscription",
      installed: false,
      ready: false,
      version: "",
      models: [],
      model_labels: {},
      default_model: null,
      detail: "Connects via your local OpenCode subscription login.",
      setup_hint: "Install OpenCode and sign in locally to connect.",
    },
    {
      id: "codex",
      name: "Codex (App Server)",
      category: "subscription",
      auth_route: "Subscription",
      installed: false,
      ready: false,
      version: "",
      models: [],
      model_labels: {},
      default_model: null,
      detail: "Connects via your local ChatGPT Codex subscription login.",
      setup_hint: "Install Codex CLI and sign in locally to connect.",
    },
  ];

  const defaultImageProviders = [
    {
      id: "grounded3d",
      name: "3D Studio only (Off)",
      remote: false,
      ready: true,
      saved: true,
      models: ["grounded-3d"],
      default_model: "grounded-3d",
    },
    {
      id: "gemini",
      name: "Gemini Nano Banana",
      remote: true,
      ready: false,
      saved: false,
      models: ["gemini-nano-banana-3"],
      default_model: "gemini-nano-banana-3",
    },
    {
      id: "openai",
      name: "OpenAI Image",
      remote: true,
      ready: false,
      saved: false,
      models: [
        "gpt-image-2.6-flare",
        "gpt-image-2.6-sunburst",
        "gpt-image-2.5-flare",
        "gpt-image-2.5-sunburst",
      ],
      default_model: "gpt-image-2.6-flare",
    },
  ];

  const subTitleFor = (eng) => {
    if (eng.id === "opencode") return "OpenCode (ACP)";
    if (eng.id === "codex") return "Codex (App Server)";
    return eng.name || eng.id;
  };

  const shortEngineName = (eng, roleId = "") => {
    if (eng.id === "opencode") return "OpenCode";
    if (eng.id === "codex") return "Codex";
    if (eng.id === "offline") {
      return roleId === "design_vision" ? "Offline capture" : "Offline commands";
    }
    return eng.name || eng.id;
  };

  const routeLabelFor = (eng) => {
    const raw = String(eng.auth_route || "").trim();
    if (!raw || /^subscription$/i.test(raw)) return "Subscription";
    return raw;
  };

  const modelIdOf = (m) =>
    typeof m === "string" ? m : String(m?.id || m?.name || "");

  let allEngines = [];
  let subEngines = [];
  let imageProviders = [...defaultImageProviders];
  const probeState = {};

  const applyProbeResult = (engineId, res) => {
    if (!res) return;
    const list = Array.isArray(res.models) ? res.models : [];
    const labels =
      res.model_labels && typeof res.model_labels === "object"
        ? { ...res.model_labels }
        : {};
    if (res.ok) cacheProbedModels(engineId, res);
    probeState[engineId] = {
      ok: Boolean(res.ok),
      models: list,
      vision_models: res.vision_models ?? null,
      model_labels: labels,
      default_model: res.default_model || modelIdOf(list[0]) || null,
      detail:
        res.detail ||
        (res.ok
          ? `Connected · ${list.length} model${list.length === 1 ? "" : "s"} available.`
          : "Could not list models."),
    };
    const subMatch = subEngines.find((x) => x.id === engineId);
    if (subMatch && res.ok) {
      subMatch.ready = true;
      subMatch.models = list;
      subMatch.model_labels = labels;
      if (res.default_model) subMatch.default_model = res.default_model;
    }
    const allMatch = allEngines.find((x) => x.id === engineId);
    if (allMatch && res.ok) {
      allMatch.ready = true;
      allMatch.models = list;
      allMatch.model_labels = labels;
      if (res.default_model) allMatch.default_model = res.default_model;
    }
  };

  const visionModels = {
    gemini: ["gemini-3.5-flash-lite", "gemini-helium", "gemini-3.8-flash"],
    openai: ["gpt-5", "gpt-4.1", "gpt-4.1-mini"],
  };
  const renderModelRoles = () => {
    if (!rolesCard || ticket !== getGeneration()) return;
    const roles = getModelRoles();
    const chatRoleSpecs = [
      {
        id: "design_chat",
        title: "Visual Design & Ideation",
        desc: "Zen Stage 1 chat, layout suggestions, and finish/size updates.",
      },
      {
        id: "studio_cad",
        title: "CAD Edits & Engineering Q&A",
        desc: "Advanced Studio assistant in Projects and Design.",
      },
      {
        id: "design_vision",
        title: "Vision & Blueprint Reading",
        desc: "Read dimensions from photos, sketches and PDF drawings. Choose an image-capable model.",
        allowedEngines: ["offline", "codex", "opencode", "gemini", "openai", "anthropic", "ollama"],
      },
    ];

    const engineOptionSuffix = (eng) => {
      if (eng.id === "offline") return "Local";
      if (eng.id === "ollama") return eng.ready ? "Local AI" : "Not detected";
      if (eng.id === "opencode" || eng.id === "codex" || eng.category === "subscription") {
        if (db.demo) return "Personal only";
        if (!eng.installed) return "Not detected";
        if (!eng.ready) return "Sign in required";
        return eng.id === "codex" ? "ChatGPT Sub" : "Subscription";
      }
      if (db.demo) return "Personal only";
      return eng.ready ? "Key saved" : "No key";
    };

    const isChatEngineSelectable = (eng) => {
      if (!eng) return false;
      if (eng.id === "offline") return true;
      if (db.demo && eng.remote) return false;
      return Boolean(eng.ready);
    };

    const renderChatRoleRow = (spec) => {
      const roleEngines = spec.allowedEngines
        ? spec.allowedEngines
            .map((id) => allEngines.find((e) => e.id === id))
            .filter(Boolean)
        : allEngines;
      const cur = roles[spec.id] || { engine: "offline", model: null };
      const selectedEng =
        roleEngines.find((e) => e.id === cur.engine) ||
        roleEngines[0] || { id: "offline", models: [] };
      const isSub =
        selectedEng.id === "opencode" ||
        selectedEng.id === "codex" ||
        selectedEng.category === "subscription";
      const isVision = spec.id === "design_vision";
      const ps = probeState[selectedEng.id];
      const rawModels =
        (isVision && visionModels[selectedEng.id]) ||
        (ps?.models?.length ? ps.models : null) ||
        (Array.isArray(selectedEng.models) ? selectedEng.models : []);
      const compatible = isVision && isSub ? ps?.vision_models : null;
      const models = Array.isArray(compatible)
        ? rawModels.filter((m) => compatible.includes(modelIdOf(m)))
        : [...rawModels];
      if (isSub && cur.model && !models.some((m) => modelIdOf(m) === cur.model)) {
        models.unshift(cur.model);
      }
      const cached = getCachedProbedModels(selectedEng.id);
      const labelsMap = {
        ...(cached.labels || {}),
        ...(selectedEng.model_labels || {}),
        ...(ps?.model_labels || {}),
      };
      const modelIds = models.map(modelIdOf).filter(Boolean);
      const selectedModel =
        cur.model && modelIds.includes(cur.model)
          ? cur.model
          : (isVision && visionModels[selectedEng.id]?.[0]) || ps?.default_model || selectedEng.default_model || modelIds[0] || "";
      const needsProbe =
        isSub && !db.demo && selectedEng.ready && !rawModels.length;

      let statusHint = "";
      if (needsProbe) {
        statusHint = cur.model ? "" : `Using the ${shortEngineName(selectedEng, spec.id)} default. Load models to choose another.`;
      } else if (selectedEng.id !== "offline" && !isChatEngineSelectable(selectedEng)) {
        statusHint = db.demo
          ? "Disabled in --demo mode; offline capture will be used."
          : selectedEng.setup_hint || selectedEng.detail || "Configure this provider first.";
      }

      if (isVision && isSub && !db.demo && selectedEng.ready) {
        const detail = selectedEng.id === "codex"
          ? "Uses your Codex ChatGPT sign-in."
          : "Uses the selected OpenCode provider and its billing settings.";
        if (compatible?.length === 0) {
          statusHint = "Image input unavailable. Check your connection in Subscriptions.";
        } else if (compatible && !compatible.includes(cur.model || ps.default_model)) {
          statusHint = "The current model is unavailable for images. Choose another model.";
        } else {
          statusHint = [statusHint, detail].filter(Boolean).join(" ");
        }
      }

      const ollamaSuggestions =
        selectedEng.id === "ollama"
          ? [
              ...new Set([
                ...modelIds,
                ...(spec.id === "design_vision"
                  ? ["qwen2.5vl:7b", "llama3.2-vision:11b"]
                  : []),
              ]),
            ]
          : [];

      return `<section class="roleRow" aria-label="${esc(spec.title)}">
          <div class="roleMeta">
            <h3>${esc(spec.title)}</h3>
            <p>${esc(spec.desc)}</p>
            ${statusHint ? `<p class="roleHint" role="status">${esc(statusHint)}</p>` : ""}
          </div>
          <div class="roleControls">
            <select id="roleEngine-${esc(spec.id)}" aria-label="${esc(spec.title)} engine">
              ${roleEngines
                .map((eng) => {
                  const noImages = isVision && probeState[eng.id]?.vision_models?.length === 0;
                  const ok = (!noImages && isChatEngineSelectable(eng)) || eng.id === selectedEng.id;
                  return `<option value="${esc(eng.id)}" ${eng.id === selectedEng.id ? "selected" : ""} ${ok ? "" : "disabled"}>${esc(shortEngineName(eng, spec.id))} · ${noImages ? "No image input" : esc(engineOptionSuffix(eng))}</option>`;
                })
                .join("")}
            </select>
            ${
              selectedEng.id === "ollama"
                ? `<input id="roleOllama-${esc(spec.id)}" type="text" list="roleOllamaList-${esc(spec.id)}" value="${esc(cur.model || selectedEng.default_model || (spec.id === "design_vision" ? "qwen2.5vl:7b" : "qwen3:4b"))}" placeholder="${spec.id === "design_vision" ? "qwen2.5vl:7b" : "qwen3:4b"}" aria-label="${esc(spec.title)} Ollama model" spellcheck="false" autocomplete="off"><datalist id="roleOllamaList-${esc(spec.id)}">${ollamaSuggestions.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>`
                : modelIds.length
                  ? `<select id="roleModel-${esc(spec.id)}" aria-label="${esc(spec.title)} model">${isSub && !cur.model ? '<option value="" selected>Engine default</option>' : ""}${renderModelOptionsHtml(selectedEng.id, models, isSub ? cur.model : selectedModel, labelsMap)}</select>`
                  : ""
            }
            ${
              needsProbe
                ? `<button type="button" id="roleLoad-${esc(spec.id)}" class="loadModelsBtn" data-probe-engine="${esc(selectedEng.id)}">${icon("refresh")}<span>Load models</span></button>`
                : ""
            }
          </div>
        </section>`;
    };

    const primaryChatRowsHtml = chatRoleSpecs
      .filter((s) => s.id !== "design_vision")
      .map(renderChatRoleRow)
      .join("");
    const visionRowHtml = chatRoleSpecs
      .filter((s) => s.id === "design_vision")
      .map(renderChatRoleRow)
      .join("");

    const imgCur = roles.design_image || { engine: "grounded3d", model: null };
    const selectedImgProv =
      imageProviders.find((x) => x.id === imgCur.engine) || imageProviders[0];
    const imgModels = Array.isArray(selectedImgProv?.models)
      ? selectedImgProv.models.filter((m) => m && m !== "grounded-3d")
      : [];
    const selectedImgModel =
      imgCur.model && imgModels.includes(imgCur.model)
        ? imgCur.model
        : selectedImgProv?.default_model || imgModels[0] || "";
    const imgSelectable = (prov) =>
      prov.id === "grounded3d" || (!db.demo && Boolean(prov.ready));
    const imgNeedsKey =
      selectedImgProv.id !== "grounded3d" && !imgSelectable(selectedImgProv);

    const imageRowHtml = `<section class="roleRow" aria-label="Photoreal Concept Images">
      <div class="roleMeta">
        <h3>Photoreal Concept Images</h3>
        <p>Zen Designer "Render realistic" studio images &amp; visual edits.</p>
        ${
          imgNeedsKey
            ? `<p class="roleHint" role="status">${db.demo ? "Photoreal providers require a personal session without --demo." : `Save a ${esc(selectedImgProv.name)} key below to enable photoreal renders.`}</p>`
            : ""
        }
      </div>
      <div class="roleControls">
        <select id="roleEngine-design_image" aria-label="Photoreal image provider">
          ${imageProviders
            .map((prov) => {
              const suffix =
                prov.id === "grounded3d"
                  ? "Local 3D"
                  : db.demo
                    ? "Personal only"
                    : prov.ready
                      ? "Key saved"
                      : "No key";
              const ok = imgSelectable(prov) || prov.id === selectedImgProv.id;
              return `<option value="${esc(prov.id)}" ${prov.id === selectedImgProv.id ? "selected" : ""} ${ok ? "" : "disabled"}>${esc(prov.name)} · ${esc(suffix)}</option>`;
            })
            .join("")}
        </select>
        ${
          selectedImgProv.id !== "grounded3d" && imgModels.length
            ? `<select id="roleModel-design_image" aria-label="Photoreal image model">${renderModelOptionsHtml(selectedImgProv.id, imgModels, selectedImgModel)}</select>`
            : ""
        }
      </div>
    </section>`;

    const enclosureKey = "ai_roles.enclosure_edit";
    const defaults = getAllSettings()[enclosureKey];
    const catalog = getSettingsSchema().find((entry) => entry.key === enclosureKey)?.providers;
    const editable = !db.demo && defaults && catalog?.length;
    const enclosureRow = `<section class="roleRow" id="enclosureRole" aria-label="Enclosure edits">
      <div class="roleMeta">
        <h3>Enclosure edits</h3>
        <p>Prepared OpenSCAD enclosures only. Review each request before sending.</p>
        <p class="roleHint" id="enclosureDefault" role="status"></p>
      </div>
      ${editable ? `<div class="roleControls">
        <select data-planner id="roleEngine-enclosure_edit" aria-label="Enclosure planner"></select>
        <select data-planner-model id="roleModel-enclosure_edit" aria-label="Enclosure model" hidden></select>
        <input data-planner-local type="text" list="enclosureTags" aria-label="Enclosure Ollama model" placeholder="name:tag" spellcheck="false" autocomplete="off" hidden>
        <datalist id="enclosureTags"></datalist>
        ${btn("saveEnclosureRole", "Save default", "", "primary")}
        ${btn("resetEnclosureRole", "Reset to offline")}
      </div>` : ""}</section>`;

    rolesCard.innerHTML = `<div class="keyIntro">
      <div class="row">
        <div class="grow">
          <h2>${icon("design")} Model roles</h2>
          <p>Choose a default engine and model for each task.</p>
        </div>
        <div class="actions">
          ${btn("resetAllRoles", "Reset all to Offline")}
        </div>
      </div>
    </div>
    ${primaryChatRowsHtml}
    ${enclosureRow}
    ${visionRowHtml}
    ${imageRowHtml}`;

    const status = $("#enclosureDefault", rolesCard);
    if (!editable) {
      status.textContent = db.demo ? "Demo uses offline commands." : "Workspace settings unavailable.";
    } else {
      const providers = catalog.map((p) => ({ ...p, model: defaults.models[p.id] || p.model }));
      const saved = providers.find((p) => p.id === defaults.engine);
      const current = saved ? saved.name + " / " + defaults.model : "Offline commands";
      const row = $("#enclosureRole", rolesCard);
      const save = $("#saveEnclosureRole", row);
      const reset = $("#resetEnclosureRole", row);
      const read = bindEnclosurePlanner(row, providers, defaults.engine, (choice) => {
        status.textContent = [`Saved default · ${current}.`, choice.destination].filter(Boolean).join(" ");
        save.disabled = choice.item && !choice.model;
      });
      const commit = async (clear) => {
        const { engine, model } = read();
        const controls = all("select, input, button", row);
        controls.forEach((el) => (el.disabled = true));
        try {
          if (clear) await resetSettings({ keys: [enclosureKey] });
          else await updateSettings({ [enclosureKey]: { engine, model } });
          if (ticket !== getGeneration()) return;
          renderModelRoles();
          toast(clear ? "Enclosure model preferences cleared." : "Enclosure default saved.");
        } catch (error) {
          status.textContent = error.message;
          controls.forEach((el) => (el.disabled = false));
        }
      };
      save.onclick = () => commit(false);
      reset.onclick = () => commit(true);
    }

    click(
      "#resetAllRoles",
      () => {
        resetModelRoles();
        refreshStudioMeta?.();
        renderSubCard();
        renderModelRoles();
        toast("All model roles reset to Offline.");
      },
      rolesCard,
    );

    for (const spec of chatRoleSpecs) {
      const engSel = $("#roleEngine-" + spec.id, rolesCard);
      if (engSel) {
        engSel.onchange = () => {
          const nextEng = engSel.value;
          const engObj = allEngines.find((x) => x.id === nextEng);
          const ps = probeState[nextEng];
          const avail = ps?.models?.length ? ps.models : engObj?.models || [];
          let nextModel = ps?.default_model || engObj?.default_model || modelIdOf(avail[0]) || null;
          if (spec.id === "design_vision") {
            if (nextEng === "ollama") nextModel = "qwen2.5vl:7b";
            if (visionModels[nextEng]) nextModel = visionModels[nextEng][0];
            if (ps?.vision_models && !ps.vision_models.includes(nextModel)) {
              nextModel = ps.vision_models[0] || null;
            }
          }
          if (nextEng === "offline") nextModel = null;
          setRoleConfig(spec.id, nextEng, nextModel);
          refreshStudioMeta?.();
          renderSubCard();
          renderModelRoles();
          toast(`${spec.title} updated to ${shortEngineName(engObj || { id: nextEng }, spec.id)}.`);
        };
      }
      const modSel = $("#roleModel-" + spec.id, rolesCard);
      if (modSel) {
        modSel.onchange = () => {
          const engId = $("#roleEngine-" + spec.id, rolesCard)?.value || "offline";
          setRoleConfig(spec.id, engId, modSel.value);
          refreshStudioMeta?.();
          renderSubCard();
          toast(`${spec.title} model set to ${modSel.value}.`);
        };
      }
      const olInput = $("#roleOllama-" + spec.id, rolesCard);
      if (olInput) {
        olInput.onchange = () => {
          const fallbackModel = spec.id === "design_vision" ? "qwen2.5vl:7b" : "qwen3:4b";
          const nextOllama = olInput.value.trim() || fallbackModel;
          setRoleConfig(spec.id, "ollama", nextOllama);
          refreshStudioMeta?.();
          toast(`${spec.title} model set to ${nextOllama}.`);
        };
      }
      const loadBtn = $("#roleLoad-" + spec.id, rolesCard);
      if (loadBtn) {
        loadBtn.onclick = async () => {
          const targetEng = loadBtn.dataset.probeEngine;
          if (!targetEng) return;
          loadBtn.disabled = true;
          loadBtn.textContent = "Loading…";
          try {
            const res = await api("agent", { action: "models", provider: targetEng });
            if (ticket !== getGeneration()) return;
            applyProbeResult(targetEng, res);
            // Listing models is read-only, even if a saved model is missing.
            if (!res?.ok) toast(res?.detail || "Could not list models.");
            refreshStudioMeta?.();
            renderSubCard();
            renderModelRoles();
          } catch (err) {
            if (ticket === getGeneration()) {
              toast(err.message);
              renderModelRoles();
            }
          }
        };
      }
    }

    const imgEngSel = $("#roleEngine-design_image", rolesCard);
    if (imgEngSel) {
      imgEngSel.onchange = () => {
        const nextEng = imgEngSel.value;
        const provObj = imageProviders.find((x) => x.id === nextEng);
        const nextMod =
          nextEng === "grounded3d"
            ? null
            : provObj?.default_model || provObj?.models?.[0] || null;
        setRoleConfig("design_image", nextEng, nextMod);
        renderModelRoles();
        toast(`Photoreal Concept Images set to ${provObj?.name || nextEng}.`);
      };
    }
    const imgModSel = $("#roleModel-design_image", rolesCard);
    if (imgModSel) {
      imgModSel.onchange = () => {
        const engId = $("#roleEngine-design_image", rolesCard)?.value || "grounded3d";
        setRoleConfig("design_image", engId, imgModSel.value);
        toast(`Photoreal image model set to ${imgModSel.value}.`);
      };
    }
  };

  let renderSubCard = () => {};
  let renderModelRolesRef = () => {};

  const PREF_CATEGORY_TITLES = {
    units: "Units & Precision",
    designer: "Visual Designer",
    wood: "Woodworking & Cut Lists",
    printing: "3D Printing",
    viewer: "3D Viewport",
  };
  const PREF_KEY_LABELS = {
    "units.display_units": "Display units",
    "units.imperial_precision": "Imperial fraction precision",
    "designer.default_start_mode": "Default start mode",
    "designer.default_finish": "Default finish",
    "designer.show_props": "Show tote & keep-out props",
    "wood.default_stock_preset": "Default stock preset",
    "wood.default_kerf_mm": "Default saw kerf (mm)",
    "wood.default_trim_mm": "Default sheet trim (mm)",
    "printing.default_printer_profile": "Default printer profile",
    "viewer.show_edges": "Show model edges",
    "viewer.show_keepouts": "Show keep-out envelopes",
    "viewer.show_hardware": "Show hardware silhouettes",
    "viewer.default_camera": "Default 3D camera",
  };
  const PREF_OPTION_LABELS = {
    "units.display_units": { in: "Inches (in)", mm: "Millimeters (mm)" },
    "units.imperial_precision": { 8: '1/8"', 16: '1/16"', 32: '1/32"' },
    "designer.default_start_mode": { "3d": "Standard 3D CAD", photoreal: "Photoreal First" },
    "wood.default_stock_preset": {
      "us-ply-23-32": 'US Plywood 23/32" (48×96 in)',
      "us-ply-nominal": 'US Plywood 3/4" nominal',
      "baltic-birch-18": "Baltic Birch 18 mm (60×60 in)",
      "metric-18": "Metric Sheet 18 mm (1220×2440)",
    },
    "viewer.default_camera": {
      iso: "Isometric",
      front: "Front",
      top: "Top",
      right: "Right",
    },
  };

  const renderWorkspacePrefs = () => {
    if (!prefsCard || ticket !== getGeneration()) return;
    const schema = getSettingsSchema().filter((s) => s && s.category !== "ai_roles");
    const values = getAllSettings();
    const groups = new Map();
    for (const item of schema) {
      const cat = item.category || "general";
      if (!groups.has(cat)) groups.set(cat, []);
      groups.get(cat).push(item);
    }

    const renderPrefControl = (item) => {
      const key = item.key;
      const val = values[key] !== undefined ? values[key] : item.default;
      const itemLabel = PREF_KEY_LABELS[key] || label(key.split(".").slice(1).join(" "));
      const enumVals = Array.isArray(item.enum)
        ? item.enum
        : Array.isArray(item.values)
          ? item.values
          : Array.isArray(item.options)
            ? item.options
            : null;
      const isBool = item.type === "bool" || item.type === "boolean" || typeof item.default === "boolean";
      const isNum =
        !enumVals &&
        (item.type === "number" ||
          item.type === "float" ||
          item.type === "int" ||
          item.type === "integer" ||
          typeof item.default === "number");

      if (isBool) {
        return `<label class="prefToggle">
          <input type="checkbox" data-pref-key="${esc(key)}" ${val ? "checked" : ""} aria-label="${esc(itemLabel)}">
          <span>${val ? "Enabled" : "Disabled"}</span>
        </label>`;
      }
      if (enumVals && enumVals.length) {
        const optLabels = PREF_OPTION_LABELS[key] || {};
        return `<select data-pref-key="${esc(key)}" aria-label="${esc(itemLabel)}">
          ${enumVals
            .map((opt) => {
              const strOpt = String(opt);
              const optText = optLabels[opt] || optLabels[strOpt] || label(strOpt);
              return `<option value="${esc(strOpt)}" ${String(val) === strOpt ? "selected" : ""}>${esc(optText)}</option>`;
            })
            .join("")}
        </select>`;
      }
      if (isNum) {
        const minAttr = item.min !== undefined && item.min !== null ? `min="${esc(item.min)}"` : "";
        const maxAttr = item.max !== undefined && item.max !== null ? `max="${esc(item.max)}"` : "";
        return `<input type="number" data-pref-key="${esc(key)}" value="${esc(val ?? "")}" ${minAttr} ${maxAttr} step="any" aria-label="${esc(itemLabel)}">`;
      }
      return `<input type="text" data-pref-key="${esc(key)}" value="${esc(val ?? "")}" spellcheck="false" autocomplete="off" aria-label="${esc(itemLabel)}">`;
    };

    const rowsHtml = [...groups.entries()]
      .map(
        ([cat, items]) => `<div class="prefGroup">
          <h3 class="prefGroupHead">${esc(PREF_CATEGORY_TITLES[cat] || label(cat))}</h3>
          ${items
            .map((item) => {
              const titleText =
                PREF_KEY_LABELS[item.key] || label(item.key.split(".").slice(1).join(" "));
              return `<section class="prefRow" aria-label="${esc(titleText)}">
                <div class="prefMeta">
                  <h4>${esc(titleText)}</h4>
                  ${item.description ? `<p>${esc(item.description)}</p>` : ""}
                </div>
                <div class="prefControl">${renderPrefControl(item)}</div>
              </section>`;
            })
            .join("")}
        </div>`,
      )
      .join("");

    const nonRoleKeys = schema.map((s) => s.key);
    prefsCard.innerHTML = `<div class="keyIntro">
      <div class="row">
        <div class="grow">
          <h2>${icon("ruler")} Workspace preferences</h2>
          <p>${db.demo ? "Demo preferences stay in memory for this session." : "Changes save automatically and sync across Studio, CLI and MCP."}</p>
        </div>
        <div class="actions">
          ${btn("resetWorkspacePrefs", "Reset to defaults")}
        </div>
      </div>
    </div>
    ${rowsHtml}`;

    click(
      "#resetWorkspacePrefs",
      async () => {
        await resetSettings({ keys: nonRoleKeys });
        renderWorkspacePrefs();
        toast("Workspace preferences reset to defaults.");
      },
      prefsCard,
    );

    const schemaByKey = new Map(schema.map((item) => [item.key, item]));
    all("[data-pref-key]", prefsCard).forEach((el) => {
      el.onchange = async () => {
        const key = el.dataset.prefKey;
        const spec = schemaByKey.get(key);
        if (!key || !spec) return;
        let nextVal;
        if (el.type === "checkbox") {
          nextVal = Boolean(el.checked);
        } else if (
          el.type === "number" ||
          typeof spec.default === "number" ||
          spec.type === "int" ||
          spec.type === "integer" ||
          spec.type === "number" ||
          spec.type === "float"
        ) {
          nextVal = Number(el.value);
          if (!Number.isFinite(nextVal)) {
            toast("Enter a valid number.");
            renderWorkspacePrefs();
            return;
          }
        } else {
          nextVal = String(el.value ?? "").trim();
        }
        el.disabled = true;
        try {
          await updateSettings({ [key]: nextVal });
          if (ticket !== getGeneration()) return;
          renderWorkspacePrefs();
          const titleText = PREF_KEY_LABELS[key] || label(key);
          toast(`${titleText} updated.`);
        } catch (err) {
          if (ticket === getGeneration()) {
            toast(err.message || "Could not update preference.");
            renderWorkspacePrefs();
          }
        } finally {
          if (el.isConnected) el.disabled = false;
        }
      };
    });
  };

  const loadAiConfig = async () => {
    if (!subCard) return;
    subCard.innerHTML = `<div class="keyIntro"><h2>${icon("assistant")} Subscriptions</h2><p>Checking installed subscription engines…</p></div>`;
    let opts = null;
    let designerStatus = null;
    try {
      [opts, designerStatus] = await Promise.all([
        api("agent", { action: "options" }),
        api("designer", { action: "status" }).catch(() => null),
      ]);
      if (ticket !== getGeneration()) return;
      setAgentState(opts);
    } catch (e) {
      if (ticket !== getGeneration()) return;
      subCard.innerHTML = `<div class="keyIntro"><h2>${icon("assistant")} Subscriptions</h2></div><div class="subEngineRow">${note(e.message)}</div>`;
      rolesCard.innerHTML = note(e.message);
      return;
    }

    const rawList = [
      ...(Array.isArray(opts?.engines) ? opts.engines : []),
      ...(Array.isArray(opts?.providers) ? opts.providers : []),
    ];

    const byId = new Map();
    for (const item of rawList) {
      if (!item?.id) continue;
      let merged = { ...(byId.get(item.id) || {}), ...item };
      if (
        !db.demo &&
        (merged.id === "opencode" || merged.id === "codex" || merged.category === "subscription") &&
        merged.installed &&
        merged.ready
      ) {
        const cached = getCachedProbedModels(merged.id);
        if ((!Array.isArray(merged.models) || !merged.models.length) && cached.models.length) {
          merged.models = cached.models;
          if (!merged.default_model) merged.default_model = cached.default_model;
        }
        if (
          (!merged.model_labels || !Object.keys(merged.model_labels).length) &&
          Object.keys(cached.labels).length
        ) {
          merged.model_labels = { ...cached.labels };
        }
      }
      if (byId.get(item.id)?.model_labels || merged.model_labels) {
        merged.model_labels = {
          ...(byId.get(item.id)?.model_labels || {}),
          ...(merged.model_labels || {}),
        };
      }
      byId.set(item.id, merged);
    }
    allEngines = [...byId.values()];

    subEngines = defaultEngineStubs.map((stub) => {
      const match = byId.get(stub.id);
      return match ? { ...stub, ...match } : stub;
    });
    for (const item of allEngines) {
      if (
        item?.id &&
        item.category === "subscription" &&
        !subEngines.some((e) => e.id === item.id)
      ) {
        subEngines.push(item);
      }
    }

    if (Array.isArray(designerStatus?.providers) && designerStatus.providers.length) {
      imageProviders = defaultImageProviders.map((def) => {
        const match = designerStatus.providers.find((x) => x && x.id === def.id);
        if (!match) return def;
        return {
          ...def,
          ...match,
          name: def.id === "grounded3d" ? "3D Studio only (Off)" : match.name || def.name,
        };
      });
    }

    for (const eng of subEngines) {
      const models = Array.isArray(eng.models) ? eng.models : [];
      const cached = !db.demo ? getCachedProbedModels(eng.id) : { labels: {} };
      const mergedLabels = {
        ...(cached.labels || {}),
        ...(eng.model_labels || {}),
      };
      if (!probeState[eng.id]) {
        probeState[eng.id] = {
          ok: Boolean(eng.ready),
          models,
          vision_models: cached.vision_models ?? null,
          model_labels: mergedLabels,
          default_model: eng.default_model || null,
          detail:
            models.length > 0
              ? `${models.length} model${models.length === 1 ? "" : "s"} loaded.`
              : "",
        };
      }
    }

    renderSubCard = () => {
      if (!subCard || ticket !== getGeneration()) return;
      const roles = getModelRoles();

      subCard.innerHTML = `<div class="keyIntro">
        <div class="row">
          <div class="grow">
            <h2>${icon("assistant")} Subscriptions</h2>
            <p>Sign in locally, load your models, then assign them under Model roles. OpenCode uses your configured provider and may incur charges.</p>
          </div>
        </div>
        ${
          db.demo
            ? note(
                "Subscription engine probing is disabled in --demo. Start cad app --open in your personal workspace to connect.",
              )
            : ""
        }
      </div>
      ${subEngines
        .map((eng) => {
          const ps = probeState[eng.id] || {};
          const models = Array.isArray(ps.models) ? ps.models : [];
          const modelIds = models.map(modelIdOf).filter(Boolean);
          const inUse =
            roles.design_chat.engine === eng.id ||
            roles.studio_cad.engine === eng.id ||
            roles.design_vision.engine === eng.id;
          return `<section class="subEngineRow" aria-label="${esc(subTitleFor(eng))}">
            <div class="row">
              <div class="grow">
                <div class="row">
                  <h2>${esc(subTitleFor(eng))}</h2>
                  <span class="tag ${eng.installed ? "good" : "emptyKey"}">${eng.installed ? "Installed" : "Not detected"}</span>
                  ${eng.version ? `<span class="tag emptyKey">v${esc(eng.version)}</span>` : ""}
                  <span class="routeTag">${esc(routeLabelFor(eng))}</span>
                  ${modelIds.length ? `<span class="tag good">${modelIds.length} model${modelIds.length === 1 ? "" : "s"}</span>` : ""}
                  ${inUse ? '<span class="tag good">Active in roles</span>' : ""}
                </div>
                <p>${esc(eng.detail || eng.setup_hint || "")}</p>
                ${
                  !eng.installed && eng.setup_hint && eng.setup_hint !== eng.detail
                    ? `<p class="minor">${esc(eng.setup_hint)}</p>`
                    : ""
                }
              </div>
              <div class="actions">
                <button type="button" id="probe-${esc(eng.id)}" class="${modelIds.length ? "" : "primary"}" ${db.demo ? "disabled" : ""}>${icon("refresh")}<span>${modelIds.length ? "Refresh models" : "Connect & list models"}</span></button>
              </div>
            </div>
            <p class="keyResult${ps.ok ? " accepted" : ""}" id="probeMsg-${esc(eng.id)}" role="status">${esc(ps.detail || "")}</p>
          </section>`;
        })
        .join("")}`;

      for (const eng of subEngines) {
        click(
          "#probe-" + eng.id,
          async () => {
            const btnEl = $("#probe-" + eng.id, subCard);
            const msgEl = $("#probeMsg-" + eng.id, subCard);
            if (btnEl) btnEl.disabled = true;
            if (msgEl) {
              msgEl.className = "keyResult";
              msgEl.textContent = `Connecting to ${subTitleFor(eng)}…`;
            }
            try {
              const res = await api("agent", {
                action: "models",
                provider: eng.id,
              });
              if (ticket !== getGeneration()) return;
              applyProbeResult(eng.id, res);
              refreshStudioMeta?.();
              renderSubCard();
              renderModelRoles();
            } catch (err) {
              if (ticket !== getGeneration()) return;
              if (btnEl) btnEl.disabled = false;
              if (msgEl) msgEl.textContent = err.message || "Could not list models.";
            }
          },
          subCard,
        );
      }
    };

    renderModelRolesRef = renderModelRoles;
    renderSubCard();
    renderModelRoles();
    renderWorkspacePrefs();
  };

  const loadKeyStore = async () => {
    if (!store) return;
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
    if (ticket !== getGeneration()) return;
    store.removeAttribute("role");
    store.innerHTML = `<section class="panel keyList">
      <div class="keyIntro"><h2>${icon("keys")} API keys</h2>
      <p>Stored locally in ${esc(data.store)}. Test sends the saved key to the provider shown below for a read-only access check. No prompts, drawings or model calls are involved.</p></div>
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
        if (ticket !== getGeneration()) return;
        item.saved = result.saved;
        draw(
          row,
          item,
          result.saved
            ? "Saved locally. Choose Test to check access."
            : "Local copy removed.",
        );
        if (action === "set" || action === "remove") {
          refreshStudioMeta();
          loadAiConfig();
        }
      }
      click("#set-" + provider, () => {
        const html = `<div class="row"><h1 class="dialogTitle" id="keyDlgTitle">${saved ? "Replace" : "Add"} ${esc(name)} key</h1>
          <div class="grow"></div>${tiny("cancel", "Cancel", "close")}</div>
          <p>${saved ? "Saving replaces the existing local key." : "The key stays in " + esc(data.store) + "."} It won't be displayed again.</p>
          <label>API key<input type="password" autocomplete="off" id="newKey" autocapitalize="none" spellcheck="false" required autofocus></label>
          <p id="dialogError" role="alert"></p>
          ${btn("saveKey", saved ? "Replace key" : "Save key", "", "primary")}`;
        let locked = false;
        const dlg = openDialog(html, {
          closedBy: "closerequest",
          labelledBy: "keyDlgTitle",
          focusSelector: "#newKey",
          onCancel: (e) => {
            if (locked) e.preventDefault();
          },
          onClose: () => {
            const inp = $("#newKey");
            if (inp) inp.value = "";
          },
        });
        const input = $("#newKey");
        click("#cancel", () => closeDialog());
        click("#saveKey", async () => {
          if (!input.reportValidity()) return;
          const pending = change("set", { key: input.value });
          input.value = "";
          locked = true;
          input.disabled = $("#cancel").disabled = true;
          try {
            await pending;
            closeDialog("saved");
          } finally {
            locked = false;
            if (dlg?.isConnected) {
              input.disabled = $("#cancel").disabled = false;
            }
          }
        });
        input.onkeydown = (e) => {
          if (e.key === "Enter") $("#saveKey").click();
        };
      });
      click("#remove-" + provider, async () => {
        if (
          confirm(
            `Remove the saved ${name} key from this computer? This leaves it active at the provider.`,
          )
        ) {
          await change("remove");
        }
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
  };

  const unsubSettings = onSettingsChange(({ changedKeys }) => {
    if (ticket !== getGeneration()) return;
    if (changedKeys.some((k) => k.startsWith("ai_roles."))) {
      renderSubCard();
      renderModelRolesRef();
    }
    if (changedKeys.some((k) => !k.startsWith("ai_roles."))) {
      const focused = document.activeElement;
      const editingInput =
        focused &&
        prefsCard?.contains(focused) &&
        (focused.tagName === "INPUT" && focused.type !== "checkbox");
      if (!editingInput) renderWorkspacePrefs();
    }
  });
  views?.push({
    dispose() {
      unsubSettings();
    },
  });

  if (!isSettingsHydrated()) {
    await loadWorkspaceSettings({ demo: Boolean(db.demo) }).catch(() => null);
    if (ticket !== getGeneration()) return;
  }
  renderWorkspacePrefs();
  for (const button of buttons) {
    button.onclick = () => selectSection(button.getAttribute("aria-controls"));
  }
  selectSection(initialSection);
  rolesCard.textContent = "Loading model roles…";
  await loadAiConfig();
}
