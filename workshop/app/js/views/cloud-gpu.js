// Cloud GPU Compute section helpers and live controller for Fleet view.

import { api } from "../api.js";
import {
  $,
  all,
  btn,
  click,
  closeDialog,
  confirmAction,
  entries,
  esc,
  facts,
  icon,
  label,
  note,
  openDialog,
  select,
  task,
  tiny,
  toast,
} from "../ui.js";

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


export function renderCloudGpuSection(db, projectNames, defaultProject, studyOptions) {
  return `<section class="panel pad" id="cloudGpuSection"><div class="row"><div><h2>Cloud GPU Compute</h2>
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
 }</section>`;
}

export function mountCloudGpu({ db, ticket, getGeneration, schedule }) {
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
            !(await confirmAction(
              `Stop any active remote GPU session and cancel cloud job ${jobId}?`,
              {
                title: "Stop cloud GPU job?",
                confirmLabel: "Kill & stop GPU",
                cancelLabel: "Cancel",
                tone: "danger",
              },
            ))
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

}
