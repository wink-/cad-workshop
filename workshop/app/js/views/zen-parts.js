// The list and both renderers use the same piece IDs. Selection is local to
// this preview. A previous version's rows can never focus a new assembly.
import { download, esc, label } from "../ui.js";
import { formatDimInputVal } from "./zen-state.js";

export function cutSize(dims, units) {
  const text = dims.map((v) => formatDimInputVal(v, units)).join(" × ");
  return `<span data-cut-mm="${esc(dims.join(","))}">${esc(text)} ${esc(units)}</span>`;
}

export function refreshCutUnits(root, units) {
  for (const el of root.querySelectorAll("[data-cut-mm]")) {
    const dims = el.dataset.cutMm.split(",").map(Number);
    el.textContent = dims.map((v) => formatDimInputVal(v, units)).join(" × ") + " " + units;
  }
  for (const el of root.querySelectorAll("[data-stock-length]")) {
    el.textContent = boardLength(Number(el.dataset.stockLength), units);
  }
}

function boardLength(mm, units) {
  const ft = Math.round(mm / 304.8);
  return units === "in" && Math.abs(mm - ft * 304.8) < .0001
    ? ft + " ft" : formatDimInputVal(mm, units) + " " + units;
}

export function purchaseHtml(cuts, units) {
  const lengths = values => values.map(mm =>
    `<span data-stock-length="${esc(mm)}">${esc(boardLength(mm, units))}</span>`).join(", ");
  const rows = (cuts.board_rules || []).map(rule =>
    `<div>${cutSize(rule.section_mm, units)} · ${lengths(rule.lengths_mm)}</div>`).join("");
  if (!rows && !cuts.board_lengths_mm?.length) return "";
  return `<div class="zenStockPlan"><strong>Stock lengths</strong>
    ${cuts.board_lengths_mm?.length ? lengths(cuts.board_lengths_mm) : ""}${rows}</div>`;
}

function checksHtml(cuts, units) {
  const joints = cuts.joints || [], gaps = cuts.gaps || [];
  const connections = joints.map(row => {
    const type = row.kind === "glue" ? "Glue" : row.quantity_unknown
      ? label(row.kind) + " · Quantity to confirm" : row.count + " × " + label(row.kind);
    const face = row.kind === "glue" || row.kind === "dowel" ? "" : " · " + row.face.toUpperCase();
    return `<li><strong>${esc(row.piece)} → ${esc(row.mate)}</strong><br>
      ${esc(type + face)}${row.length_mm ? " · " + cutSize([row.length_mm], units) : ""}
      ${!row.length_mm && row.kind !== "glue" ? " · Length to confirm" : ""}
      ${row.basis === "proposed" ? " · Proposed" : ""}</li>`;
  }).join("");
  const spaces = gaps.map(row =>
    `<li><strong>${esc(row.between.join(" → "))}</strong><br>${cutSize([row.actual_mm], units)}
      ${row.estimated ? " · " + (100 * row.actual_fraction).toFixed(1) + "% of " + esc(row.reference) +
        " · Photo estimate " + (100 * row.target_fraction).toFixed(1) + "%" : " · Specified"}
      ${row.warning ? "<strong> · Review</strong>" : ""}</li>`).join("");
  const detail = (title, rows, n) => rows
    ? `<details class="zenJointList"><summary>${title} · ${n}</summary><ul>${rows}</ul></details>` : "";
  return detail("Connections", connections, joints.length) + detail("Gap checks", spaces, gaps.length);
}

export function partsHtml(cuts, units, spec) {
  const list = (rows, title, start) => {
    const count = rows.reduce((n, row) => n + row.qty, 0);
    const items = rows.map((row, i) => {
      const dims = row.size_mm || (row.length_mm ? [row.length_mm] : []);
      const detail = [esc(row.material || ""), dims.length && cutSize(dims, units),
        row.diameter_mm && "Ø " + cutSize([row.diameter_mm], units),
        row.basis && !row.length_mm && "Length to confirm",
        row.basis === "proposed" && "Proposed"].filter(Boolean).join(" · ");
      return `<button type="button" class="zenPartRow" data-wood-row="${start + i}" aria-pressed="false">
        <span class="zenPartQty">${esc(row.qty)}×</span>
        <span><strong>${esc(label(row.role))}</strong>${detail ? `<small>${detail}</small>` : ""}</span>
      </button>`;
    }).join("");
    return `<h3>${esc(title)} <span>${count}</span></h3>${items}`;
  };
  return `<section id="zenParts" aria-label="Preview parts" hidden>
    <div class="zenPartsControls"><button type="button" id="zenPartOnly" aria-pressed="false" disabled>Isolate</button>
    <button type="button" id="zenPartAll">Show all</button>
    ${spec?.wood_program ? '<button type="button" id="zenProgramSave" title="Save the editable wood layout locally as JSON">Save layout</button>' : ""}</div>
    <div class="zenPartScroll">
    ${purchaseHtml(cuts, units)}
    ${checksHtml(cuts, units)}
    ${list(cuts.rows, "Wood to cut", 0)}
    ${cuts.hardware.length ? list(cuts.hardware, "Hardware", cuts.rows.length) : "<p>No hardware specified.</p>"}
    <p>Blanks are grouped by size, stock and role. Check machining and hardware before cutting.</p>
    </div></section>`;
}

