// Fleet (hardware, capabilities, local jobs, cloud GPU compute) & Benchmarks re-export.

import { api } from "../api.js";
import { bindSmartTable, renderSmartTable } from "../table.js";
import {
  $,
  all,
  btn,
  click,
  copyBtn,
  details,
  download,
  entries,
  esc,
  facts,
  label,
  launcherFor,
  note,
  select,
  table,
  task,
  title,
} from "../ui.js";
import { mountCloudGpu, renderCloudGpuSection } from "./cloud-gpu.js";

export { renderBenchmarks } from "./benchmarks.js";

let reports = [];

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
  const probeCmd = data.blender
    ? `${launcher} hardware-probe --save`
    : `${launcher} doctor --profile render`;
  const advice = data.blender
    ? `To test devices and save the selection, run <span class="codeCopyRow"><code>${esc(probeCmd)}</code>${copyBtn(probeCmd, "Copy", "Copy hardware probe command")}</span> in the checkout, then inspect again.`
    : `Blender was not found. Check the installation with <span class="codeCopyRow"><code>${esc(probeCmd)}</code>${copyBtn(probeCmd, "Copy", "Copy doctor command")}</span>.`;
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
 <details><summary>Repeat this check from the command line</summary><div class="codeCopyRow"><pre>${esc(command)}</pre>${copyBtn(command, "Copy", "Copy machine recommend command")}</div></details>
 ${["missing", "stale"].includes(c.store) ? `<p>To update the local record, run <span class="codeCopyRow"><code>${esc(launcher)} machine refresh</code>${copyBtn(`${launcher} machine refresh`, "Copy", "Copy machine refresh command")}</span> in the checkout.</p>` : ""}`;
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
 ${renderCloudGpuSection(db, projectNames, defaultProject, studyOptions)}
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


  mountCloudGpu({ db, ticket, getGeneration, schedule });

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
