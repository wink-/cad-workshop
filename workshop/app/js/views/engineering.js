// Engineering, Drawings, History/Revisions, Materials, Manufacturing, Skills, and Settings views.

import { api } from "../api.js";
import { paramUnit } from "./design.js";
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
  confirmAction,
  copyBtn,
  details,
  download,
  entries,
  esc,
  facts,
  label,
  note,
  select,
  svgURL,
  table,
  task,
  tiny,
  title,
  toast,
  warnings,
} from "../ui.js";

export { renderSettings } from "./settings-view.js";

export async function renderDrawings(p, ticket, ctx) {
  const { screen, getGeneration } = ctx;
  const files = [
    ...new Set([
      "review.svg",
      ...p.files.filter((n) => n.endsWith(".pdf")),
      ...(p.drawing_files || []),
    ]),
  ];
  const docLabel = (name) =>
    name === "mfg-drawing/drawing.pdf"
      ? "Engineering drawing (PDF)"
      : label(name);
  const docSelect = `<select id="document" aria-label="document">${files.map((x) => `<option value="${esc(x)}">${docLabel(x)}</option>`).join("")}</select>`;
  const hint =
    files.length === 1 && ["part", "custom", "profile"].includes(p.kind)
      ? note(
          "Generate a dimensioned multi-view PDF under Manufacturing → Drawing.",
        )
      : "";
  screen.innerHTML =
    title(
      label(p.name),
      "Saved dimensions and drawing sheets",
      docSelect + btn("download", "Download", "download"),
    ) +
    hint +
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
    download(file.split("/").pop(), await api("file", { file }, p));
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
    `<div id="restoreError" role="alert" hidden></div><div id="comparison">${earlier.length ? "Comparing verified revisions…" : note("One saved revision. Edit a parameter and save to compare builds.")}</div>
  <section class="panel pad"><h2>Build history</h2>${table(
    ["Revision", "Build ID"],
    [...p.revisions].reverse().map((v, i) => [p.revisions.length - i, v]),
  )}</section>`;
  if (!earlier.length) return;
  let baseline,
    n = 0;
  const clearRestoreError = () => {
    const el = $("#restoreError");
    if (el) {
      el.hidden = true;
      el.innerHTML = "";
    }
  };
  async function compare() {
    clearRestoreError();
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
      !(await confirmAction(
        "Replace design.toml with " +
          base +
          " and rebuild? Previous builds will remain available.",
        {
          title: "Restore revision?",
          confirmLabel: "Restore & rebuild",
          cancelLabel: "Cancel",
        },
      ))
    )
      return;
    clearRestoreError();
    try {
      await api("restore", { base, baseline }, p);
    } catch (err) {
      const msg = err?.message || "Could not restore revision.";
      const el = $("#restoreError");
      if (el) {
        el.innerHTML = note(msg);
        el.hidden = false;
      }
      toast(msg);
      return;
    }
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
 <div id="inventory"></div>${details("Inventory lots", data.lots)}${details("Retailer listings", data.listings)}${details("Price history", data.prices)}</section>`;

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
    const budget = $("#budget");
    if (budget) budget.textContent = "Generating cut plan…";
    try {
      const cutData = await api("cut", {}, p);
      if (ticket === getGeneration()) $("#budget").innerHTML = facts(cutData);
    } catch (err) {
      if (ticket === getGeneration())
        $("#budget").innerHTML = note(err.message || "Could not generate cut plan.");
    }
  });
  click("#estimate", async () => {
    const budget = $("#budget");
    if (budget) budget.textContent = "Estimating quantities…";
    try {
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
    } catch (err) {
      if (ticket === getGeneration())
        $("#budget").innerHTML = note(err.message || "Could not estimate quantities.");
    }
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
 <details><summary>Offline review commands</summary><div class="codeCopyRow"><pre>${esc(steps)}</pre>${copyBtn(steps, "Copy", "Copy offline review commands")}</div></details>`;
}

