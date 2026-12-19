// Also embedded in standalone wood views. Only mesh data comes from the project.
import { cartCollisions } from "./cart-collisions.js";

export function cartScene(source) {
  const labels = source?.[0]?.cartLayouts;
  if (!labels) return null;

  // The Studio mesh cache and the other project views must stay in the rest pose.
  const bodies = source.map((m) => ({
    ...m,
    points: m.swing ? m.points.map((p) => [...p]) : m.points,
  }));
  const check = cartCollisions(source);
  function place(angle, detached, frameOnly, first = null) {
    const pose = check.pose(angle, first);
    const low = [Infinity, Infinity], high = [-Infinity, -Infinity];
    for (const [i, m] of bodies.entries()) {
      const base = source[i];
      m.cartHidden = Boolean(frameOnly && base.cartPanel);
      if (m.swing) {
        const { pivot: [cx, cy], detached: [dx, dy] } = m.swing;
        const { c, s } = pose.get(m.swing.group ?? m.swing);
        for (let j = 0; j < m.points.length; j++) {
          const [x, y] = base.points[j];
          m.points[j][0] = detached ? x + dx : cx + (x - cx) * c - (y - cy) * s;
          m.points[j][1] = detached ? y + dy : cy + (x - cx) * s + (y - cy) * c;
        }
        if (base.offset) {
          const [x, y, z] = base.offset;
          m.offset = detached ? base.offset : [x*c - y*s, x*s + y*c, z];
        }
      }
      if (["hardware", "prop", "keepout"].includes(m.role)) continue;
      for (const point of m.points) {
        for (let axis = 0; axis < 2; axis++) {
          low[axis] = Math.min(low[axis], point[axis]);
          high[axis] = Math.max(high[axis], point[axis]);
        }
      }
    }
    return high.map((n, i) => n - low[i]);
  }
  function previewFinish(hex) {
    const color = /^#[\da-f]{6}$/i.test(hex)
      ? hex.slice(1).match(/../g).map((s) => parseInt(s, 16) / 255)
      : null;
    for (const [i, m] of bodies.entries()) {
      if (!["hardware", "prop", "keepout"].includes(m.role)) m.color = color || source[i].color;
    }
  }
  return { labels, bodies, place, previewFinish, check, comparison: source[0].cartComparison };
}

// Replay native observations against the current detector. Never present a nearby
// sample as a native solve at an arbitrary playback angle.
export function compareCartScan(check, evidence, first, radius) {
  if (evidence && check.missing.length) return { ...check.scan(first), unavailable: "invalid" };
  const run = evidence?.runs?.find((r) => r.first === first && r.radius === radius);
  if (!run) return { ...check.scan(first), unavailable: evidence?.invalid ? "invalid" : "missing" };
  const rows = run.rows;
  let index = 0, aligned = true, differences = 0, mismatch = null;
  const scan = check.scan(first, (angle, hits) => {
    const row = rows[index++];
    if (!row || row[0] !== angle) { aligned = false; return; }
    const keys = hits.map((h) => [h.left.id, h.right.id].sort().join("|")).sort();
    const native = row[2].slice().sort();
    if (keys.length !== native.length || keys.some((key, i) => key !== native[i])) {
      differences++;
      mismatch ??= angle;
    }
  });
  if (!aligned || index !== rows.length) return { ...scan, unavailable: "grid" };
  return { ...scan, rows, differences, mismatch };
}

// The sample grid gets denser near an obstruction. From a pose between two
// samples the arrows must reach those two neighbors, even near an endpoint.
export function cartSampleIndices(rows, angle) {
  let lo = 0, hi = rows.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (rows[mid][0] < angle) lo = mid + 1;
    else hi = mid;
  }
  const previous = lo - 1;
  const nearest = lo && angle - rows[previous][0] < rows[lo][0] - angle ? previous : lo;
  const next = rows[lo][0] === angle ? lo + 1 : lo;
  return { previous, nearest, next };
}

