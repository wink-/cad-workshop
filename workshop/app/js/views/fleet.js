// Fleet (hardware, capabilities, local jobs, cloud GPU compute) & Benchmarks/Vision views.

import { api } from "../api.js";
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
  fmt,
  icon,
  label,
  launcherFor,
  note,
  openDialog,
  select,
  table,
  task,
  tiny,
  title,
  toast,
} from "../ui.js";

let reports = [];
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
    "Vulkan devices":
      adapters?.join(", ") ||
      (vulkan.available === false ? "None detected" : "Unknown"),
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
    "Recorded (UTC)",
    "Backend",
    "Test",
    "Result",
    "Evidence",
    "Preview (ms)",
    "Iteration (ms)",
    "Iteration vs CPU",
    "Peak RSS (MiB)",
    "Peak VRAM (MiB)",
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
 ${
   history.length
     ? table(columns, history) +
       "<p>Campaign times are medians of passing pairs. A negative change means a faster edit, save and render cycle than on CPU. Peak RSS measures process memory. Historical results cannot verify a device.</p>"
     : "<p>No local measurements recorded.</p>"
 }
 <details><summary>Software inventory</summary>${table(["Tool", "Installation", "Version", "Matches pin"], software)}</details>
 ${details("Repeat this check from the command line", command)}
 ${["missing", "stale"].includes(c.store) ? `<p>To update the local record, run <code>${launcher} machine refresh</code> in the checkout.</p>` : ""}`;
}

function queuePanel({ items, counts }, demo) {
  if (demo)
    return "<p>No demo jobs. Open <code>cad app</code> in the intended workspace to inspect its private queue.</p>";
  if (!items.length)
    return "<p>No jobs in this workspace. Use <code>cad jobs list</code> to check from the command line.</p>";
  const jobIds = new Set(items.map((j) => j.id));
  const previous = (id) => {
    if (!id) return "";
    const link = jobIds.has(id)
      ? `<button type="button" data-attempt="${esc(id)}" aria-label="Show previous attempt ${esc(id)}">${esc(id)}</button>`
      : `<code>${esc(id)}</code>`;
    return `<small>Retry of ${link}</small>`;
  };
  const when = (time) => esc((time || "").slice(0, 19).replace("T", " "));

  const tblHtml = renderSmartTable({
    id: "local-jobs-table",
    caption: "Recent local jobs",
    filterPlaceholder: "Filter jobs by ID, project, or status…",
    columns: [
      {
        key: "id",
        label: "Job ID",
        type: "text",
        format: (_, job) => `<code>${esc(job.id)}</code>${previous(job.retry_of)}`,
      },
      {
        key: "project",
        label: "Project and task",
        type: "text",
        format: (_, job) => {
          const taskText = [label(job.task), esc(job.study), job.native && "Native"]
            .filter(Boolean)
            .join(" · ");
          return `<strong>${esc(job.project)}</strong><small>${taskText}</small>`;
        },
      },
      {
        key: "status",
        label: "Status and reason",
        type: "text",
        format: (_, job) =>
          `<span class="tag ${job.status === "succeeded" ? "good" : ""}">${label(job.status)}</span>${job.reason ? `<p>${esc(job.reason)}</p>` : ""}`,
      },
      {
        key: "renderer",
        label: "Approved renderer",
        type: "text",
        format: (_, job) =>
          `${esc(job.renderer || "—")}${job.cpu ? "<small>CPU requested</small>" : ""}${job.recorded_renderer ? `<small>Verified ${esc(job.recorded_renderer)}</small>` : ""}`,
      },
      {
        key: "ram_mib",
        label: "RAM / VRAM / disk (MiB)",
        type: "number",
        format: (_, job) =>
          [job.ram_mib, job.vram_mib, job.disk_mib]
            .map((n) => esc(n ?? "—"))
            .join(" / "),
      },
      {
        key: "updated",
        label: "Updated (UTC)",
        type: "text",
        format: (_, job) =>
          `${when(job.updated)}<small>Created ${when(job.created)}</small>`,
      },
      {
        key: "elapsed_s",
        label: "Elapsed (s)",
        type: "number",
        format: (v) => (Number.isFinite(v) ? esc(v.toFixed(1)) : "—"),
      },
    ],
    rows: items,
  });

  return `${facts(counts)}
 <p>Showing ${items.length} recent jobs. A dash means no value was recorded.</p>
 ${tblHtml}`;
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
    const bits = [
      label(job.study || "structural"),
      job.compute || job.gpu_tier,
    ];
    if (job.native) bits.push("Native");
    if (job.spot) bits.push("Spot");
    return esc(bits.join(" · "));
  }
  const res = Array.isArray(job.size) ? job.size.join("×") : "640×400";
  const bits = [job.device || "OPTIX", `${res} @ ${job.samples ?? 24}`];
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
  const tierInfo = gpuTiers?.[job.gpu_tier];
  const directSpend = job.provider === "colab" && job.task === "studio_render";
  const html = `<form id="cloudApproveForm">
    <div class="row"><h1 class="dialogTitle" id="cloudApproveTitle">Verify &amp; Approve Cloud GPU Job</h1><div class="grow"></div>${tiny("cancelCloudApproveTop", "Close", "close")}</div>
    <p><span class="tag ${job.requested_by === "ai" ? "cloudAiTag" : "good"}">${job.requested_by === "ai" ? "Requested by AI" : "Requested by Human"}</span>
    <strong>${esc(job.project)}</strong> · <code>${esc(job.id)}</code></p>
    <p class="notice">${directSpend
      ? "Approving unlocks dispatch on Google Colab, which consumes Colab compute units until the render completes or the watchdog stops the runtime."
      : "This provider/task stages a hash-pinned offline kit locally; no cloud charges occur until you submit the staged bundle manually."}</p>
    ${facts({
      Task: label(job.task),
      Provider: job.provider,
      "GPU tier": tierInfo
        ? `${job.gpu_tier} (${tierInfo.vram_gib} GiB VRAM)`
        : job.gpu_tier,
      Spec: cloudSpecSummary(job),
      Revision: `${job.revision || "—"}${job.source_sha256 ? ` (${job.source_sha256.slice(0, 12)})` : ""}`,
      "Expected / Notice": `${fmtCloudSeconds(job.expected_s)} / ${fmtCloudSeconds(job.notice_s)}`,
      "Warning / Critical": `${fmtCloudSeconds(job.warn_s)} / ${fmtCloudSeconds(job.critical_s)}`,
      "Hard-kill / Heartbeat": `${fmtCloudSeconds(job.hard_timeout_s)} / ${fmtCloudSeconds(job.heartbeat_timeout_s)}`,
    })}
    ${tierInfo ? `<p>${esc(tierInfo.summary)}</p>` : ""}
    <div class="cloudCodeBox">Verification code: <code>${esc(job.approval_code || "")}</code></div>
    <label>Enter verification code<input id="cloudApprovalCodeInput" required autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="Type ${esc(job.approval_code || "")}" autofocus></label>
    <label class="row rememberRow"><input type="checkbox" id="cloudApproveConfirm" required><span>I reviewed the GPU tier, watchdog timeouts, and project revision, and approve this job.</span></label>
    <p id="dialogError" role="alert"></p>
    <div class="row dialogActions">
      ${btn("cancelCloudApprove", "Cancel")}
      <button type="submit" id="confirmCloudApprove" class="primary">${icon("check")}Approve Cloud Job</button>
    </div>
  </form>`;

  openDialog(html, {
    closedBy: "closerequest",
    labelledBy: "cloudApproveTitle",
    focusSelector: "#cloudApprovalCodeInput",
  });
  click("#cancelCloudApproveTop", () => closeDialog());
  click("#cancelCloudApprove", () => closeDialog());
  $("#cloudApproveForm").onsubmit = task(async (e) => {
    e.preventDefault();
    const code = $("#cloudApprovalCodeInput").value.trim();
    if (!code || code !== job.approval_code) {
      $("#dialogError").textContent =
        "Enter the exact verification code shown above.";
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
      closeDialog("approved");
      toast(`Approved cloud job ${job.id}.`);
      await onApproved();
    } finally {
      if (submitBtn.isConnected) submitBtn.disabled = false;
    }
  });
}

function openCloudRejectDialog(job, onRejected) {
  const html = `<form id="cloudRejectForm">
    <div class="row"><h1 class="dialogTitle" id="cloudRejectTitle">Reject Cloud GPU Job</h1><div class="grow"></div>${tiny("cancelCloudRejectTop", "Close", "close")}</div>
    <p>Reject <strong>${esc(job.project)}</strong> (<code>${esc(job.id)}</code>) without running or spending credits.</p>
    <label>Reason (optional)<input id="cloudRejectReason" maxlength="300" placeholder="Rejected by operator" autofocus></label>
    <p id="dialogError" role="alert"></p>
    <div class="row dialogActions">
      ${btn("cancelCloudReject", "Cancel")}
      <button type="submit" id="confirmCloudReject" class="primary">Reject Job</button>
    </div>
  </form>`;

  openDialog(html, {
    closedBy: "any",
    labelledBy: "cloudRejectTitle",
    focusSelector: "#cloudRejectReason",
  });
  click("#cancelCloudRejectTop", () => closeDialog());
  click("#cancelCloudReject", () => closeDialog());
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
      closeDialog("rejected");
      toast(`Rejected cloud job ${job.id}.`);
      await onRejected();
    } finally {
      if (submitBtn.isConnected) submitBtn.disabled = false;
    }
  });
}

function openCloudPreviewDialog(data) {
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

  const html = `<div class="row cloudPreviewHeader">
      <div>
        <h1 class="dialogTitle" id="cloudPreviewTitle">Cloud Studio Render Preview</h1>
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

  openDialog(html, {
    closedBy: "any",
    className: "cloudPreviewDialog",
    labelledBy: "cloudPreviewTitle",
  });
  click("#closeCloudPreviewTop", () => closeDialog());
  click("#closeCloudPreview", () => closeDialog());
}

