import { api } from "../api.js";
import { confirmAction, download, esc, readFileAsDataUrl } from "../ui.js";
import { view } from "../../viewer.js";
import { createStudioView, swapCanvas } from "../studio-render.js";

// A display mesh stays in its rest frame. All degrees of freedom are evaluated
// in Python, so preview, CAD export and the collision study share one solver.
function meshOf(part) {
  const [x, y, z] = part.size.map((n) => n / 2);
  const points = [],
    faces = [];
  const rim =
    part.kind === "wheel"
      ? Array.from({ length: 24 }, (_, i) => [
          x * Math.cos((i * Math.PI) / 12),
          z * Math.sin((i * Math.PI) / 12),
        ])
      : [
          [-x, -z],
          [x, -z],
          [x, z],
          [-x, z],
        ];
  const n = rim.length;
  for (const depth of [-y, y])
    for (const [a, b] of rim)
      points.push([a, depth, b].map((v, i) => v + part.center[i]));
  for (let i = 0; i < n; i++) {
    const j = (i + 1) % n;
    faces.push([i, i + n, j + n], [i, j + n, j]);
    if (i > 0 && i < n - 1) faces.push([0, i, i + 1], [n, n + i + 1, n + i]);
  }
  const color = (part.color || "#dfae70")
    .slice(1)
    .match(/../g)
    .map((s) => parseInt(s, 16));
  return {
    id: part.id,
    label: part.id,
    group: part.group || "",
    kind: part.kind || "box",
    role: part.role || "model",
    joint: part.joint,
    color,
    original: color,
    faces,
    rest: points,
    points: points.map((p) => p.slice()),
  };
}

function computeSweptBounds(parts, frames, samples = 17) {
  if (!parts?.length || !frames) return null;
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  const work = parts.map(meshOf);
  const count = Math.max(2, samples);
  for (let s = 0; s < count; s++) {
    const u = s / (count - 1);
    place(work, frames, u, []);
    for (const mesh of work) {
      for (const p of mesh.points) {
        for (let k = 0; k < 3; k++) {
          if (p[k] < min[k]) min[k] = p[k];
          if (p[k] > max[k]) max[k] = p[k];
        }
      }
    }
  }
  if (!Number.isFinite(min[0])) return null;
  return { min, max };
}

// Bore centres on the rails are drawn as markers, never as additional
// material. The STEP export contains the actual through holes and recesses.
function displayParts(parts) {
  const result = parts.map(meshOf);
  for (const p of parts) {
    if (!p.recess) continue;
    const [side, diameter] = p.recess;
    for (const [x, z] of p.holes) {
      const center = [
        p.center[0] + x,
        p.center[1] + side * (p.size[1] / 2 + 0.1),
        p.center[2] + z,
      ];
      result.push(
        meshOf({
          id: p.id,
          joint: p.joint,
          kind: "wheel",
          center,
          size: [diameter, 0.15, diameter],
          color: "#525e66",
        }),
      );
    }
  }
  return result;
}

function place(meshes, frames, u, events) {
  const hit = new Set(
    events.filter((e) => u >= e.start && u <= e.end).flatMap((e) => [e.a, e.b]),
  );
  for (const mesh of meshes) {
    const track = frames[mesh.joint],
      v = u * (track.length - 1);
    const k = Math.min(track.length - 2, Math.floor(v)),
      r = v - k;
    const [dx, dy, dz, f] = track[k].map(
      (a, j) => a * (1 - r) + track[k + 1][j] * r,
    );
    const c = Math.cos(f),
      s = Math.sin(f);
    mesh.color =
      hit.has(mesh.id) || hit.has(mesh.joint) ? [235, 65, 42] : mesh.original;
    mesh.rest.forEach(([x, y, z], i) => {
      const p = mesh.points[i];
      p[0] = dx + x * c - z * s;
      p[1] = dy + y;
      p[2] = dz + x * s + z * c;
    });
  }
}

const option = (id, text) => `<option value="${esc(id)}">${esc(text)}</option>`;
const line = (text, cls = "") => `<p class="${cls}">${esc(text)}</p>`;
const stamp = (sec) =>
  Math.floor(sec / 60) + ":" + String(Math.floor(sec % 60)).padStart(2, "0");

// Joint controls write into the same editable mechanism definition.
// After a free-form edit the definition owns the pending changes.
function jointControls(joints) {
  const number = (i, field, axis, v) =>
    `<label>${field} ${axis === "" ? "" : "XYZ"[axis]}<input type="number" step="any" data-drive="${i}" data-field="${field}" data-axis="${axis}" value="${v}"></label>`;
  return joints
    .map((j, i) => {
      const fields = ["degrees", "travel", "pivot", "follower"].flatMap(
        (key) => {
          if (!(key in j)) return [];
          return Array.isArray(j[key])
            ? j[key].map((v, k) => number(i, key, k, v))
            : [number(i, key, "", j[key])];
        },
      );
      return `<details class="zmJoint"><summary>${esc(j.id)} · ${esc(j.type)}</summary>${line("Parent · " + (j.parent || "ground"))}<div class="zmFields">${fields.join("")}</div></details>`;
    })
    .join("");
}