// The two colliding primitives may be very different in size, such as a long
// rail and a small pin. Keep a local plan view centred on the smaller fitting.
function planDetail(viewport) {
  const card = document.createElement("div");
  card.className = "cartDetail";
  card.hidden = true;
  card.innerHTML = '<strong>Plan detail</strong><svg viewBox="-90 -60 180 120" aria-hidden="true"></svg><span></span>';
  viewport.append(card);
  const svg = card.querySelector("svg"), label = card.querySelector("span");
  function add(tag, attrs) {
    const shape = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) shape.setAttribute(k, v);
    svg.append(shape);
  }
  function draw(pair, hit, gap) {
    card.hidden = !pair;
    if (!pair) return;
    svg.replaceChildren();
    const [a, b] = pair;
    const extent = (m) => m.p.swivel || Math.max(m.p.u, m.p.v);
    const small = extent(a) < extent(b) ? a : b;
    const similar = Math.max(extent(a), extent(b)) < 3 * extent(small);
    const cx = similar ? (a.x + b.x) / 2 : small.x;
    const cy = similar ? (a.y + b.y) / 2 : small.y;
    const scale = 52 / Math.max(1, similar
      ? Math.hypot(a.x-b.x, a.y-b.y)/2 + Math.max(extent(a), extent(b))
      : extent(small) * 1.8);
    for (const m of pair) {
      const { p } = m;
      const x = (m.x-cx)*scale, y = (cy-m.y)*scale;
      const color = m === b ? "#246aa1" : !hit ? "#54756c" : hit.risk ? "#bf6800" : "#c72a20";
      const ink = {stroke:color, fill:color, "fill-opacity":.26, "stroke-width":1.5};
      if (p.pin) add("circle", {cx:x, cy:y, r:p.pin*scale, ...ink});
      else add("rect", {
        x:x-p.u*scale, y:y-p.v*scale, width:2*p.u*scale, height:2*p.v*scale,
        transform:"rotate(" + (-Math.atan2(m.s,m.c)*180/Math.PI) + " " + x + " " + y + ")", ...ink,
      });
      if (p.swivel) add("circle", {cx:x, cy:y, r:p.swivel*scale,
        stroke:color, fill:"none", "stroke-dasharray":"4 2", "stroke-width":1.5});
    }
    label.textContent = hit ? (hit.risk ? "Swivel risk" : "Overlap") + " · " + hit.depth.toFixed(2) + " mm"
      : gap <= 1e-5 ? "Touching · 0 mm" : "Plan gap · " + gap.toFixed(2) + " mm";
  }
  return { draw, dispose: () => card.remove() };
}