function assemblyInspection(result, project) {
  const rawCommand = `cad assembly ${project} --all-studies`;
  const command = `<span class="codeCopyRow"><code>${esc(rawCommand)}</code>${copyBtn(rawCommand, "Copy", "Copy SolidCraft command")}</span>`;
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

function formatSavedMetrics(metrics, sourceUnits) {
  if (!metrics || typeof metrics !== "object") return metrics;
  const out = {};
  for (const [k, v] of entries(metrics)) {
    const lower = k.toLowerCase();
    if (
      (lower.startsWith("parameters.") || lower.startsWith("estimate.")) &&
      typeof v === "number" &&
      Number.isFinite(v)
    ) {
      const u = paramUnit(k, sourceUnits);
      out[k] = u ? `${v} ${u}` : v;
    } else {
      out[k] = v;
    }
  }
  return out;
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
    `<div id="adaptBanner"></div><div id="validation"></div>${eng ? `<section class="panel pad"><h2>Saved measurements</h2>${warnings(p.findings)}${facts(formatSavedMetrics(p.metrics, p.units))}${details("Assumptions", p.assumptions)}</section>` : ""}
 ${eng ? `<section class="panel pad"><div class="row"><h2>Independent design review</h2><div class="grow"></div>${btn("inspectReview", "Inspect review", "search")}</div>
 <p>Read saved observations and check provider readiness. Cloud execution is disabled. Verify findings against the CAD measurements before changing the design.</p>
 <div id="independentReview" role="status"></div></section>` : ""}
 ${eng ? '<section class="panel pad" id="assemblyInspection" hidden></section>' : ""}
 <section class="panel pad" id="jobs">Loading workflows…</section>
 ${!eng ? '<section class="panel pad" id="mfgHistory" hidden></section>' : ""}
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
  const { keys, assembly, jobs } = await api("options", { area }, p);
  if (ticket !== getGeneration()) return;
  if (!eng && Array.isArray(jobs) && jobs.length) {
    const host = $("#mfgHistory");
    if (host) {
      host.innerHTML =
        `<h2>Recent manufacturing jobs (${jobs.length})</h2>` +
        `<div class="scroll"><table><thead><tr>${["Job", "Process", "Summary", "Warnings", "Downloads"].map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>` +
        jobs
          .map((j) => {
            const links = [];
            if (j.has_archive) {
              links.push(
                `<button type="button" class="copyBtn" data-mfg-dl="${esc(j.folder)}" data-mfg-file="package.zip">package.zip</button>`,
              );
            }
            if (j.has_platter_3mf) {
              links.push(
                `<button type="button" class="copyBtn" data-mfg-dl="${esc(j.folder)}" data-mfg-file="platter.3mf">platter.3mf</button>`,
              );
            }
            if (j.is_platter) {
              links.push(
                `<button type="button" class="copyBtn" data-mfg-dl="${esc(j.folder)}" data-mfg-file="preview.svg">preview.svg</button>`,
              );
            }
            const warns = j.warnings_count ? String(j.warnings_count) : "0";
            return `<tr><td>${esc(j.folder ?? "—")}</td><td>${esc(j.process ?? "—")}</td><td>${esc(j.summary ?? "—")}</td><td>${esc(warns)}</td><td>${links.join(" ") || "—"}</td></tr>`;
          })
          .join("") +
        `</tbody></table></div>`;
      all("[data-mfg-dl]", host).forEach((b) => {
        b.onclick = async () => {
          const folder = b.dataset.mfgDl;
          const file = b.dataset.mfgFile;
          try {
            const blob = await api("mfg-artifact", { folder, file }, p);
            download(`${p.name}-${folder}-${file}`, blob);
          } catch (err) {
            toast(err.message || "Could not download manufacturing artifact.");
          }
        };
      });
      host.hidden = false;
    }
  }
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
   <div class="codeCopyRow"><pre>${esc(s.text)}</pre>${copyBtn(s.text, "Copy TOML", "Copy settings TOML")}</div><div class="actions">${s.ready ? btn("run", eng ? "Run screening" : "Prepare package", null, "primary") + btn("check", "Verify latest", "check") : btn("init", "Create settings", "plus", "primary")}</div><div id="result"></div>`;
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