function renderMotionEditor(ctx) {
  const { $, panel, dialog, draft, preview, at, change, notice, onAdopt } = ctx;
  panel.innerHTML = `<h3>${esc(draft.kind === "folding" ? "Folding table" : draft.kind === "assembly" ? "Joint assembly" : "Designer concept")}</h3>
    ${
      draft.parameters
        ? `<p>Example sizes in inches. The orange box is the planer envelope on fixed shelf 2. Check your stock and tool dimensions.</p>
      <div class="zmFields">${Object.entries(draft.parameters)
        .map(
          ([k, v]) =>
            `<label>${esc(k.replaceAll("_", " "))}<input type="number" step="any" data-key="${esc(k)}" value="${esc(String(v))}">${draft.evidence?.[k] ? `<small>${draft.evidence[k].unit_inferred ? "Inferred unit" : "Video estimate"} · ${stamp(draft.evidence[k].seconds)}</small>` : ""}</label>`,
        )
        .join("")}</div>`
        : draft.assembly
          ? `<p>Adjust travel and pivot coordinates in millimeters. Set the rotation in degrees.</p><fieldset id="zmJoints">${jointControls(draft.assembly.joints)}</fieldset>`
          : `<label>Revise offline<input id="zmPrompt" placeholder="Describe an edit"></label>`
    }
    <details><summary>${draft.assembly ? "Joints & bodies" : "Concept specification"}</summary>
    <textarea id="zmSpec" spellcheck="false" ${draft.parameters ? "readonly" : ""}></textarea></details>
    <button class="zmPrimary" id="zmApply">Update preview</button>
    ${draft.spec ? `<button id="zmUse">Use in Zen Designer</button>` : ""}
    <label>Revision history<select id="zmHistory">${draft.history.map((h) => option(h.digest, h.change + " · " + h.digest.slice(0, 10))).join("")}</select></label>
    <button id="zmRestore">Restore as new revision</button>`;
  $("Spec").value = JSON.stringify(draft.assembly || draft.spec, null, 2);
  if ($("Joints")) {
    $("Joints").oninput = ({ target }) => {
      const { drive, field, axis } = target.dataset;
      if (!field) return;
      const model = JSON.parse($("Spec").value);
      const j = model.joints[Number(drive)];
      if (axis === "") j[field] = target.valueAsNumber;
      else j[field][Number(axis)] = target.valueAsNumber;
      $("Spec").value = JSON.stringify(model, null, 2);
    };
    $("Spec").oninput = () => {
      $("Joints").disabled = true;
      notice("Update the preview to refresh joint controls.");
    };
  }
  at("Apply", () =>
    change(
      "revise",
      draft.parameters
        ? {
            parameters: Object.fromEntries(
              [...panel.querySelectorAll("[data-key]")].map((e) => [
                e.dataset.key,
                Number(e.value),
              ]),
            ),
          }
        : draft.assembly
          ? { assembly: JSON.parse($("Spec").value) }
          : { spec: JSON.parse($("Spec").value), prompt: $("Prompt").value },
    ),
  );
  at("Use", () => {
    onAdopt(draft, preview);
    dialog.close();
  });
  at("Restore", () => change("restore", { revision: $("History").value }));
}