export function mountCartMotion(host, scene, update, formatSpan, viewport) {
  const detail = planDetail(viewport);
  const strip = document.createElement("div");
  strip.className = "cartMotion";
  strip.setAttribute("role", "group");
  strip.setAttribute("aria-label", "Workbench motion");
  strip.innerHTML = `
    <div class="cartModes">
      <div class="cartPresets" role="group" aria-label="Cart layout">
        <button type="button" data-angle="0"></button>
        <button type="button" data-angle="90"></button>
        <button type="button" data-angle="180"></button>
        <button type="button" data-angle="-1">Detached</button>
      </div>
      <button type="button" data-frame aria-pressed="false">Frame only</button>
      <span class="cartSpan" title="Wood footprint in this pose, excluding hardware and explode spread"></span>
    </div>
    <div class="cartPlayback">
      <select data-route aria-label="Swing order" hidden><option value="">Together</option></select>
      <button type="button" data-play>Play</button>
      <input type="range" min="0" max="180" step="any" value="0" aria-label="Wing angle">
      <span class="cartAngle"></span>
    </div>
    <div class="cartChecks">
      <button class="cartSummary" type="button" aria-expanded="false">
        <strong>Collisions</strong><span data-status></span><span data-expand>Inspect swing ▾</span>
      </button>
      <div class="cartStudy" hidden>
        <div class="cartAssumptions" hidden>
          <label>Swivel radius (mm) <input type="number" step="any" data-radius></label>
          <button type="button" data-apply>Test radius</button>
          <button type="button" data-restore></button>
          <span data-trial></span>
        </div>
        <div class="cartMissing" role="status" hidden></div>
        <div class="cartComparison" hidden>
          <div><strong data-agreement></strong><span data-native></span></div>
          <div class="cartSamples">
            <button type="button" data-prev aria-label="Previous checked sample">‹</button>
            <button type="button" data-snap>Snap to sample</button>
            <button type="button" data-next aria-label="Next checked sample">›</button>
            <button type="button" data-mismatch hidden>First difference</button>
          </div>
        </div>
        <div class="cartStudyHead">
          <strong data-total></strong>
          <button type="button" data-clear hidden>Show all parts</button>
        </div>
        <div class="cartFindings"></div>
        <div class="cartNote">Select a pair to inspect its peak overlap or smallest sampled gap.
          Dashed circles show swivel reach. Include offset and brakes when testing a radius.
          Checks include hidden stock, fittings across carts and swivels on the same cart. Flush contact is allowed.
          Samples at 0.25° or finer can miss brief interference.</div>
      </div>
    </div>`;
  host.append(strip);
  const buttons = [...strip.querySelectorAll("[data-angle]")];
  const slider = strip.querySelector('input[type="range"]');
  const route = strip.querySelector("[data-route]");
  const radius = strip.querySelector("[data-radius]");
  const restore = strip.querySelector("[data-restore]");
  const trial = strip.querySelector("[data-trial]");
  const missing = strip.querySelector(".cartMissing");
  const play = strip.querySelector("[data-play]");
  const frame = strip.querySelector("[data-frame]");
  const angleText = strip.querySelector(".cartAngle");
  const span = strip.querySelector(".cartSpan");
  const summary = strip.querySelector(".cartSummary");
  const status = strip.querySelector("[data-status]");
  const study = strip.querySelector(".cartStudy");
  const rows = strip.querySelector(".cartFindings");
  const clear = strip.querySelector("[data-clear]");
  const total = strip.querySelector("[data-total]");
  const check = scene.check;
  const compare = strip.querySelector(".cartComparison");
  const agreement = compare.querySelector("[data-agreement]");
  const readout = compare.querySelector("[data-native]");
  const sampleControls = compare.querySelector(".cartSamples");
  const mismatch = compare.querySelector("[data-mismatch]");
  let previousSample, nearestSample, nextSample;
  let focus = null, results = null, items = [], first = null, testRadius = null;
  const degrees = (n) => +n.toFixed(3) + "°";
  const mm = (n) => (n > 1e-5 && n < .005 ? "<0.01" : n.toFixed(2)) + " mm";
  let angle = 0, detached = false, bare = false, animation = null, size;
  let playTo = 180;
  const refreshUnits = () => { span.textContent = "Footprint  " + formatSpan(size); };
  const end = () => first ? 360 : 180;

  for (const id of check.groups) route.add(new Option(id + " first", id));
  route.hidden = !check.groups.length;
  radius.closest(".cartAssumptions").hidden = !check.nominal;
  radius.min = String(check.nominal);
  radius.placeholder = String(Math.ceil(check.saved * 100) / 100);
  restore.textContent = "Model · " + mm(check.saved);
  missing.hidden = !check.missing.length;
  missing.textContent = "No geometry for " + check.missing.join(", ");

  function showRanges() {
    results ??= compareCartScan(check, scene.comparison, first, testRadius ?? check.saved);
    compare.hidden = !scene.comparison;
    sampleControls.hidden = !results.rows;
    agreement.hidden = false;
    mismatch.hidden = !results.differences;
    compare.dataset.kind = results.differences || results.unavailable ? "warning" : "verified";
    const unavailable = {
      missing: "No native run for this radius or swing order",
      invalid: "Saved run is stale or incomplete",
      grid: "Sample angles differ",
    };
    const version = scene.comparison?.engineVersion;
    agreement.textContent = (version ? "SolidCraft " + version : "SolidCraft") + " · " + (unavailable[results.unavailable] ||
      (results.differences ? results.differences + " differing samples" :
        "All " + results.samples.toLocaleString() + " samples match"));
    readout.textContent = "";
    const { ranges, gaps, samples } = results;
    const issues = ranges.length;
    total.textContent = (issues ? issues + " conflict interval" + (issues === 1 ? "" : "s")
      : "No overlap found") + " · " + samples.toLocaleString() + " sampled positions";
    const assumption = testRadius !== null ? "Trial only · " + mm(testRadius)
      : check.saved === check.nominal ? "Tread envelope" : "Assumed radius";
    trial.textContent = assumption + (check.offsetCount ? " · Offset mounts " + check.offsetCount : "");
    restore.disabled = testRadius === null;
    rows.replaceChildren();
    items = [...ranges, ...gaps];
    for (const item of items) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "cartFinding";
      const near = item.gap !== undefined;
      row.dataset.kind = near ? "gap" : item.risk ? "risk" : "overlap";
      const range = near || item.start === item.end ? degrees(item.peak)
        : +item.start.toFixed(3) + "–" + degrees(item.end);
      const distance = near ? item.gap <= 1e-5 ? "Touch" : mm(item.gap) + " gap"
        : mm(item.depth) + (item.risk ? " risk" : " overlap");
      for (const value of [item.type, item.left.id + " ↔ " + item.right.id, range, distance]) {
        const cell = document.createElement("span");
        cell.textContent = value;
        row.append(cell);
      }
      row.title = "Isolate at " + degrees(item.peak) + (first ? " total travel" : "")
        + (near ? " · nearest plan gap" : " · peak envelope overlap");
      row.onclick = () => {
        stop();
        focus = item;
        detached = false;
        angle = item.peak;
        playTo = end();
        render();
      };
      rows.append(row);
    }
  }

  function showSample() {
    if (!results?.rows) return;
    sampleControls.hidden = detached;
    agreement.hidden = detached;
    if (detached) {
      readout.textContent = "No native sample for detached carts";
      return;
    }
    const samples = results.rows;
    const { previous, nearest, next } = cartSampleIndices(samples, angle);
    previousSample = samples[previous];
    nearestSample = samples[nearest];
    nextSample = samples[next];
    const [travel, gap, pairs] = nearestSample;
    const exact = travel === angle;
    const label = (exact ? "Sample " : "Nearest sample ") + (nearest + 1) + " at " + degrees(travel);
    readout.textContent = label + " · " + (gap < 0 ? "Max swivel risk " : "Min swivel gap ") + mm(Math.abs(gap))
      + (pairs.length ? " · " + pairs.map((p) => p.replace("|", " ↔ ")).join(", ") : " · No overlaps");
    compare.querySelector("[data-snap]").disabled = exact;
    compare.querySelector("[data-prev]").disabled = !previousSample;
    compare.querySelector("[data-next]").disabled = !nextSample;
  }
  function jump(travel) {
    stop();
    angle = travel;
    playTo = end();
    render();
  }
  compare.querySelector("[data-prev]").onclick = () => jump(previousSample[0]);
  compare.querySelector("[data-snap]").onclick = () => jump(nearestSample[0]);
  compare.querySelector("[data-next]").onclick = () => jump(nextSample[0]);
  mismatch.onclick = () => {
    if (!results?.differences) return;
    focus = null;
    jump(results.mismatch);
  };
  function checkPose() {
    const hits = check.at(angle, detached, first);
    const risks = hits.filter((h) => h.risk).length;
    const overlaps = hits.length - risks;
    const counts = new Map();
    for (const h of hits) counts.set(h.type, (counts.get(h.type) || 0) + 1);
    const pose = hits.length
      ? [...counts].map(([type, n]) => (type === "Swivel" ? "Swivel risk" : type) + " " + n).join("  ·  ")
      : "No overlap at this pose";
    status.textContent = [pose, testRadius !== null && "Trial " + mm(testRadius),
      check.missing.length > 0 && check.missing.length + " unmodeled",
      !hits.length && results?.ranges.length && !detached && "Conflict elsewhere in swing",
    ].filter(Boolean).join("  ·  ");
    summary.dataset.kind = overlaps ? "overlap"
      : risks || check.missing.length || (!detached && results?.ranges.length) ? "risk" : "clear";
    clear.hidden = !focus;
    const selected = focus && hits.find((hit) => hit.key === focus.key);
    const pair = focus && check.detail(selected || focus, angle, first);
    detail.draw(pair, selected, pair && check.planGap(...pair));
    for (const [i, m] of scene.bodies.entries()) {
      m.cartFocus = Boolean(focus && (focus.left.meshes.includes(i) || focus.right.meshes.includes(i)));
      m.cartExcluded = Boolean(focus && !m.cartFocus);
      m.cartTint = null;
    }
    if (study.hidden) return;
    showSample();
    for (const h of hits) {
      if (focus && h.key !== focus.key) continue;
      for (const i of [...h.left.meshes, ...h.right.meshes]) {
        const m = scene.bodies[i];
        if (!m.cartTint || !h.risk) m.cartTint = h.risk ? [1, .58, .025] : [.98, .12, .09];
      }
    }
    if (focus) {
      for (const i of focus.right.meshes) scene.bodies[i].cartTint = [.19, .47, .68];
    }
    for (const [i, row] of [...rows.children].entries()) {
      const range = items[i];
      row.setAttribute("aria-pressed", String(focus === range));
      row.classList.toggle("isCurrent", !detached && hits.some((h) =>
        h.key === range.key && h.risk === range.risk &&
        angle > range.start - .25 && angle < range.end + .25));
    }
  }

  function rescan() {
    stop();
    results = focus = null;
    if (!study.hidden) showRanges();
    render();
  }
  function applyRadius(value) {
    radius.setCustomValidity("");
    if (value !== null && (!Number.isFinite(value) || value < check.nominal || value > 1000)) {
      radius.setCustomValidity("Use a radius from " + Math.ceil(check.nominal*100)/100 + " to 1000 mm.");
      radius.reportValidity();
      return;
    }
    check.setRadius(value);
    testRadius = value;
    radius.value = value ?? "";
    rescan();
  }
  radius.oninput = () => radius.setCustomValidity("");
  radius.onkeydown = (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      applyRadius(radius.valueAsNumber);
    }
  };
  strip.querySelector("[data-apply]").onclick = () => applyRadius(radius.valueAsNumber);
  restore.onclick = () => applyRadius(null);
  route.onchange = () => {
    first = route.value || null;
    angle = 0;
    playTo = end();
    detached = false;
    rescan();
  };
  summary.onclick = () => {
    study.hidden = !study.hidden;
    summary.setAttribute("aria-expanded", String(!study.hidden));
    strip.querySelector("[data-expand]").textContent = study.hidden ? "Inspect swing ▾" : "Close ▴";
    focus = null;
    if (!study.hidden) showRanges();
    render();
  };
  clear.onclick = () => { focus = null; render(); };

  function render() {
    size = scene.place(angle, detached, bare, first);
    checkPose();
    update();
    refreshUnits();
    for (const b of buttons) {
      const preset = +b.dataset.angle;
      b.setAttribute("aria-pressed", String(detached ? preset === -1
        : preset === 0 ? !angle : preset === 180 ? angle === end() : !first && angle === preset));
    }
    slider.max = String(end());
    slider.value = String(angle);
    slider.disabled = play.disabled = detached;
    const angles = first ? [...check.pose(angle, first)].map(([id, r]) => id + " " + degrees(r.angle)) : [];
    slider.setAttribute("aria-valuetext", angles.join(", ") || degrees(angle));
    angleText.textContent = detached ? "Off" : first ? degrees(angle) + " total" : degrees(angle);
    angleText.title = angles.join(" · ");
    frame.setAttribute("aria-pressed", String(bare));
  }
  function stop() {
    if (animation !== null) cancelAnimationFrame(animation);
    animation = null;
    play.textContent = "Play";
  }
  function run(target, speed) {
    stop();
    playTo = target < angle ? 0 : end();
    const from = angle, duration = Math.abs(target - from) * speed;
    if (!duration) return;
    const start = performance.now();
    play.textContent = "Pause";
    function step(now) {
      if (!strip.isConnected) return stop();
      const t = Math.max(0, Math.min(1, (now - start) / duration));
      angle = t === 1 ? target : from + (target - from) * t;
      render();
      if (t < 1) animation = requestAnimationFrame(step);
      else stop();
    }
    animation = requestAnimationFrame(step);
  }
  buttons.forEach((button, i) => {
    if (i < 3) button.textContent = scene.labels[i];
    button.onclick = () => {
      stop();
      focus = null;
      // The halfway layout has both arms at 90°, off either sequential path.
      const switchRoute = first && i === 1;
      if (switchRoute) {
        first = null;
        route.value = "";
        results = null;
        if (!study.hidden) showRanges();
      }
      const target = i === 2 ? end() : +button.dataset.angle;
      const snap = detached || switchRoute || target < 0 || matchMedia("(prefers-reduced-motion: reduce)").matches;
      detached = target < 0;
      if (!snap && target !== angle) return run(target, 9);
      angle = Math.max(0, target);
      render();
    };
  });
  play.onclick = () => {
    if (animation !== null) stop();
    else run(angle === end() ? 0 : angle === 0 ? end() : playTo, 25);
  };
  // Keep the exact pose on the thumb, even at refined angles below 0.25°.
  // Preserve quarter-degree keyboard control away from a recorded scan.
  slider.oninput = () => jump(+slider.value);
  slider.onkeydown = (event) => {
    const direction = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 }[event.key];
    if (!direction || detached) return;
    event.preventDefault();
    if (!study.hidden && results?.rows) {
      const row = direction === 1 ? nextSample : previousSample;
      if (row) jump(row[0]);
    } else {
      jump(Math.min(end(), Math.max(0, angle + direction * .25)));
    }
  };
  frame.onclick = () => { focus = null; bare = !bare; render(); };
  render();
  return {
    refreshUnits,
    reset() {
      angle = 0;
      route.value = "";
      first = null;
      playTo = 180;
      bare = detached = false;
      applyRadius(null);
    },
    dispose() { stop(); detail.dispose(); strip.remove(); },
  };
}
