// Keep pose changes out of the shared mesh cache and the CAD master.
import { esc, fmtLen, label } from "./ui.js";

function bounds(bodies) {
  const low = [Infinity, Infinity, Infinity],
    high = [-Infinity, -Infinity, -Infinity];
  for (const body of bodies)
    for (const p of body.points || []) {
      for (let j = 0; j < 3; j++) {
        low[j] = Math.min(low[j], p[j]);
        high[j] = Math.max(high[j], p[j]);
      }
    }
  return { low, span: high.map((v, i) => v - low[i]) };
}

export function transformPoint(p, scenario, amount) {
  if (scenario.offset) return p.map((v, i) => v + amount * scenario.offset[i]);
  const { pivot, axis, degrees } = scenario;
  const angle = (degrees * amount * Math.PI) / 180,
    c = Math.cos(angle),
    s = Math.sin(angle);
  const v = p.map((x, i) => x - pivot[i]);
  const dot = v.reduce((a, x, i) => a + axis[i] * x, 0);
  return v.map((x, i) => {
    const j = (i + 1) % 3,
      k = (i + 2) % 3;
    return pivot[i] + x * c + (axis[j] * v[k] - axis[k] * v[j]) * s + axis[i] * dot * (1 - c);
  });
}

export function mountTry(host, bodies, scenarios, viewer, units, onPose = () => {}) {
  const $ = (sel) => host.querySelector(sel);
  const base = bodies.map((b) => b.points);
  const actual = bodies.filter((b) => !["keepout", "prop"].includes(b.role));
  const includesHardware = actual.some(b => b.role === "hardware");
  const rows = scenarios.map((s) => ({ ...s, ids: new Set(s.members), value: 0 }));
  let frame = 0;
  const lengths = (v) => v.map((x) => fmtLen(x, units())).join(" × ");
  host.innerHTML = `<details class="tryScene" ${rows.length ? "open" : ""}><summary>Try it · ${rows.length ? "Explore motion" : "Check space"}</summary>
  <div class="tryGrid">${rows
    .map(
      (s, i) => `<div class="tryRow">
    <button type="button" data-motion="${i}">${esc(s.label)}</button>
    <input type="range" aria-label="${esc(s.label)}" data-travel="${i}" min="${s.stops ? -1 : 0}" max="${s.stops ? 1 : 100}" step="1" value="0">
    <output></output></div>`,
    )
    .join("")}</div>
  <div class="tryInfo"><output data-span></output>
  <label>Available <select aria-label="Space axis" data-axis><option value="0">width</option><option value="1">depth</option><option value="2">height</option></select>
  <input type="number" min="0" step="any" aria-label="Available space" placeholder="Space" data-space> <span data-unit></span></label>
  <output data-margin></output><button type="button" data-restart>Restart</button></div>
  <small>XYZ bounds exclude props, keep-outs and exploded offsets. ${rows.length ? "Illustrative motion only. " : ""}Check physical clearances and hardware.${rows.some((s) => s.kind === "door") ? " Hinge-side pivot assumed. Verify the hinge linkage." : ""}${rows.some((s) => s.kind === "shelf") ? " Shelf positions use the low, middle and high pin holes." : ""}${rows.some((s) => s.kind === "drawer") ? " Drawer range uses box depth. Slide bodies stay fixed." : ""}${rows.some((s) => s.kind === "wing") ? " Wing brackets stay fixed." : ""}</small></details>`;
  let space = null;
  const factor = () => (units() === "in" ? 25.4 : 1);
  const update = () => {
    const span = bounds(actual).span;
    $("[data-span]").textContent =
      (includesHardware ? "With illustrated hardware · " : "Overall · ") + lengths(span);
    $("[data-unit]").textContent = units();
    const delta = space - span[+$("[data-axis]").value];
    $("[data-margin]").textContent =
      space === null ? "" : fmtLen(Math.abs(delta), units()) + (delta < 0 ? " over" : " remaining");
    rows.forEach((s, i) => {
      const r = $('[data-travel="' + i + '"]');
      const reverse = { door: "Close", drawer: "Close", wing: "Unfold", flip: "Return" };
      r.previousElementSibling.textContent =
        s.value >= 0.99 && reverse[s.kind] ? s.label.replace(/^[^·]+/, reverse[s.kind] + " ") : s.label;
      const locked = s.after?.some((id) => !rows.some((d) => d.ids.has(id) && d.value >= 0.999));
      r.disabled = r.previousElementSibling.disabled = !!locked;
      r.value = s.value * (s.stops ? 1 : 100);
      r.nextElementSibling.textContent = locked
        ? "Open doors first"
        : s.offset
          ? fmtLen(s.value * Math.hypot(...s.offset), units())
          : Math.abs(Math.round(s.degrees * s.value)) + "°";
      r.previousElementSibling.setAttribute("aria-pressed", String(!!s.value));
    });
  };
  function apply() {
    bodies.forEach((b, i) => {
      b.points = base[i];
      for (const row of rows)
        if (row.value && row.ids.has(b.id)) b.points = b.points.map((p) => transformPoint(p, row, row.value));
    });
    viewer.updatePose();
    update();
    onPose();
  }
  const stop = () => cancelAnimationFrame(frame);
  rows.forEach((row, i) => {
    const slider = $('[data-travel="' + i + '"]');
    slider.oninput = () => {
      stop();
      row.value = +slider.value / (row.stops ? 1 : 100);
      apply();
    };
    slider.previousElementSibling.onclick = () => {
      stop();
      const start = row.value;
      const end = row.stops ? (start === 1 ? -1 : start + 1) : start >= 0.99 ? 0 : 1;
      if (row.stops || matchMedia("(prefers-reduced-motion: reduce)").matches) {
        row.value = end;
        apply();
        return;
      }
      const t = performance.now();
      function run(now) {
        const a = Math.min(1, Math.max(0, (now - t) / 640));
        row.value = start + (end - start) * a * a * (3 - 2 * a);
        apply();
        if (a < 1) frame = requestAnimationFrame(run);
      }
      frame = requestAnimationFrame(run);
    };
  });
  $("[data-axis]").onchange = update;
  $("[data-space]").oninput = (e) => {
    space = e.target.value && e.target.validity.valid ? +e.target.value * factor() : null;
    update();
  };
  $("[data-restart]").onclick = () => {
    stop();
    rows.forEach((s) => (s.value = 0));
    space = null;
    $("[data-space]").value = "";
    $("[data-axis]").value = "0";
    apply();
    viewer.act("iso");
  };
  update();
  return {
    dispose: stop,
    refresh() {
      if (space !== null) $("[data-space]").value = +(space / factor()).toFixed(5);
      update();
    },
  };
}