export function bindParts(root, cuts, bodies, viewer, studio, spec) {
  const panel = root.querySelector("#zenParts");
  if (!panel) return null;
  const thread = root.querySelector("#zenThread");
  const tabs = root.querySelectorAll("[data-wood-tab]");
  const rows = [...cuts.rows, ...cuts.hardware];
  const buttons = [...panel.querySelectorAll("[data-wood-row]")];
  const isolate = panel.querySelector("#zenPartOnly");
  const all = panel.querySelector("#zenPartAll");
  const group = root.querySelector("#draftGroup");
  const save = panel.querySelector("#zenProgramSave");
  if (save && spec?.wood_program) {
    save.onclick = () => {
      // Only the editable layout and its appearance belong in a portable file.
      const { title, material, appearance, units, wood_program } = spec;
      const data = { kind: "wood", title, material, appearance, units, wood_program };
      const base = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
      download((base || "layout") + ".wood.json",
        new Blob([JSON.stringify(data) + "\n"], { type: "application/json" }));
    };
  }
  const id = (b) => b.cartHardware?.id || b.id;
  const visible = new Set(bodies.map(id));
  const targets = rows.map((row) => row.ids.some((key) => visible.has(key)) ? row.ids : row.mounts || []);
  const colors = bodies.map((body) => body.color);
  let active = -1;
  let only = false;
  const show = (idx, single = false) => {
    const row = rows[idx];
    const ids = new Set(targets[idx]);
    active = idx;
    only = Boolean(row && single);
    if (group && row) {
      group.value = "";
      const marker = root.querySelector("#draftAction");
      if (marker) marker.hidden = true;
    }
    if (!row && !viewer.getState?.().measure) viewer.act?.("select", -1);
    buttons.forEach((btn, i) => btn.setAttribute("aria-pressed", String(i === active)));
    isolate.disabled = !row;
    isolate.setAttribute("aria-pressed", String(only));
    all.disabled = !row;
    bodies.forEach((b, i) => {
      const matched = ids.has(id(b));
      b.cartExcluded = only && !matched;
      b.cartTint = matched && !only ? [0.07, 0.68, 0.54] : null;
      if (studio) b.color = b.cartTint || colors[i];
    });
    if (row && !row.stock && row.ids === targets[idx]) viewer.act?.("hardware", true);
    viewer.updatePose?.();
  };
  const open = (value) => {
    panel.hidden = !value;
    thread.hidden = value;
    tabs.forEach((el) => el.setAttribute("aria-pressed", String((el.dataset.woodTab === "parts") === value)));
    if (!value && active >= 0) show(-1);
    if (!value) thread.scrollTop = thread.scrollHeight;
  };
  for (const el of tabs) el.onclick = () => open(el.dataset.woodTab === "parts");
  buttons.forEach((btn, i) => {
    const supported = targets[i].some((key) => visible.has(key));
    btn.disabled = !supported;
    if (!supported) btn.title = "Listed in the schedule. No mesh is available for this fitting.";
    else if (rows[i].ids !== targets[i]) {
      const hint = document.createElement("small");
      hint.textContent = "Highlights mounting stock";
      btn.lastElementChild.append(hint);
    }
    btn.onclick = () => {
      show(i === active ? -1 : i, only);
      btn.scrollIntoView({ block: "nearest" });
    };
  });
  all.disabled = true;
  all.onclick = () => show(-1);
  isolate.onclick = () => show(active, !only);
  return {
    reset() { if (active >= 0) show(-1); },
    selectPart(info) {
      if (panel.hidden || !info) return;
      const i = rows.findIndex((row) => row.ids.includes(info.id));
      if (i >= 0 && i !== active) {
        show(i, only);
        buttons[i].scrollIntoView({ block: "nearest" });
      }
    },
  };
}
