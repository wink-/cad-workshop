// Benchmarks, vision comparison replay, and stack rollout/adoption view.

import { api } from "../api.js";
import {
  $,
  all,
  btn,
  click,
  confirmAction,
  details,
  download,
  entries,
  esc,
  fmt,
  label,
  note,
  table,
  task,
  title,
} from "../ui.js";

let selectedRun;
let baselineRun;
let activeBenchTab = "agents";
let stackInvSlot = "all";
let stackCmpSlot = "all";
const _eventHandlers = new WeakMap();
function on(el, event, fn) {
  if (!el) return;
  let map = _eventHandlers.get(el);
  if (!map) {
    map = new Map();
    _eventHandlers.set(el, map);
  }
  const prev = map.get(event);
  if (prev) el.removeEventListener(event, prev);
  if (typeof fn === "function") {
    map.set(event, fn);
    el.addEventListener(event, fn);
  } else {
    map.delete(event);
  }
}
function stackStatusClass(status) {
  if (status === "superior_candidate" || status === "adopted") return "good";
  if (status === "blocked" || status === "expired" || status === "rejected")
    return "bad";
  return "warn";
}
function rolloutStageClass(stage) {
  if (stage === "promoted") return "good";
  if (stage === "canary") return "warn";
  if (stage === "shadow") return "info";
  return "";
}
function formatLastProof(lp) {
  if (!lp || typeof lp !== "object") return "";
  const outcome = lp.fallback_used ? "Fallback used" : lp.passed ? "Passed" : "Failed";
  const parts = [];
  parts.push(esc(outcome));
  if (lp.case_name === "synthetic_plate_m4") {
    parts.push("M4 test plate");
    if (lp.passed && lp.incumbent_ms == null) parts.push("Analytical reference only");
  } else if (lp.case_name) parts.push(esc(lp.case_name));
  if (Number.isFinite(lp.max_bbox_delta_mm))
    parts.push(`bbox Δ ${fmt(lp.max_bbox_delta_mm)} mm`);
  if (Number.isFinite(lp.volume_delta_pct))
    parts.push(`vol Δ ${fmt(lp.volume_delta_pct)}%`);
  if (
    Number.isFinite(lp.incumbent_ms) &&
    Number.isFinite(lp.candidate_ms) &&
    lp.candidate_ms > 0
  ) {
    parts.push(`Candidate ${fmt(lp.candidate_ms)} ms · Original ${fmt(lp.incumbent_ms)} ms`);
  }
  if (lp.error) parts.push(esc(lp.error));
  if (lp.at) parts.push(esc(lp.at));
  return parts.join(" · ");
}
function rolloutCard(r, candidates) {
  const ps = r.proof_summary;
  const current = candidates.find((a) => a.id === r.backend_id) || candidates[0];
  const detected = current.available === true;
  const active = ["incumbent", "shadow"].includes(r.stage) ? r.incumbent_id : r.backend_id;
  const scope = r.slot === "brep_kernel" ? "Mechanical parts" : "Enclosure edits";
  const label = esc(current.name);
  const options = candidates.map((a) =>
    `<option value="${esc(a.id)}"${a === current ? " selected" : ""}>${esc(a.name)}</option>`
  ).join("");
  const disabled = (stage, blocked = false) => r.stage === stage || blocked ? " disabled" : "";
  return `<div class="row">
      <h3>${label}</h3><span class="stackTag ${rolloutStageClass(r.stage)}">${esc(r.stage)}</span>
    </div>
    <p class="stackRolloutProof">${scope} · ${esc(active)} active · ${detected ? "CLI detected" : "CLI missing"}</p>
    <fieldset>
      <div class="stackRolloutControls">
        <select data-rollout-backend="${esc(r.slot)}" aria-label="Candidate adapter for ${esc(r.slot)}"${candidates.length === 1 ? " hidden" : ""}>${options}</select>
        <button type="button" class="primary" data-rollout-act="prove"${detected ? "" : " disabled"}>Test ${label}</button>
        <span>${fmt(ps.consecutive_passes)} consecutive ${ps.consecutive_passes === 1 ? "pass" : "passes"}</span>
      </div>
      <div class="stackRolloutResult" role="status" aria-live="polite">
        ${!detected ? "Check the local CLI installation and refresh." :
          formatLastProof(ps.last_proof) || "No results yet. Run a local check to start."}
      </div>
      <p class="stackRolloutProof">${fmt(ps.passes)} passed · ${fmt(ps.failures)} failed · ${fmt(ps.fallbacks)} fallbacks</p>
      <input type="text" data-rollout-rationale="${esc(r.slot)}" placeholder="Reason for changing stage (optional)" aria-label="Rollout rationale for ${esc(r.slot)}">
      <div class="stackRolloutActions">
        <button type="button" data-rollout-act="shadow"${disabled("shadow", !detected)}>Start Shadow</button>
        <button type="button" data-rollout-act="canary"${disabled("canary", !detected || ps.passes < 1)}>Move to Canary</button>
        <button type="button" data-rollout-act="promoted"${disabled("promoted", !detected || !ps.ready_to_promote)}>Promote</button>
        <button type="button" data-rollout-act="rollback"${disabled("incumbent")}>Rollback</button>
      </div>
    </fieldset>`;
}
function stackTrialTemplate(overview, cmpSlot) {
  const allComponents = overview?.components || [];
  const isAll = !cmpSlot || cmpSlot === "all";
  const targetSlot = isAll ? "mesh_compiler" : cmpSlot;
  const slotComponents = allComponents.filter((c) => c.slot === targetSlot);
  const incumbent = isAll
    ? slotComponents.find((c) => c.id === "openscad")?.id ||
      slotComponents[0]?.id ||
      "openscad"
    : slotComponents[0]?.id || allComponents[0]?.id || "";
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  return {
    filename: `stack-trial-${targetSlot}.json`,
    data: {
      slot: targetSlot,
      incumbent_id: incumbent,
      candidate_name: "example-candidate",
      candidate_version: "0.1.0",
      candidate_license: "Apache-2.0",
      source_url: "https://example.org/candidate/releases/v0.1.0",
      tested_on: today,
      evidence_kind: "benchmark_trial",
      adoption_mode: "adapter",
      evidence_sha256: "0".repeat(64),
      notes: "Replace placeholders with measured trial evidence before adopting.",
      metrics: {
        tolerance_pass: true,
        max_error_mm: 0,
        incumbent_runtime_ms: 1000,
        candidate_runtime_ms: 1000,
        incumbent_memory_mib: 256,
        candidate_memory_mib: 256,
        feature_parity_pct: 95,
        regression_count: 0,
        repeat_count: 1,
      },
      policy: {
        source_verified: null,
        license_verified: null,
        free_to_use: null,
        maintenance_reviewed: null,
        isolated: null,
        least_privilege: null,
        offline: null,
        rollback_tested: null,
      },
    },
  };
}
function renderStackSubtabs(overview, invSlot, cmpSlot) {
  const slots = overview.slots || [];
  const components = (overview.components || []).filter(
    (c) => invSlot === "all" || c.slot === invSlot,
  );
  const records = overview.records || [];
  const slotMap = Object.fromEntries(slots.map((s) => [s.id, s.label]));
  const slotFilterOpts = `<select id="stackSlotSelect" aria-label="Filter stack slot"><option value="all" ${invSlot === "all" ? "selected" : ""}>All slots (${slots.length})</option>${slots.map((s) => `<option value="${esc(s.id)}" ${s.id === invSlot ? "selected" : ""}>${esc(s.label)}</option>`).join("")}</select>`;
  const invHtml = `<section class="panel pad">
    <div class="benchIntro"><div><h2>Stack Inventory</h2>
    <p>${fmt(overview.summary.installed_components)} installed · ${fmt(overview.summary.missing_components)} missing · ${fmt(overview.summary.total_components)} tracked across ${fmt(slots.length)} slots. Detection uses metadata and filesystem checks only.</p></div>
    <div class="actions">${slotFilterOpts}${btn("stackRefresh", "Refresh", "refresh")}</div></div>
    ${overview.summary.integrity_ok ? "" : note("Ledger integrity issue: " + (overview.summary.integrity_issues || []).join(" "))}
    <div class="tiles">${slots
      .map((s) => {
        const group = (overview.components || []).filter(
          (c) => c.slot === s.id,
        );
        const present = group.filter((c) => c.installed).length;
        return `<section class="panel pad"><small>${esc(s.id)}</small><h3>${esc(s.label)}</h3><p>${esc(s.description)}</p><p><strong>${present} / ${group.length}</strong> installed</p></section>`;
      })
      .join("")}</div>
    ${table(
      [
        "Component",
        "Slot",
        "License",
        "Pinned",
        "Detected",
        "Status",
        "Skills",
        "Purpose",
      ],
      components.map((c) => [
        c.name + " (" + c.id + ")",
        slotMap[c.slot] || c.slot,
        c.license,
        c.pinned_version,
        c.detected_version || "—",
        c.installed ? "Installed" : "Missing",
        (c.skills || []).join(", "),
        c.purpose,
      ]),
    )}
  </section>`;

  const cmpSlotOpts = `<select id="stackCmpSlot" aria-label="Comparison slot"><option value="all" ${cmpSlot === "all" ? "selected" : ""}>All slots (${slots.length})</option>${slots.map((s) => `<option value="${esc(s.id)}" ${s.id === cmpSlot ? "selected" : ""}>${esc(s.label)}</option>`).join("")}</select>`;
  const cmpRecords = records.filter(
    (r) => cmpSlot === "all" || r.slot === cmpSlot,
  );
  const cmpHtml = `<section class="panel pad">
    <div class="benchIntro"><div><h2>Candidate Comparisons</h2>
    <p>Compare recorded candidate benchmark trials against incumbents without launching candidate binaries. Upload a trial JSON up to 64 KiB or download a starter template.</p></div>
    <div class="actions">${cmpSlotOpts}${btn("stackTemplate", "Trial template", "download")}<label class="import">Load trial JSON<input id="stackTrialFile" type="file" accept=".json" aria-label="Load candidate benchmark trial JSON"></label>${btn("stackVerify", "Verify ledger", "check")}</div></div>
    <div id="stackUploadStatus" role="status"></div>
    <div id="stackVerifyOut" role="status"></div>
    <div id="stackCmpTable">${
      cmpRecords.length
        ? table(
            [
              "Candidate",
              "Slot",
              "Incumbent",
              "Mode",
              "Status",
              "Runtime Δ%",
              "Speedup",
              "Memory Δ%",
              "Parity %",
              "Tested",
              "Expires",
            ],
            cmpRecords.map((r) => [
              r.candidate_name + " " + r.candidate_version,
              slotMap[r.slot] || r.slot,
              r.incumbent_id,
              r.adoption_mode === "adapter" ? "Adapter" : "Drop-in",
              r.status,
              r.comparison.runtime_change_pct + "%",
              r.comparison.speedup_x + "×",
              r.comparison.memory_change_pct + "%",
              r.comparison.parity_pct + "%",
              r.tested_on,
              r.expires_on,
            ]),
          )
        : "<p>No candidate benchmark trials recorded for this slot yet. Load a trial JSON above or use <code>cad stack record</code> to add evidence.</p>"
    }</div>
  </section>`;

  const rollouts = Object.values(overview.rollouts || {});
  const adapters = Array.isArray(overview.adapters) ? overview.adapters : [];
  const assembly = adapters.find((a) => a.slot === "assembly" && a.role === "incumbent");
  const rolloutHtml = `<section class="panel pad">
    <h2>Engine checks</h2>
    ${assembly ? `<article class="stackRolloutCard" aria-label="Native assemblies">
      <div class="row"><h3>Native assemblies · ${esc(assembly.name)}</h3>
        <span class="stackTag">${assembly.available ? "CLI detected" : "CLI missing"}</span></div>
      <p>Check joints and interference in <code>src/assembly.sc</code> with <code>cad assembly NAME</code>.
        Add <code>--all-studies</code> to check saved motion. Part builds use the B-Rep setting below.</p>
    </article>` : ""}
    <h3>Part and enclosure trials</h3>
    <p>Test a four-hole plate locally. Each test records one result and leaves the active engine unchanged.</p>
    <div class="stackRolloutGrid">${rollouts.map((r) => {
      const candidates = adapters.filter((a) => a.slot === r.slot && a.role === "candidate");
      if (!candidates.length) return "";
      return `<article class="stackRolloutCard" data-slot="${esc(r.slot)}" aria-label="${esc(slotMap[r.slot] || r.slot)}">
        ${rolloutCard(r, candidates)}
      </article>`;
    }).join("")}</div>
    <p class="stackRolloutProof">Shadow compares both engines. Canary uses the candidate with automatic fallback after one pass. Promotion requires three consecutive passes and stops on an error. Rollback restores the original engine.</p>
  </section>`;

  const adoptHtml = `${rolloutHtml}<section class="panel pad">
    <h2>Adoption &amp; Skill Readiness</h2>
    <p>Adoption records an explicit human review decision in the local ledger only. Pinned dependencies and app manifests remain untouched.</p>
    <div id="stackAdoptStatus" role="status"></div>
    ${
      records.length
        ? records
            .map((r) => {
              const eligible =
                r.status === "superior_candidate" || r.status === "comparable";
              const items = (r.checklist || [])
                .map((c) => `<li>${c.done ? "✓" : "○"} ${esc(c.label)}</li>`)
                .join("");
              const decideForm = eligible
                ? `<div class="stackDecide" data-decide-id="${esc(r.id)}">
                    <input type="text" data-rationale="${esc(r.id)}" placeholder="Review rationale (required)" aria-label="Decision rationale for ${esc(r.candidate_name)}">
                    <label class="stackCheck"><input type="checkbox" data-skill="${esc(r.id)}">Skill reviewed</label>
                    <button type="button" class="primary" data-act="adopted" data-id="${esc(r.id)}">Adopt</button>
                    <button type="button" data-act="rejected" data-id="${esc(r.id)}">Reject</button>
                  </div>`
                : r.decision_rationale
                  ? `<p><strong>Decision note:</strong> ${esc(r.decision_rationale)}</p>`
                  : "";
              return `<section class="panel pad">
                <div class="row"><h3>${esc(r.candidate_name)} ${esc(r.candidate_version)}</h3><span class="stackTag ${stackStatusClass(r.status)}">${esc(r.status)}</span><span class="grow"></span><small>${esc(r.slot)} vs ${esc(r.incumbent_id)} · ${r.adoption_mode === "adapter" ? "adapter" : "drop-in"}</small></div>
                <p>Suggested skill: <code>${esc(r.suggested_skill_id)}</code> · Existing skills: ${esc((r.incumbent_skills || []).join(", "))}</p>
                <p>${esc((r.reasons || []).join(" "))}</p>
                <ul>${items}</ul>
                ${decideForm}
              </section>`;
            })
            .join("")
        : "<p>No candidates waiting for adoption review.</p>"
    }
  </section>`;
  return { invHtml, cmpHtml, adoptHtml };
}