function renderMotionSource(ctx) {
  const { $, panel, dialog, draft, call, target, at, change, task, resetMedia, getMediaState, setMediaState, isBusy, getPage } = ctx;
  const v = draft.video;
  const fields =
    draft.parameters || draft.spec?.dimensions || draft.spec || {};
  const keys = Object.keys(fields).filter(
    (k) =>
      typeof fields[k] === "number" &&
      (draft.parameters || k.endsWith("_mm")),
  );
  const row = (e, key) =>
    `<li><strong>${v?.url ? `<a href="${esc(v.url)}&amp;t=${e.seconds}s" target="_blank" rel="noopener noreferrer">${stamp(e.seconds)}</a>` : stamp(e.seconds)} · ${esc(e[key])}</strong>${esc(e.evidence)}</li>`;
  panel.innerHTML = `<h3>Reference intake</h3>
    <p>${draft.references.length} / 12 files · Local processing only</p>
    <div class="zmRefs">${draft.references.map((r, i) => `<figure><img hidden alt="Reference ${i + 1}"><figcaption>${esc((r.seconds == null ? "#" + (i + 1) : stamp(r.seconds)) + " · " + r.source_kind.replaceAll("_", " "))}</figcaption></figure>`).join("")}</div>
    <label>Paste photos or choose files<input type="file" multiple id="zmFile" accept="image/png,image/jpeg,image/webp,image/svg+xml,application/pdf,video/mp4,video/webm"></label>
    <video id="zmVideo" hidden controls muted></video><button hidden id="zmSnap">Attach current frame</button>
    ${draft.spec ? '<label class="zmCheck"><input type="checkbox" id="zmAdopt"> Use offline interpretation for this concept</label>' : ""}
    <label>YouTube source<input type="url" id="zmURL" placeholder="https://youtu.be/…"></label>
    <label>Captions · TXT, VTT or SRT<input type="file" id="zmText" accept=".txt,.srt,.vtt"></label>
    <textarea id="zmTranscript" placeholder="Paste the transcript with timestamps"></textarea>
    <button id="zmAnalyze" class="zmPrimary">Extract evidence</button>
    <p>Paste captions from Show transcript or supply them via MCP. A link alone records no measurements.</p>
    ${
      v
        ? `<h3>Video evidence</h3>${line(v.note)}
    ${
      v.dimensions.length && keys.length
        ? `<label>Dimension candidate<select id="zmDim">${v.dimensions.map((x) => option(x.id, stamp(x.seconds) + " · " + x.reading)).join("")}</select></label>
    <p id="zmEvidence"></p><label>Apply to<select id="zmField">${keys.map((k) => option(k, k)).join("")}</select></label><button id="zmBind">Apply as estimate</button>`
        : ""
    }
    <details><summary>${v.dimensions.length} dimensions</summary><ol>${v.dimensions.map((x) => row(x, "reading")).join("")}</ol></details>
    <details><summary>${v.sequence.length} construction cues</summary><ol>${v.sequence.map((x) => row(x, "action")).join("")}</ol></details>
    <details><summary>${v.relationships.length} joint hints</summary><ol>${v.relationships.map((x) => row(x, "joint")).join("")}</ol></details>`
        : ""
    }`;
  if (draft.references.length) {
    const refs = [...panel.querySelectorAll(".zmRefs img")];
    call("thumbnails", target())
      .then(({ images }) =>
        images.forEach((url, i) => {
          if (url && refs[i]?.isConnected) {
            refs[i].src = url;
            refs[i].hidden = false;
          }
        }),
      )
      .catch(() => {
        /* The reference metadata remains visible. */
      });
  }
  const setVideo = () => {
    const { clipURL, clipTime } = getMediaState();
    const el = $("Video");
    el.src = clipURL;
    el.hidden = false;
    $("Snap").hidden = false;
    el.onloadedmetadata = () => {
      if (clipTime <= el.duration) el.currentTime = clipTime;
    };
  };
  if (getMediaState().clipURL) setVideo();
  $("URL").value = v?.url || "";
  if ($("Dim")) {
    const showDimension = () => {
      const item = v.dimensions.find((d) => d.id === $("Dim").value);
      $("Evidence").textContent = item.evidence;
      return item;
    };
    $("Dim").onchange = () => {
      const cue = showDimension();
      if (getMediaState().clipURL && cue.seconds <= $("Video").duration)
        $("Video").currentTime = cue.seconds;
    };
    showDimension();
  }
  at("Bind", () =>
    change("revise", { bindings: { [$("Field").value]: $("Dim").value } }),
  );
  at("Analyze", () =>
    change("video", {
      url: $("URL").value,
      transcript: $("Transcript").value,
    }),
  );
  $("Text").onchange = () =>
    task(async () => {
      const f = $("Text").files[0];
      if (f) {
        if (f.size > 500000) throw Error("Choose a shorter caption segment.");
        $("Transcript").value = await f.text();
      }
    });
  const attach = (data_url, filename, mime_type, seconds) =>
    change("intake", {
      data_url,
      filename,
      mime_type,
      seconds,
      adopt: !!$("Adopt")?.checked,
    });
  const attachFiles = (files) =>
    task(async () => {
      const f = files[0];
      if (!f) return;
      if (
        files.length > 1 &&
        files.some((file) => file.type.startsWith("video/"))
      )
        throw Error("Choose one video at a time.");
      if (f.type.startsWith("video/")) {
        resetMedia();
        setMediaState({ clipName: draft.name, clipURL: URL.createObjectURL(f) });
        setVideo();
      } else {
        if (files.length + draft.references.length > 12)
          throw Error("Choose up to 12 references per draft.");
        if (files.reduce((sum, file) => sum + file.size, 0) > 12582912)
          throw Error("Choose up to 12 MiB at a time.");
        const [main, ...additional_references] = await Promise.all(
          files.map(async (file) => ({
            data_url: await readFileAsDataUrl(file),
            filename: file.name || "pasted.png",
            mime_type: file.type,
          })),
        );
        await change("intake", {
          ...main,
          additional_references,
          adopt: !!$("Adopt")?.checked,
        });
      }
    });
  $("File").onchange = () => attachFiles(Array.from($("File").files));
  dialog.onpaste = (event) => {
    if (getPage() !== "source" || !draft || !event.clipboardData?.files?.length)
      return;
    event.preventDefault();
    if (!isBusy()) attachFiles(Array.from(event.clipboardData.files));
  };
  at("Snap", async () => {
    const el = $("Video");
    el.pause();
    const c = document.createElement("canvas");
    if (!el.videoWidth) throw Error("Wait for the video to load.");
    c.width = Math.min(1920, el.videoWidth);
    c.height = Math.round((el.videoHeight * c.width) / el.videoWidth);
    c.getContext("2d").drawImage(el, 0, 0, c.width, c.height);
    await attach(
      c.toDataURL("image/jpeg", 0.94),
      "frame.jpg",
      "image/jpeg",
      el.currentTime,
    );
  });
}