export function renderFleet(ctx) {
  const { screen, db, getCurrent, getGeneration, schedule } = ctx;
  const ticket = getGeneration();
  const current = getCurrent();
  const projectNames = (db.projects || [])
    .filter((p) => p.kind !== "unknown")
    .map((p) => p.name);
  const defaultProject = projectNames.includes(current?.name)
    ? current.name
    : projectNames[0] || "";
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
 ${["RAM", "VRAM", "Disk"]
   .map(
     (name) =>
       `<label>${name} (MiB)<input name="${name.toLowerCase()}_mib" type="number" min="1" max="2147483647" step="1" inputmode="numeric"></label>`,
   )
   .join("")}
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
    if (!liveEl || ticket !== getGeneration()) return;
    schedule(null);
    try {
      const [st, listData] = await Promise.all([
        cloudStatusCache
          ? Promise.resolve(cloudStatusCache)
          : api("cloud-jobs", { action: "status" }),
        api("cloud-jobs", { action: "list" }),
      ]);
      if (ticket !== getGeneration() || !liveEl.isConnected) return;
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
          if (job) openCloudApproveDialog(job, st?.gpu_tiers, loadCloudGpu);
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
        schedule(() => {
          if (ticket === getGeneration() && liveEl.isConnected) loadCloudGpu();
        }, 4000);
      }
    } catch (error) {
      if (ticket === getGeneration() && liveEl.isConnected)
        liveEl.innerHTML = note(error.message);
    }
  };

  click("#checkCloudUsage", async () => {
    const pill = $("#cloudCuPill");
    const res = await api("cloud-jobs", { action: "usage" });
    if (!pill || ticket !== getGeneration()) return;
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
      const data = await api("jobs");
      panel.innerHTML = queuePanel(data, db.demo);
      bindSmartTable(panel);
      panel.querySelectorAll("tbody tr").forEach((tr, i) => {
        tr.tabIndex = -1;
        if (data.items?.[i]?.id) tr.dataset.jobId = data.items[i].id;
      });
      panel.querySelectorAll("[data-attempt]").forEach((button) => {
        button.onclick = () => {
          const targetId = button.dataset.attempt;
          const row = [...panel.querySelectorAll("tbody tr")].find(
            (r) => r.dataset.jobId === targetId,
          );
          if (row) {
            row.focus();
            row.scrollIntoView({ block: "center" });
          }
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
    if (
      files.length + reports.length > 25 ||
      files.some((f) => f.size > 60000)
    )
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