function visionComparison(summary) {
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
    "Provider",
    "Model",
    "Scored attempts",
    "Correct fields",
    "Unknown readings",
    "Missed defects",
    "False positives",
    "Numeric checks",
    "Disputed citations",
  ];
  const usage = summary.providers.map((p) => [
    p.provider,
    p.transport || "Unavailable",
    measured(p.median_seconds, 3),
    measured(p.peak_rss_mib, 1),
    metric(p.cost_usd),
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
 ${
   paired.length
     ? `<details><summary>Paired fields against Codex</summary>
 <p>Only fields scored for both providers contribute to gains and regressions.</p>
 ${table(["Provider", "Paired fields", "Coverage", "Gains", "Regressions"], paired)}</details>`
     : ""
 }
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

export async function renderBenchmarks(ticket, ctx) {
  const { screen, go, getGeneration } = ctx;
  const request = (action, params = {}) =>
    api("benchmark", { action, ...params });
  const stackRequest = (action, params = {}) =>
    api("stack-benchmarks", { action, ...params });
  const live = () => getGeneration() === ticket;
  const get = (action, params = {}) =>
    request(action, { id: selectedRun, ...params });
  const [data, stackData] = await Promise.all([
    request("catalog"),
    stackRequest("overview").catch(() => null),
  ]);
  if (!live()) return;
  const { runs, tasks: cases } = data;
  if (!runs.some((x) => x.id === selectedRun)) selectedRun = runs.at(-1)?.id;
  if (!runs.some((x) => x.id === baselineRun)) baselineRun = runs[0]?.id;
  const options = (id, name, chosen) =>
    `<select id="${id}" aria-label="${name}">${runs.map((r) => `<option value="${esc(r.id)}" ${r.id === chosen ? "selected" : ""}>${esc([r.agent, r.model, r.trial, r.id.slice(0, 6)].join(" · "))}</option>`).join("")}</select>`;
  const stackViews = stackData
    ? renderStackSubtabs(stackData, stackInvSlot, stackCmpSlot)
    : null;
  const subTabs = `<div class="stackTabs" role="tablist" aria-label="Benchmark views">
    <button type="button" role="tab" data-btab="agents" aria-selected="${activeBenchTab === "agents"}">Agent &amp; Vision</button>
    <button type="button" role="tab" data-btab="inventory" aria-selected="${activeBenchTab === "inventory"}">Stack Inventory</button>
    <button type="button" role="tab" data-btab="compare" aria-selected="${activeBenchTab === "compare"}">Comparisons</button>
    <button type="button" role="tab" data-btab="adoption" aria-selected="${activeBenchTab === "adoption"}">Adoption &amp; Skills</button>
  </div>`;
  screen.innerHTML =
    title(
      "Agent benchmarks",
      `Six CAD challenges · ${esc(data.suite)} · Stack inventory & candidate benchmarks`,
      btn("pack", "Challenge pack", "download"),
    ) +
    subTabs +
    `<div id="btab-agents" ${activeBenchTab === "agents" ? "" : "hidden"}>` +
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
 }</div>
 <div id="btab-inventory" ${activeBenchTab === "inventory" ? "" : "hidden"}>${stackViews ? stackViews.invHtml : note("Stack inventory unavailable.")}</div>
 <div id="btab-compare" ${activeBenchTab === "compare" ? "" : "hidden"}>${stackViews ? stackViews.cmpHtml : note("Stack comparisons unavailable.")}</div>
 <div id="btab-adoption" ${activeBenchTab === "adoption" ? "" : "hidden"}>${stackViews ? stackViews.adoptHtml : note("Adoption readiness unavailable.")}</div>`;
  all("[data-btab]").forEach((b) =>
    on(b, "click", () => {
      activeBenchTab = b.dataset.btab;
      all("[data-btab]").forEach((x) =>
        x.setAttribute("aria-selected", String(x.dataset.btab === activeBenchTab)),
      );
      for (const name of ["agents", "inventory", "compare", "adoption"]) {
        const panel = $("#btab-" + name);
        if (panel) panel.hidden = name !== activeBenchTab;
      }
    }),
  );
  if ($("#stackSlotSelect"))
    on($("#stackSlotSelect"), "change", (e) => {
      stackInvSlot = e.target.value;
      activeBenchTab = "inventory";
      renderBenchmarks(ticket, ctx);
    });
  if ($("#stackCmpSlot"))
    on($("#stackCmpSlot"), "change", (e) => {
      stackCmpSlot = e.target.value;
      activeBenchTab = "compare";
      renderBenchmarks(ticket, ctx);
    });
  click("#stackTemplate", () => {
    if (!stackData) return;
    const tpl = stackTrialTemplate(stackData, stackCmpSlot);
    download(
      tpl.filename,
      new Blob([JSON.stringify(tpl.data, null, 2)], {
        type: "application/json",
      }),
    );
  });
  if ($("#stackTrialFile"))
    on(
      $("#stackTrialFile"),
      "change",
      task(async (e) => {
        const input = e.currentTarget;
        const file = input.files[0];
        e.target.value = "";
        if (!file) return;
        const status = $("#stackUploadStatus");
        input.disabled = true;
        if (status) status.textContent = "Validating and recording trial JSON…";
        try {
          if (file.size > 65536)
            throw Error("Choose a trial JSON file up to 64 KiB.");
          const text = new TextDecoder("utf-8", { fatal: true }).decode(
            await file.arrayBuffer(),
          );
          if (!live() || (status && !status.isConnected)) return;
          let parsed;
          try {
            parsed = JSON.parse(text);
          } catch {
            throw Error("Invalid JSON file.");
          }
          if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
            throw Error("Trial JSON must be a single JSON object.");
          const { op: _op, action: _action, ...payload } = parsed;
          const saved = await stackRequest("record", payload);
          if (!live()) return;
          activeBenchTab = "compare";
          await renderBenchmarks(ticket, ctx);
          if (!live()) return;
          const nextStatus = $("#stackUploadStatus");
          if (nextStatus) {
            nextStatus.innerHTML = `<p class="stackUploadOk">Recorded <strong>${esc(saved.candidate_name)} ${esc(saved.candidate_version)}</strong> · <span class="stackTag ${stackStatusClass(saved.status)}">${esc(saved.status)}</span> (${esc(saved.slot)} vs ${esc(saved.incumbent_id)})</p>`;
          }
        } catch (error) {
          if (live() && status && status.isConnected)
            status.innerHTML = note(error.message);
        } finally {
          if (input.isConnected) input.disabled = false;
        }
      }),
    );
  click("#stackRefresh", () => renderBenchmarks(ticket, ctx));
  click("#stackVerify", async () => {
    const out = $("#stackVerifyOut");
    const ver = await stackRequest("verify");
    if (!live() || !out) return;
    out.innerHTML = ver.ok
      ? `<p>Integrity verified (${fmt(ver.checked)} journal entries).</p>`
      : note("Integrity check failed: " + (ver.issues || []).join(" "));
  });
  all("[data-act]").forEach((b) =>
    on(
      b,
      "click",
      task(async () => {
        const id = b.dataset.id;
        const decision = b.dataset.act;
        const rationale = (
          $(`[data-rationale="${CSS.escape(id)}"]`)?.value || ""
        ).trim();
        const skillReviewed = Boolean(
          $(`[data-skill="${CSS.escape(id)}"]`)?.checked,
        );
        const status = $("#stackAdoptStatus");
        try {
          await stackRequest("decide", {
            id,
            decision,
            rationale,
            skill_reviewed: skillReviewed,
          });
          if (live()) {
            activeBenchTab = "adoption";
            await renderBenchmarks(ticket, ctx);
          }
        } catch (err) {
          if (live() && status) status.innerHTML = note(err.message);
        }
      }),
    ),
  );
  all(".stackRolloutCard").forEach((card) => {
    on(card, "click", async (event) => {
      const button = event.target.closest("[data-rollout-act]");
      if (!button || button.disabled || card.getAttribute("aria-busy") === "true") return;
      const slot = card.dataset.slot;
      const action = button.dataset.rolloutAct;
      const backend_id = $("[data-rollout-backend]", card).value;
      const rationale = $("[data-rollout-rationale]", card).value;
      const status = $("[role=status]", card);
      const control = $("fieldset", card);
      card.setAttribute("aria-busy", "true");
      control.disabled = true;
      status.textContent = action === "prove" ? "Checking plate dimensions, volume and bores…" : "Updating stage…";
      try {
        const response = action === "prove"
          ? await stackRequest("rollout_prove", { slot, backend_id })
          : action === "rollback"
            ? await stackRequest("rollout_rollback", { slot, rationale: rationale.trim() })
            : await stackRequest("rollout_set", { slot, backend_id, stage: action, rationale: rationale.trim() });
        if (!live() || !card.isConnected) return;
        const candidates = stackData.adapters.filter((a) => a.slot === slot && a.role === "candidate");
        const result = action === "prove" ? response.rollout : response;
        card.innerHTML = rolloutCard(result, candidates);
        if (action === "prove") $("[data-rollout-rationale]", card).value = rationale;
        const next = $(`[data-rollout-act="${action}"]:enabled`, card) || $("button:enabled", card);
        next?.focus({ preventScroll: true });
      } catch (err) {
        if (live()) status.innerHTML = note(err.message);
      } finally {
        control.disabled = false;
        card.removeAttribute("aria-busy");
      }
    });
  });
  async function perform(operation) {
    const status = $("#benchStatus");
    status.textContent = "Checking entries against the workshop engine…";
    $("#control").disabled = $("#entry").disabled = true;
    try {
      const r = await operation();
      if (!live()) return;
      selectedRun = r.sha256;
      await renderBenchmarks(ticket, ctx);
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
      !(await confirmAction(
        "Clear all benchmark reports in this session? Save a copy of each report you need first.",
        {
          title: "Clear benchmark session?",
          confirmLabel: "Clear session",
          cancelLabel: "Cancel",
          tone: "danger",
        },
      ))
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
        diff.rows.map((r) => [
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