function renderMotionChecks(ctx) {
  const { $, panel, draft, call, target, at, stop, frame, getU, getStudy, setStudy } = ctx;
  if (!draft.assembly) {
    panel.innerHTML =
      "<h3>Static concept</h3><p>Use Build to check this design, or create a joint assembly for a travel study.</p>";
    return;
  }
  const r = getStudy();
  panel.innerHTML = `<h3>Motion study</h3><p>Sample the entire travel and check loop closure, floor clearance and part interference.</p>
    <label>Positions<input type="number" id="zmSamples" min="2" max="1001" value="${r?.samples || 901}"></label>
    <button class="zmPrimary" id="zmRun">Check travel</button>
    ${
      r
        ? `<h3 class="${r.passed ? "zmPass" : "zmBad"}">${r.passed ? "Travel clear" : r.interval_count + " conflict interval" + (r.interval_count === 1 ? "" : "s")}</h3>
      ${line(r.samples + " positions · " + r.tests + " body pairs")}
      ${line("Maximum closure error " + r.closure_error_mm + " mm")}
      ${r.tool_margin ? line("Tool margin " + r.tool_margin.margin_mm.toFixed(2) + " mm at " + (100 * r.tool_margin.position).toFixed(1) + "% travel") + `<button data-to="${r.tool_margin.position}">Show closest approach</button>` : ""}
      ${r.intervals.map((x) => `<button data-to="${(x.start + x.end) / 2}">${esc(x.a + " / " + x.b)} · ${esc(x.kind)} · ${(x.start * 100).toFixed(1)}–${(x.end * 100).toFixed(1)}%</button>`).join("")}
      ${r.interval_count > r.intervals.length ? line("Showing the first 64 intervals.") : ""}
      ${line(r.limitation)}`
        : ""
    }`;
  at("Run", async () => {
    const result = await call("study", {
      ...target(),
      samples: Number($("Samples").value),
    });
    const nextStudy = result.study;
    setStudy(nextStudy);
    $("Marks").innerHTML = nextStudy.intervals
      .map(
        (e) =>
          `<rect x="${e.start * 1000}" y="0" width="${Math.max(3, (e.end - e.start) * 1000)}" height="5" rx="2" fill="#c74428"/>`,
      )
      .join("");
    stop();
    frame(getU());
    renderMotionChecks(ctx);
  });
  for (const b of panel.querySelectorAll("[data-to]"))
    b.onclick = () => {
      stop();
      frame(Number(b.dataset.to));
    };
}

function renderMotionBuilds(ctx) {
  const { $, panel, draft, call, target, at, task, notice, getProof, setProof } = ctx;
  const proof = getProof();
  panel.innerHTML = `<h3>Checked candidate</h3><p>Prepare an isolated build for this revision. Saving it as a new project is a separate action.</p>
    <button class="zmPrimary" id="zmPrepare">${draft.prepared ? "Inspect prepared build" : "Prepare CAD"}</button>
    ${
      proof
        ? `<h3>Review · ${esc(draft.digest.slice(0, 10))}</h3>
    ${
      proof.exports
        ? ["start", "middle", "end"]
            .map((key) => [key, proof.exports[key]])
            .map(
              ([key, item]) =>
                `<button data-file="${esc(key)}">STEP · ${esc(key)}</button>${line(item.solids + " solids · " + item.size_mm.map((x) => +x.toFixed(2)).join(" × ") + " mm")}`,
            )
            .join("") +
          line(
            proof.study.samples + " travel samples · Mesh readback passed",
          ) +
          line(proof.study.limitation)
        : "<p>CAD generated. Check the findings below.</p>"
    }
    <details><summary>Checks and findings</summary><pre>${esc(JSON.stringify(proof, null, 2))}</pre></details>
    <button id="zmGuide">Review instructions</button><pre id="zmGuideText"></pre>
    <button id="zmSave" class="zmPrimary">Save as new project</button>`
        : ""
    }`;
  at("Prepare", async () => {
    notice("Building and reopening CAD…");
    const r = await call("promote", target());
    setProof(r.proof);
    draft.prepared = r.prepared;
    notice("");
    renderMotionBuilds(ctx);
  });
  at("Guide", async () => {
    const guide = (await call("instructions", target())).guide;
    $("GuideText").textContent = Array.isArray(guide.steps)
      ? guide.steps
          .map(
            (s, i) =>
              String(i + 1) +
              ". " +
              (typeof s === "string" ? s : JSON.stringify(s)),
          )
          .join("\n\n")
      : JSON.stringify(guide, null, 2);
  });
  for (const b of panel.querySelectorAll("[data-file]"))
    b.onclick = () =>
      task(async () => {
        const blob = await call("download", {
          ...target(),
          pose: b.dataset.file,
        });
        download(draft.name + "-" + b.dataset.file + ".step", blob);
      });
  at("Save", async () => {
    if (
      !(await confirmAction(
        "Save " +
          draft.name +
          " as a new local project from " +
          draft.digest.slice(0, 10) +
          "?",
        {
          title: "Save as new project?",
          confirmLabel: "Save project",
          cancelLabel: "Cancel",
        },
      ))
    )
      return;
    await call("accept", target());
    notice("Saved. Open " + draft.name + " in Projects.");
    $("Save").disabled = true;
  });
}