export function bindInspector(root, { inspection, getUnits, select, build, change, ask }) {
  const $ = (s) => root.querySelector(s);
  const rows = [...root.querySelectorAll("[data-stock]")];
  let list = [],
    active = -1,
    isolated = false,
    currentId,
    saved = true,
    viewer,
    motion;
  const dims = (vector) => vector.map((v) => fmtLen(v, getUnits())).join(" × ");
  const partName = (b, i) => b.label || b.id || b.name || b.detail?.split(" / ")[0] || "Part " + (i + 1);
  function options() {
    const q = $("[data-search]").value.trim().toLowerCase();
    $("[data-bodies]").innerHTML =
      '<option value="">Choose a part</option>' +
      list
        .map((b, i) => {
          const name = partName(b, i);
          return i === active || [name, b.detail, b.role].join(" ").toLowerCase().includes(q)
            ? `<option value="${i}">${esc(name)}</option>`
            : "";
        })
        .join("");
    $("[data-bodies]").value = active < 0 ? "" : String(active);
  }
  function properties() {
    const b = list[active];
    const p = b && inspection?.pieces?.[b.id];
    const box = b && bounds([b]);
    $("[data-property]").textContent = !b
      ? "Select in the model or list to inspect a body."
      : (p && saved
          ? [
              label(p.role),
              p.material,
              p.grain + " grain",
              p.operations + " operations",
              p.stations + " fitting stations",
            ].join(" · ")
          : b.detail || b.role || "Model") +
        "\nXYZ span · " +
        dims(box.span) +
        "\nMinimum · " +
        dims(box.low);
  }
  function render() {
    const b = list[active];
    const editable = rows.filter((r) => r.dataset.stock === b?.id);
    rows.forEach((r) => (r.hidden = !editable.includes(r)));
    $("[data-stock-grid]").hidden = !editable.length;
    $("[data-isolate]").disabled = !b || !!list[0]?.cartLayouts;
    $("[data-isolate]").textContent = isolated ? "Show all" : "Isolate";
    $("[data-build]").hidden = !b || !Object.hasOwn(inspection?.pieces || {}, b.id);
    $("[data-build]").disabled = !saved;
    $("[data-change]").hidden = !b;
    $("[data-change]").textContent = editable.length ? "Change this part" : "Ask about this part";
    $("[data-change]").disabled = !saved;
    $("[data-direct]").textContent = editable.length
      ? "Edit XYZ size and minimum in source units. Other pieces and fittings stay fixed."
      : b
        ? "Generated geometry · edit the master parameters below."
        : "";
    properties();
    options();
  }
  function isolate() {
    if (list[0]?.cartLayouts) return;
    list.forEach((b, i) => (b.cartExcluded = isolated && i !== active));
    viewer.updatePose();
  }
  function selected(info) {
    active = info?.index ?? -1;
    currentId = list[active]?.id;
    if (isolated && active < 0) {
      isolated = false;
      isolate();
    }
    render();
  }
  $("[data-search]").oninput = options;
  $("[data-bodies]").onchange = (e) => {
    const i = e.target.value === "" ? -1 : +e.target.value;
    if (isolated) {
      isolated = false;
      isolate();
    }
    select(i);
  };
  $("[data-isolate]").onclick = () => {
    isolated = !isolated;
    isolate();
    render();
  };
  $("[data-build]").onclick = () => build(currentId);
  $("[data-change]").onclick = () => {
    if (!saved || active < 0) return;
    if (rows.some((r) => r.dataset.stock === currentId)) change(currentId);
    else ask(partName(list[active], active), $("[data-property]").textContent);
  };
  return {
    selected,
    attach(models, v, source, target) {
      motion?.dispose();
      motion = null;
      list = models;
      viewer = v;
      saved = source;
      const id = target || currentId;
      active = id ? list.findIndex((b) => b.id === id) : -1;
      if (active < 0 || list[0]?.cartLayouts) isolated = false;
      const host = document.querySelector("#tryScene");
      host.replaceChildren();
      if (!list[0]?.cartLayouts && list.length && source)
        motion = mountTry(host, list, inspection?.scenarios || [], viewer, getUnits, properties);
      if (isolated) isolate();
      if (active >= 0) select(active);
      else selected(null);
    },
    dirty() {
      saved = false;
      motion?.dispose();
      document.querySelector("#tryScene").replaceChildren();
      render();
    },
    units() {
      properties();
      motion?.refresh();
    },
    dispose() {
      motion?.dispose();
    },
  };
}