export function openMotion(current, onAdopt) {
  const dialog = document.createElement("dialog");
  dialog.className = "zm";
  dialog.setAttribute("aria-label", "Motion and live drafts");
  dialog.innerHTML = `
    <header><div><small>ZEN DESIGNER</small><h2>Motion &amp; live drafts</h2></div>
      <select id="zmPick" aria-label="Live draft"></select>
      <button id="zmNew">New draft</button><button id="zmClose" aria-label="Close motion studio">Close</button></header>
    <div class="zmLayout">
      <div class="zmStage">
        <div class="zmBar"><span id="zmLive">Connecting…</span>
          <span class="zmModeGroup" role="group" aria-label="Render mode">
            <button type="button" id="zmTech" aria-pressed="true">Technical</button>
            <button type="button" id="zmStudio" aria-pressed="false">Studio render</button>
          </span>
          <span class="zmCamGroup">
            <button type="button" data-cam="hero" id="zmHero" hidden>Hero</button>
            <button type="button" data-cam="iso">Iso</button>
            <button type="button" data-cam="front">Side</button>
            <button type="button" data-cam="top">Top</button>
          </span>
          <span class="zmExportGroup" id="zmExports" hidden>
            <button type="button" id="zmExportPng" title="Export 1920×1080 offline PNG still">Export PNG</button>
            <button type="button" id="zmExportWebm" title="Export folding/unfolding WebM video">Export WebM</button>
          </span>
        </div>
        <div class="zmCanvas"><canvas aria-label="Live assembly viewport" tabindex="0"></canvas>
          <div id="zmEmpty">Start with a concept or open a draft from your agent.</div></div>
        <div id="zmSlide"><button type="button" id="zmPlay">Play</button><button type="button" id="zmStart">Start</button>
          <div class="zmTrack"><input aria-label="Motion position" type="range" id="zmTime" max="1000" value="500">
          <svg id="zmMarks" viewBox="0 0 1000 5" preserveAspectRatio="none" aria-hidden="true"></svg></div>
          <button type="button" id="zmEnd">End</button>
          <select id="zmSpeed" aria-label="Playback speed"><option value="0.5">0.5×</option><option value="1" selected>1×</option><option value="2">2×</option></select>
          <output id="zmPct"></output></div>
        <div class="zmBar zmFoot"><span id="zmCounts"></span><button id="zmFollow" aria-pressed="true">Follow agent</button></div>
      </div>
      <section class="zmPanel"><nav><button data-page="edit">Design</button><button data-page="source">Intake</button><button data-page="check">Study</button><button data-page="build">Build</button></nav>
        <div id="zmNotice" role="status"></div><div id="zmPanel"></div>
      </section>
    </div>`;
  document.body.append(dialog);
  dialog.showModal();
  const $ = (id) => dialog.querySelector("#zm" + id),
    panel = $("Panel");
  let canvas = dialog.querySelector("canvas");
  let draft = null,
    preview = null,
    viewer = null,
    meshes = [],
    page = "edit",
    u = 0.5,
    renderMode = "technical",
    speed = 1,
    study = null,
    proof = null,
    playing = 0,
    recording = false;
  let follow = true,
    dirty = false,
    busy = false,
    timer = null,
    clipURL = null,
    pending = false,
    closed = false;
  let clipTime = 0,
    clipName = "";
  const FIXED_DT = 1 / 60;
  const SWEEP_SECONDS = 4.5;
  const call = (action, fields = {}) =>
    api("zen-draft", { action, ...fields }, null, { cache: false });
  const target = () => ({ name: draft.name, digest: draft.digest });
  const notice = (text, bad = false) => {
    $("Notice").textContent = text;
    $("Notice").classList.toggle("zmBad", bad);
  };
  const at = (id, fn) => {
    if ($(id)) $(id).onclick = () => task(fn);
  };
  const syncModeUi = () => {
    const isStudio = renderMode === "studio";
    $("Tech").setAttribute("aria-pressed", String(!isStudio));
    $("Studio").setAttribute("aria-pressed", String(isStudio));
    $("Hero").hidden = !isStudio;
    $("Exports").hidden = !isStudio || !preview;
    $("ExportWebm").hidden = !isStudio || !preview?.frames;
  };
  const stop = () => {
    cancelAnimationFrame(playing);
    playing = 0;
    $("Play").textContent = "Play";
  };
  function frame(progress) {
    if (!preview?.frames) return;
    u = Math.max(0, Math.min(1, progress));
    $("Time").value = Math.round(u * 1000);
    $("Pct").textContent =
      draft.kind === "folding"
        ? (90 * u).toFixed(1) + "°"
        : Math.round(u * 100) + "%";
    place(meshes, preview.frames, u, study?.intervals || []);
    viewer?.updatePose();
  }
  function play() {
    if (recording) return;
    if (playing) return stop();
    let last = performance.now();
    let acc = 0;
    const dir = u >= 0.999 ? -1 : 1;
    $("Play").textContent = "Pause";
    function step(time) {
      const dt = Math.min(0.05, Math.max(0, (time - last) / 1000));
      last = time;
      acc += dt;
      let advanced = false;
      while (acc >= FIXED_DT) {
        acc -= FIXED_DT;
        u = Math.max(0, Math.min(1, u + (dir * FIXED_DT * speed) / SWEEP_SECONDS));
        advanced = true;
      }
      if (advanced) frame(u);
      if ((dir > 0 && u >= 1) || (dir < 0 && u <= 0)) stop();
      else playing = requestAnimationFrame(step);
    }
    playing = requestAnimationFrame(step);
  }
  function draw(preservePose = false) {
    stop();
    viewer?.dispose();
    viewer = null;
    const moving = !!preview?.frames;
    $("Slide").hidden = !moving;
    $("Empty").hidden = !!preview;
    canvas.hidden = !preview;
    $("Counts").textContent = "";
    if (!preservePose) $("Marks").replaceChildren();
    syncModeUi();
    if (!preview) return;
    if (!preservePose) u = draft.position;
    canvas = swapCanvas(canvas);
    canvas.hidden = false;
    meshes = moving ? displayParts(preview.assembly.parts) : preview.meshes;
    if (moving) place(meshes, preview.frames, u, study?.intervals || []);
    const onSelect = (selection) => {
      const part = draft.assembly?.parts.find((b) => b.id === selection?.id);
      if (!part) {
        $("Counts").textContent = selection?.label || counts;
        return;
      }
      const driver = draft.assembly.joints.find((j) => j.id === part.joint);
      $("Counts").textContent =
        part.id +
        " · " +
        (driver?.type || "fixed") +
        " · " +
        part.size.map((n) => Number(n.toFixed(2))).join(" × ") +
        " mm";
    };
    const swept = moving ? computeSweptBounds(preview.assembly.parts, preview.frames, 17) : null;
    if (renderMode === "studio") {
      try {
        viewer = createStudioView(canvas, meshes, "wood", true, {
          fitMotion: moving,
          motionBounds: swept,
          defaultCamera: "hero",
          appearance: draft.spec?.appearance || null,
          onSelect,
        });
      } catch (err) {
        notice("Studio WebGL 2 unavailable; falling back to Technical view.", true);
        renderMode = "technical";
        syncModeUi();
        canvas = swapCanvas(canvas);
        canvas.hidden = false;
        viewer = view(canvas, meshes, "wood", true, { zen: true, fitMotion: moving, onSelect });
      }
    } else {
      viewer = view(canvas, meshes, "wood", true, { zen: true, fitMotion: moving, onSelect });
    }
    const counts = moving
      ? `${draft.assembly.parts.length} bodies · ${draft.assembly.joints.length} joints · ${draft.assembly.constraints?.length || 0} loop checks`
      : `${meshes.length} concept meshes`;
    $("Counts").textContent = counts;
    if (moving) {
      $("Start").textContent = draft.kind === "folding" ? "Tower" : "Start";
      $("End").textContent = draft.kind === "folding" ? "Table" : "End";
      frame(u);
    }
    syncModeUi();
  }
  async function setMode(next) {
    const mode = next === "studio" ? "studio" : "technical";
    if (mode === renderMode) return;
    renderMode = mode;
    draw(true);
  }
  async function exportPng(width = 1920, height = 1080) {
    if (!viewer?.renderStill) throw new Error("Switch to Studio render to export PNG.");
    const res = await viewer.renderStill({ width, height, mime: "image/png" });
    download(`${draft?.name || "motion"}-studio-${height}p.png`, res.blob);
    notice(`Exported ${res.width}×${res.height} PNG (${Math.round(res.renderMs)} ms).`);
    return res;
  }
  async function exportWebm({ frames = 48, fps = 24, width = 1280, height = 720, pingPong = true } = {}) {
    if (!viewer?.recordMotionWebm) throw new Error("Switch to Studio render to export WebM.");
    if (!preview?.frames) throw new Error("Open a motion draft to export video.");
    stop();
    const prevU = u;
    recording = true;
    $("Play").disabled = true;
    $("ExportPng").disabled = true;
    $("ExportWebm").disabled = true;
    $("Time").disabled = true;
    try {
      const res = await viewer.recordMotionWebm({
        applyPose: (p) => frame(p),
        frames,
        fps,
        width,
        height,
        pingPong,
        onProgress: (cur, tot) => notice(`Recording WebM frame ${cur} / ${tot}…`),
      });
      download(`${draft?.name || "motion"}-folding.webm`, res.blob);
      notice(`Exported ${res.width}×${res.height} WebM (${res.frames} frames, ${(res.elapsedMs / 1000).toFixed(1)} s).`);
      return res;
    } finally {
      recording = false;
      $("Play").disabled = false;
      $("ExportPng").disabled = false;
      $("ExportWebm").disabled = false;
      $("Time").disabled = false;
      frame(prevU);
    }
  }
  function resetMedia() {
    if (clipURL) {
      URL.revokeObjectURL(clipURL);
      clipURL = null;
    }
    clipTime = 0;
    clipName = "";
  }
  async function load(name) {
    const next = await call("status", { name });
    const scene = await call("preview", { name, digest: next.digest });
    if (closed) return;
    if (clipName !== next.name) resetMedia();
    draft = next;
    preview = scene;
    study = null;
    proof = null;
    dirty = false;
    $("Pick").value = name;
    $("Live").textContent = "Live · " + name + " / " + next.digest.slice(0, 8);
    draw();
    render();
  }
  async function runRefresh(force = false) {
    const { drafts } = await call("list");
    if (closed) return;
    const name = draft?.name;
    $("Pick").innerHTML =
      option("", "Choose draft") +
      drafts.map((d) => option(d.name, d.name)).join("");
    $("Pick").value = name || "";
    const next = drafts.find((d) => d.name === name) || (!draft && drafts[0]);
    if (!next) {
      if (!draft && !dirty) {
        $("Live").textContent = "Ready";
        render();
      }
      return;
    }
    if (
      force ||
      next.digest !== draft?.digest ||
      next.prepared !== draft?.prepared
    ) {
      if ((dirty || !follow) && !force) {
        notice(
          "New revision available. Reload to review it. Your fields are unchanged.",
        );
        return;
      }
      await load(next.name);
    } else if (follow && next.position !== draft.position) {
      draft.position = next.position;
      stop();
      frame(next.position);
    }
  }
  function signal() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (busy) pending = true;
      else task(() => runRefresh());
    }, 130);
  }
  async function task(fn) {
    if (busy || closed) return;
    busy = true;
    notice("");
    $("Pick").disabled = true;
    panel.inert = true;
    dialog.setAttribute("aria-busy", "true");
    try {
      await fn();
    } catch (err) {
      notice(err.message || "Check the draft and try again.", true);
      if (follow && /Stale draft|Draft busy/.test(err.message)) signal();
    } finally {
      busy = false;
      $("Pick").disabled = false;
      panel.inert = false;
      dialog.removeAttribute("aria-busy");
      if (pending) {
        pending = false;
        signal();
      }
    }
  }
  async function change(action, fields = {}) {
    const captionText = $("Transcript")?.value,
      sourceURL = $("URL")?.value;
    const data = await call(action, { ...target(), ...fields });
    await load(data.name);
    if (action !== "video" && $("Transcript") && captionText) {
      $("Transcript").value = captionText;
      $("URL").value = sourceURL;
      dirty = true;
    }
    return data;
  }
  function newForm() {
    panel.innerHTML = `<h3>Start a live draft</h3><p>Share an editable concept with a local Designer MCP session. Existing projects stay separate.</p>
      <label>Draft name<input id="zmName" placeholder="my-station" maxlength="63"></label>
      <label>Starting point<select id="zmKind">
      ${current ? option("current", "Current Zen concept") : ""}
      ${option("folding", "Folding planer table")}${option("assembly", "Linked slide and hinge")}
      ${["wood", "part", "custom", "profile", "plan"].map((v) => option(v, v)).join("")}</select></label>
      <button class="zmPrimary" id="zmCreate">Create draft</button>`;
    $("Kind").value = current ? "current" : "folding";
    at("Create", async () => {
      const draftName = $("Name").value.trim();
      if (!draftName) {
        notice("Enter a draft name.", true);
        $("Name").focus();
        return;
      }
      const kind = $("Kind").value;
      const fields =
        kind === "current"
          ? { kind: current.domain || current.kind || "wood", spec: current }
          : { kind };
      const res = await call("create", {
        name: draftName,
        ...fields,
      });
      page = "edit";
      await load(res.name);
      await runRefresh();
    });
  }
  function render() {
    dialog.onpaste = null;
    if (page === "source" && clipURL && $("Video")?.readyState)
      clipTime = $("Video").currentTime;
    if (page !== "source" || !draft) resetMedia();
    panel.scrollTop = 0;
    for (const b of dialog.querySelectorAll("[data-page]"))
      b.setAttribute("aria-pressed", b.dataset.page === page);
    if (!draft) return newForm();
    const ctx = {
      $,
      panel,
      dialog,
      draft,
      preview,
      call,
      target,
      at,
      change,
      task,
      notice,
      stop,
      frame,
      resetMedia,
      onAdopt,
      getU: () => u,
      getPage: () => page,
      isBusy: () => busy,
      getStudy: () => study,
      setStudy: (val) => {
        study = val;
      },
      getProof: () => proof,
      setProof: (val) => {
        proof = val;
      },
      getMediaState: () => ({ clipURL, clipTime, clipName }),
      setMediaState: (patch) => {
        if ("clipURL" in patch) clipURL = patch.clipURL;
        if ("clipTime" in patch) clipTime = patch.clipTime;
        if ("clipName" in patch) clipName = patch.clipName;
      },
    };
    ({
      edit: renderMotionEditor,
      source: renderMotionSource,
      check: renderMotionChecks,
      build: renderMotionBuilds,
    })[page](ctx);
  }
  async function discard() {
    if (!dirty) return true;
    const ok = await confirmAction("Discard pending form edits?", {
      title: "Discard edits?",
      confirmLabel: "Discard",
      cancelLabel: "Keep editing",
      tone: "danger",
    });
    if (closed || !ok) return false;
    dirty = false;
    return true;
  }
  for (const b of dialog.querySelectorAll("[data-page]"))
    b.onclick = async () => {
      if (!busy && (await discard()) && !busy && !closed) {
        page = b.dataset.page;
        notice("");
        render();
      }
    };
  for (const b of dialog.querySelectorAll("[data-cam]"))
    b.onclick = () => viewer?.act(b.dataset.cam);
  $("Tech").onclick = () => setMode("technical");
  $("Studio").onclick = () => setMode("studio");
  $("Speed").onchange = () => {
    speed = Math.max(0.25, Math.min(4, Number($("Speed").value) || 1));
  };
  $("ExportPng").onclick = () => task(() => exportPng(1920, 1080));
  $("ExportWebm").onclick = () => task(() => exportWebm({ frames: 48, fps: 24, width: 1280, height: 720, pingPong: true }));
  panel.oninput = (e) => {
    if (
      page === "edit" ||
      e.target === $("Transcript") ||
      e.target === $("URL")
    )
      dirty = true;
  };
  $("Time").oninput = () => {
    stop();
    frame(Number($("Time").value) / 1000);
  };
  $("Play").onclick = play;
  $("Start").onclick = () => {
    stop();
    frame(0);
  };
  $("End").onclick = () => {
    stop();
    frame(1);
  };
  $("Follow").onclick = () =>
    task(async () => {
      if (!follow && !(await discard())) return;
      follow = !follow;
      $("Follow").setAttribute("aria-pressed", follow);
      $("Follow").textContent = follow ? "Follow agent" : "Resume live";
      if (follow) await runRefresh(true);
    });
  $("Pick").onchange = () =>
    task(async () => {
      if (!$("Pick").value || !(await discard())) {
        $("Pick").value = draft?.name || "";
        return;
      }
      page = "edit";
      await load($("Pick").value);
    });
  $("New").onclick = async () => {
    if (!busy && (await discard()) && !busy && !closed) {
      draft = null;
      preview = null;
      study = null;
      proof = null;
      page = "edit";
      $("Pick").value = "";
      $("Live").textContent = "New draft";
      notice("");
      draw();
      render();
      $("Name").focus();
    }
  };
  $("Close").onclick = async () => {
    if (await discard()) dialog.close();
  };
  dialog.oncancel = (e) => {
    if (dirty) {
      e.preventDefault();
      discard().then((ok) => {
        if (ok && dialog.open) dialog.close();
      });
    }
  };
  dialog.onkeydown = (e) => {
    e.stopPropagation();
  };
  const prevCapture = window.__cadStudioCapture || null;
  window.__cadStudioCapture = {
    scope: "motion",
    getState: () => ({
      mode: renderMode,
      u,
      speed,
      draft: draft ? { name: draft.name, kind: draft.kind, digest: draft.digest } : null,
      studyPassed: study ? Boolean(study.passed) : null,
      conflictCount: study ? study.interval_count : null,
      viewer: viewer?.getState?.() || null,
    }),
    setMode: async (next) => {
      await setMode(next);
      return viewer?.getState?.() || null;
    },
    setCamera: (preset) => {
      viewer?.act?.(preset);
      return viewer?.getState?.() || null;
    },
    setPose: (pos) => {
      stop();
      frame(Number(pos));
      return { u, viewer: viewer?.getState?.() || null };
    },
    runStudy: async (samples = 901) => {
      if (!draft?.assembly) throw new Error("No assembly draft open.");
      const result = await call("study", { ...target(), samples: Number(samples) || 901 });
      study = result.study;
      $("Marks").innerHTML = study.intervals
        .map(
          (e) =>
            `<rect x="${e.start * 1000}" y="0" width="${Math.max(3, (e.end - e.start) * 1000)}" height="5" rx="2" fill="#c74428"/>`,
        )
        .join("");
      stop();
      frame(u);
      if (page === "check") render();
      return study;
    },
    renderStill: async ({ width = 1920, height = 1080, mime = "image/png", cameraPreset = null } = {}) => {
      if (viewer?.renderStill) {
        const res = await viewer.renderStill({ width, height, mime, cameraPreset });
        return { dataUrl: res.dataUrl, width: res.width, height: res.height, renderMs: res.renderMs, mode: renderMode };
      }
      const dataUrl = viewer?.snapshot?.(mime) || "";
      return { dataUrl, width: canvas.width, height: canvas.height, renderMs: 0, mode: renderMode };
    },
    recordWebm: async (opts = {}) => {
      if (!viewer?.recordMotionWebm) throw new Error("Switch to Studio render to record WebM.");
      stop();
      const prevU = u;
      try {
        const res = await viewer.recordMotionWebm({
          applyPose: (pos) => frame(pos),
          frames: opts.frames ?? 48,
          fps: opts.fps ?? 24,
          width: opts.width ?? 1280,
          height: opts.height ?? 720,
          pingPong: opts.pingPong ?? true,
        });
        const buf = new Uint8Array(await res.blob.arrayBuffer());
        let bin = "";
        for (let i = 0; i < buf.length; i += 0x8000) {
          bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
        }
        return {
          base64: btoa(bin),
          mimeType: res.mimeType,
          bytes: buf.length,
          frames: res.frames,
          fps: res.fps,
          width: res.width,
          height: res.height,
          elapsedMs: res.elapsedMs,
        };
      } finally {
        frame(prevU);
      }
    },
  };
  dialog.onclose = () => {
    closed = true;
    clearTimeout(timer);
    stop();
    resetMedia();
    viewer?.dispose();
    if (window.__cadStudioCapture?.scope === "motion") {
      window.__cadStudioCapture = prevCapture;
    }
    window.removeEventListener("zen-draft-change", signal);
    dialog.remove();
  };
  window.addEventListener("zen-draft-change", signal);
  draw();
  task(() => runRefresh());
}
