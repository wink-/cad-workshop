import { approach, cutPasses, drillOps, drillTravel, processPlayer } from "./shop-motion.js";

// Shared by Studio and the self-contained local shop packet. Never contact a model here.
// shop.csv already includes trim and inter-piece kerf, in the placed orientation.
// Keep both the tape and the drawing in this coordinate system, even for rotated panels.
export function stockLayout(slot, piece) {
  if (!slot || !piece?.stock || slot.cut.id !== piece.id) return null;
  const { board, cut } = slot;
  const sheet = board.y_mm != null && board.y_mm !== "";
  const width = Number(board.x_mm),
    depth = Number(sheet ? board.y_mm : piece.stock[1]);
  const thickness = Number(piece.stock[2]);
  if (![width, depth, thickness].every((v) => Number.isFinite(v) && v > 0)) return null;
  const coordinate = (v) => (v == null || v === "" ? NaN : Number(v));
  const cells = board.cuts.map((c) => ({
    cut: c,
    x: coordinate(c.x_mm),
    y: sheet ? coordinate(c.y_mm) : 0,
    w: coordinate(c.x_span_mm),
    h: sheet ? coordinate(c.y_span_mm) : depth,
  }));
  if (
    cells.some(
      ({ x, y, w, h }) =>
        !(x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= width + 1e-5 && y + h <= depth + 1e-5),
    )
  )
    return null;
  const target = cells.find((c) => c.cut.id === piece.id);
  if (!target) return null;
  const { x, y, w, h } = target;
  const marks = [
    { edge: "Left", axis: "X", offset: x, start: y, span: h },
    { edge: "Right", axis: "X", offset: x + w, start: y, span: h },
  ];
  if (sheet)
    marks.push(
      { edge: "Top", axis: "Y", offset: y, start: x, span: w },
      { edge: "Bottom", axis: "Y", offset: y + h, start: x, span: w },
    );
  return { board, width, depth, thickness, sheet, cells, target, marks };
}

// The tape reads from the stock datum. The pencil touches only the allocated edge.
export function markPosition(mark, progress) {
  const { axis, offset, start, span } = mark;
  const point = (a, b) => (axis === "X" ? [a, b] : [b, a]);
  const clamp = (v) => Math.max(0, Math.min(1, v));
  const reach = offset ? clamp(progress / 0.44) : 1;
  const stroke = offset ? clamp((progress - 0.44) / 0.44) : clamp(progress / 0.88);
  return {
    tape: point(offset * reach, 0),
    ready: reach === 1,
    from: point(offset, start),
    tip: point(offset, start + stroke * span),
    to: point(offset, start + span),
  };
}

// UV uses the two remaining assembly axes in order, measured from stock minimum.
// Pocket-hole stations specify jig references. They do not specify a drill trajectory.
export function operationLocation(piece, op) {
  const normal = "xyz".indexOf(op.face[0]);
  const camera = { "x-": "left", "x+": "right", "y-": "front", "y+": "back", "z-": "bottom", "z+": "top" }[
    op.face
  ];
  let axis = 0;
  const at = piece.origin.map((origin, i) => {
    if (i === normal) return origin + (op.face[1] === "+" ? piece.size[i] : 0);
    const j = axis++;
    return origin + op.uv[j] + (op.size.length === 1 ? 0 : op.size[j] / 2);
  });
  return { camera, at };
}

export function mountGuide(root, data, view, options = {}) {
  const $ = (sel) => root.querySelector(sel);
  const all = (sel) => [...root.querySelectorAll(sel)];
  const esc = (s) =>
    String(s ?? "").replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
  const { parts, boards, buys, templates } = data;
  const index = new Map(parts.map((part, i) => [part.id, i]));
  const positions = new Map();
  for (const board of boards) for (const cut of board.cuts) positions.set(cut.id, { board, cut });
  const key = `cad-guide-2/${data.name}/${data.revision}/${data.digest}/${data.cutId || "none"}`;
  let saved = {};
  try {
    saved = JSON.parse(localStorage.getItem(key)) || {};
  } catch {}
  let units = options.units || data.units;
  let animateTools = saved.animateTools === true;
  let count = Number.isInteger(saved.count) && saved.count > 0 && saved.count <= 100 ? saved.count : 1;
  const packs = buys.map((r, i) => Math.min(10000, Math.max(1, Math.floor(Number(saved.packs?.[i]) || 1))));
  const done = new Set(Array.isArray(saved.done) ? saved.done : []);
  let copy = Math.min(count, Math.max(1, parseInt(saved.copy) || 1));
  const n = parts.length;
  // The drawer stock depends on the opening. Leave those cuts until the case
  // has been dry-fitted. Stable phase/part IDs also index the saved checkboxes.
  const order = [];
  let start = 0;
  for (let i = 1; i <= n; i++) {
    if (i < n && parts[i].hold === parts[start].hold) continue;
    for (const phase of [0, n]) for (let j = start; j < i; j++) order.push(phase + j);
    start = i;
  }
  const position = () => order.indexOf(step);
  let step = Math.max(0, Math.min(2 * n - 1, parseInt(saved.step) || 0));
  let pose = "whole",
    playTimer = 0,
    frame = 0,
    viewer;
  const save = () => {
    try {
      localStorage.setItem(key, JSON.stringify({ count, copy, step, packs, done: [...done], animateTools }));
    } catch {}
  };
  function dim(value) {
    const mm = Number(value);
    if (units === "mm") return Number(mm.toFixed(5)) + " mm";
    const inch = Math.abs(mm) / 25.4,
      ticks = Math.round(inch * 64);
    if (Math.abs(inch - ticks / 64) > 1e-5) return Number((mm / 25.4).toFixed(4)) + "″";
    const whole = Math.floor(ticks / 64);
    let num = ticks % 64,
      den = 64;
    while (num && num % 2 === 0) {
      num /= 2;
      den /= 2;
    }
    return (mm < 0 ? "−" : "") + (num ? (whole ? whole + "-" : "") + num + "/" + den : whole) + "″";
  }
  const dims = (values) => values.map(dim).join(" × ");
  const size = (r) => [r.x_mm, r.y_mm].filter(Boolean).map(dim).join(" × ");
  const face = (side) =>
    ({ "x-": "left", "x+": "right", "y-": "front", "y+": "back", "z-": "bottom", "z+": "top" })[side] +
    " (" +
    side.toUpperCase() +
    ")";
  const byId = (id) => parts[index.get(id)];
  const label = (cut) => byId(cut.id)?.name || cut.id;
  function check(id, text) {
    return `<label class="ga-check"><input type="checkbox" data-check="${esc(id)}" ${done.has(id) ? "checked" : ""}>${esc(text)}</label>`;
  }
  function fitting(h) {
    let text = h.name + (h.length ? " · " + dim(h.length) : "");
    if (h.mate) {
      if (h.diameter) text += " · Ø " + dim(h.diameter);
      if (!h.length) text += " · length to confirm";
      if (h.basis === "proposed") text += " · proposed";
      text += (h.kind === "dowel" ? " · paired bores" : " · " + face(h.face)) + " → " + label({id:h.mate});
    }
    return text;
  }
  function connections(p) {
    return (p.connections || []).map((j) =>
      `${j.quantity} × #${j.gauge} × ${dim(j.length)} through ${j.piece} (${face(j.face)}) into ${j.receiver}`
    );
  }
  function related(p) {
    const mounts = p.hardware.filter((h) => ["handle", "pull", "handle-vertical"].includes(h.kind));
    if (!mounts.length && p.role !== "drawer-front") return [];
    const prefix = p.id.replace(/-front$/, "");
    return parts
      .filter((a) => a !== p)
      .flatMap((a) => a.hardware.filter((h) =>
        h.kind === "handle-bolt"
          ? mounts.some((m) => h.id.startsWith(m.id + "-bolt-"))
          : p.role === "drawer-front" && a.id.startsWith(prefix + "-") && a.role.startsWith("drawer") &&
            /handle-bolt|cabinet-screw/.test(h.kind)));
  }
  function fasteners(p) {
    const items = [...p.hardware, ...related(p)];
    const grouped = new Map();
    for (const item of items) grouped.set(fitting(item), (grouped.get(fitting(item)) || 0) + 1);
    const bolts = items.filter((item) => item.kind.startsWith("handle-bolt"));
    const labels = [...grouped].map(([name, k]) => k + " × " + name);
    if (bolts.length === 2)
      labels.push(
        dim(Math.hypot(...bolts[0].at.map((x, i) => x - bolts[1].at[i]))) +
          " pull centers • verify the actual pull",
      );
    return labels;
  }
  function reveal(p) {
    if (!p.gaps) return "";
    const [left, right, bottom, top] = p.gaps;
    const opening = dims([p.size[0] + left + right, p.size[2] + bottom + top]);
    const gaps = p.gaps.every((v) => Math.abs(v - left) < 1e-5)
      ? dim(left) + " all around"
      : p.gaps.map((v, i) => ["left ", "right ", "bottom ", "top "][i] + dim(v)).join(", ");
    return `Nominal opening ${opening} · reveal ${gaps}.`;
  }
  function details(p) {
    const notes = p.ops.map((o) => {
      const axes = "XYZ".replace(o.face[0].toUpperCase(), "").split("");
      const at = axes.map((a, j) => a + " " + dim(o.uv[j])).join(", ");
      const shape = (o.size.length === 1 ? "Ø " : "") + dims(o.size);
      return (
        `${o.kind} · ${face(o.face)} · ${shape} · ${at} · ` +
        (o.kind === "pocket-hole" ? "jig reference" : dim(o.depth) + " deep")
      );
    });
    for (const a of p.profiles)
      notes.push(
        `${a.kind} · ${face(a.face)} · ${a.edges.join(", ")} · ${dim(a.size_mm)}` +
          (a.depth_mm ? " × " + dim(a.depth_mm) + " deep" : ""),
      );
    return notes;
  }
  function tools(p) {
    const kit = ["Square", "Saw"];
    if (p.hardware.length || p.ops.some((o) => o.size.length === 1)) kit.push("Drill / driver");
    if (p.ops.some((o) => o.kind === "pocket-hole")) kit.push("Pocket-hole jig");
    if (p.ops.some((o) => o.kind === "notch")) kit.push("Jigsaw or handsaw");
    if (p.profiles.length || p.ops.some((o) => o.kind === "groove")) kit.push("Router or suitable saw setup");
    kit.push("Clamps");
    return kit;
  }
  function stockText(p) {
    const pos = positions.get(p.id);
    if (!pos) return "No stock assignment • check the cut plan";
    const { board, cut } = pos;
    return (
      `${board.stock} / slot ${cut.slot} · ${board.label} · ${size(board)} · X ${dim(cut.x_mm)}` +
      (cut.long_mm && +cut.x_span_mm > +cut.long_mm + 0.001 ? ` · rough ${dim(cut.x_span_mm)} → finished ${dim(cut.long_mm)}` : "") +
      (cut.y_mm ? `, Y ${dim(cut.y_mm)}${cut.rotated_90 === "yes" ? " · rotated 90°" : ""}` : "")
    );
  }
  function prepare(p) {
    const steps = [
      `Match ${p.id} to ${p.material}. Check the actual stock, mark the reference faces and label the cut. Finished size ${dims(p.stock)}.`,
    ];
    const blank = positions.get(p.id)?.cut;
    if (blank?.long_mm && +blank.x_span_mm > +blank.long_mm + 0.001)
      steps.unshift(`Rough cut ${dim(blank.x_span_mm)}. Trim to ${dim(blank.long_mm)} at final sizing.`);
    if (p.hold)
      steps.unshift("Cut to final size only after checking the opening, slide clearances and mating parts.");
    if (p.ops.some((o) => o.kind === "pocket-hole"))
      steps.push("Set the jig and collar for the measured thickness. Check the exit on scrap.");
    if (p.ops.some((o) => o.kind === "groove"))
      steps.push("Test the groove against the actual panel thickness before cutting the set.");
    if (p.ops.some((o) => o.kind === "notch"))
      steps.push("Mark the waste on the named face. Dry-fit around the mating parts.");
    if (p.profiles.length) steps.push("Mark the listed edges. Test the edge profile on an offcut.");
    return steps.join(" ");
  }
  function materialList() {
    return buys.map((r, i) => {
      const qty = Number(r.quantity) * count;
      const pairs = /^slide-\d+in$/.test(r.group) && qty % 2 === 0 && Number(r.quantity) % 2 === 0;
      const per = Number(r.quantity);
      const section = /^(.+?) ([\d.]+)(?: x ([\d.]+))? mm$/.exec(r.group);
      let item = r.label;
      if (r.category !== "hardware" && section) {
        const actual = dims(section.slice(2).filter(Boolean));
        item =
          r.label === r.group || units === "mm"
            ? section[1] + " " + actual
            : r.label + " (" + actual + " actual)";
      }
      if (["handle", "pull", "handle-vertical"].includes(r.group)) {
        const spacings = [
          ...new Set(
            parts
              .filter((p) => p.hardware.some((h) => h.kind === r.group))
              .flatMap((p) => fasteners(p).filter((v) => v.includes("pull centers"))),
          ),
        ];
        if (spacings.length === 1) item += " · " + spacings[0];
      }
      const label = item + (size(r) ? " · " + size(r) : "");
      const pack = packs[i];
      const amount = pairs ? `${qty / 2} ${qty === 2 ? "pair" : "pairs"} (${qty} slides)` : String(qty);
      const purchase = pack > 1 ? `${Math.ceil(qty / pack)} ${qty > pack ? "packs" : "pack"} of ${pack}` : "";
      const ids = new Set((r.ids || "").split(" "));
      const uses = [
        ...new Set(boards.filter((b) => ids.has(b.stock)).flatMap((b) => b.cuts.map((c) => c.role))),
      ].join(", ");
      const targets =
        r.category === "hardware"
          ? parts.filter((p) => p.hardware.some((h) => h.kind === r.group)).map((p) => p.id)
          : boards.filter((b) => ids.has(b.stock)).flatMap((b) => b.cuts.map((c) => c.id));
      return { label, per, amount, purchase, pack, uses, targets, hardware: r.category === "hardware" };
    });
  }
  function shoppingText() {
    const lines = materialList().map((r) =>
      [r.amount + " × " + r.label, r.purchase, r.uses].filter(Boolean).join(" — "),
    );
    return [
      `${data.name} · ${count} build(s) · ${data.revision}`,
      boards.length
        ? "Repeat stock plan per build. Check pack contents."
        : "Stock plan missing. Hardware only.",
      ...lines,
      "Supplies to check (unpriced)",
      ...data.supplies,
      "Tools",
      ...data.tools,
    ].join("\n");
  }
  function shopping(print = false) {
    const links = (ids) =>
      print || !ids.length
        ? ""
        : `<details><summary>Used on ${ids.length} piece${ids.length === 1 ? "" : "s"}</summary>
      ${ids
        .filter((id) => index.has(id))
        .map(
          (id) =>
            `<button type="button" data-part="${index.get(id)}">${esc(parts[index.get(id)].name)}</button>`,
        )
        .join("")}</details>`;
    return `<h3>Purchasing list · ${count} build${count === 1 ? "" : "s"}</h3>
    <p>${boards.length ? "Repeat the checked stock layout for each build." : "No cut plan yet. Generate one to include stock and board layouts."}
    ${data.cost != null ? esc(data.currency) + " " + (data.cost * count).toFixed(2) + " estimated at scheduled rates. " : ""}
    Verify locally. Pack rounding, supplies, tax and labor are excluded.</p>
    <div class="ga-scroll"><table><thead><tr><th>Item and use</th><th>Per build</th><th>Total needed</th><th>Units per pack</th><th>Buy</th></tr></thead><tbody>
    ${materialList()
      .map(
        (
          r,
          i,
        ) => `<tr><td>${print ? esc(r.label) : check("buy/" + count + "/" + i, r.label)}<small>${esc(r.uses)}</small>${links(r.targets)}</td>
      <td>${r.per}</td><td>${esc(r.amount)}</td>
      <td>${r.hardware && !print ? `<input type="number" aria-label="Units per pack for ${esc(r.label)}" min="1" max="10000" value="${r.pack}" data-pack="${i}">` : r.hardware ? r.pack : "—"}</td>
      <td>${esc(r.purchase || r.amount)}</td></tr>`,
      )
      .join("")}</tbody></table></div>
    <p class="ga-sub">Confirm bundled screws before buying loose hardware. Enter pack sizes in individual units.</p>
    <h4>Supplies to check · unpriced</h4><div class="ga-row">${data.supplies.map((s, i) => check("supply/" + count + "/" + i, s)).join("")}</div>
    <h4>Suggested tools</h4><div class="ga-row">${data.tools.map((s, i) => `<div>${check("tool/" + i, s)}${links(parts.filter((p) => tools(p).includes(s)).map((p) => p.id))}</div>`).join("")}</div>`;
  }
  function sheetMap(b, focus) {
    const w = Number(b.x_mm),
      h = Number(b.y_mm),
      font = Math.max(w, h) / 48;
    return `<svg class="ga-sheet" viewBox="0 0 ${w} ${h}" aria-label="Sheet layout from the stock plan, X right and Y down">
      <rect width="${w}" height="${h}" fill="#edeae3"/>
      ${b.cuts
        .map((c) => {
          const x = +c.x_mm,
            y = +c.y_mm,
            a = +c.x_span_mm,
            d = +c.y_span_mm;
          const hFit = a > font * 9 && d > font * 4;
          const id = index.get(c.id);
          return `<g data-segment="${id}" class="${focus === c.id ? "ga-focus" : ""}"><title>${esc(label(c))} · ${dims([a, d])}</title>
          <rect x="${x}" y="${y}" width="${a}" height="${d}" stroke="#30635b" fill="#cce7dd" stroke-width="${font / 16}"/>
          <text x="${x + a / 2}" y="${y + d / 2}" text-anchor="middle" font-size="${Math.min(font, a / 3, d / 2)}" fill="#113733">${esc(c.slot)}${hFit && a > label(c).length * font * 0.8 + font * 2 ? " · " + esc(label(c)) : ""}</text>
          ${hFit ? `<text x="${x + a / 2}" y="${y + d / 2 + font * 1.25}" text-anchor="middle" font-size="${Math.min(font * 0.86, a / 17)}" fill="#113733">${dims([a, d])}</text>` : ""}</g>`;
        })
        .join("")}</svg>`;
  }
  function mapBoard(b, print, focus) {
    const length = Number(b.x_mm),
      sheet = !!b.y_mm;
    const pct = (x) => ((x / length) * 100).toFixed(4) + "%";
    const cells = b.cuts
      .map((c, i) => {
        const w = Number(c.x_span_mm) / length;
        const short = label(c)
          .replace(/^Drawer \d+ /i, "Drawer ")
          .replace("Case side ", "Side ")
          .replace("Rail bottom front", "Lower rail")
          .replace("Rail top front", "Upper rail");
        const lines = dim(c.x_span_mm);
        const mid = pct(Number(c.x_mm) + Number(c.x_span_mm) / 2);
        const room = w * 670;
        const fits = room > lines.length * 6 + 8;
        const alias = short.length * 5.8 + 7 < room ? short : "Slot " + c.slot;
        return `<g ${!print && index.has(c.id) ? 'data-segment="' + index.get(c.id) + '"' : ""}><title>${esc(label(c))} · ${esc(lines)}</title>
        <rect x="${pct(c.x_mm)}" y="0" width="${pct(c.x_span_mm)}" height="47" fill="${i % 2 ? "#c4dfd8" : "#deeee9"}" stroke="#316b65" stroke-width=".8"/>
        <text x="${mid}" y="${fits ? 18 : 26}" text-anchor="middle" font-size="11" font-weight="600" fill="#163c39">${fits ? esc(alias) : room > 19 ? esc(c.slot) : ""}</text>
        ${fits ? `<text x="${mid}" y="34" text-anchor="middle" font-size="11" fill="#163c39">${esc(lines)}</text>` : ""}</g>`;
      })
      .join("");
    const waste = sheet ? "" : ` · ${dim(Number(b.offcuts) * 1000)} offcut`;
    const trim = sheet ? "" : " · trim " + dim(Number(b.trim) * 500) + " per end";
    const stockLabel = b.label.replace(/([\d.]+) mm$/, (_, v) => dim(v));
    return `<article class="ga-board"><strong>${esc(b.stock)} · ${esc(stockLabel)} · ${size(b)}</strong>${esc(trim + waste)}
      ${sheet ? (print ? "" : sheetMap(b, focus)) : `<div class="ga-scroll"><svg role="img" aria-label="Stock layout, slots listed below" width="100%" height="48"><rect width="100%" height="47" fill="#edeae3"/>${cells}</svg></div>`}
      <div class="ga-slots">${b.cuts
        .map((c) => {
          const part = byId(c.id);
          const text = `${c.slot}. ${label(c)} · ${dim(c.x_span_mm)}${sheet ? " × " + dim(c.y_span_mm) : ""}${part?.hold ? " *" : ""}`;
          if (print || !part) return `<span>${esc(text)}</span>`;
          return `<button type="button" data-part="${index.get(part.id)}">${esc(text)}${c.rotated_90 === "yes" ? " · rotated 90°" : ""}</button>`;
        })
        .join("")}</div></article>`;
  }
  function layouts(print = false) {
    return `<h3>Board layouts · repeat ${count}×</h3><p>${data.kerf != null ? dim(data.kerf) + " kerf. " : ""}Finished cuts in slot order. Pale gaps include trim, kerf and offcuts. * Check fit before final cuts. See the full maps for sheet orientation.</p>
      ${boards.map((b) => mapBoard(b, print)).join("") || "<p>Generate a cut plan first.</p>"}`;
  }
  function cutList(interactive = false) {
    // Group only the cutting operation. Equal blanks may need different faces.
    const lines = new Map();
    for (const p of parts) {
      const k = JSON.stringify([p.material, p.stock, p.role, p.hold, p.grain]);
      if (!lines.has(k)) lines.set(k, []);
      lines.get(k).push(p);
    }
    return `<h3>Cut list · ${count} build${count === 1 ? "" : "s"}</h3>
      <p>Sizes are finished blanks. Match each label to its machining schedule. * Confirm the actual opening and hardware before final sizing.</p>
      <div class="ga-scroll"><table><thead><tr><th>Parts</th><th>Stock</th><th>Size</th><th>Each build</th><th>Total</th></tr></thead>
      <tbody>${[...lines.values()]
        .map((group) => {
          const p = group[0],
            stock = positions.get(p.id)?.board.label || p.material;
          const names = esc(group.map((x) => x.name).join(", "));
          const indices = group.map((x) => index.get(x.id)).join(" ");
          return `<tr${interactive ? ` data-group="${indices}"` : ""}><td>${interactive ? `<button type="button" data-part="${index.get(p.id)}">${names}</button>` : names}${p.hold ? " *" : ""}</td><td>${esc(stock)}</td><td>${dims(p.stock)}</td><td>${group.length}</td><td>${group.length * count}</td></tr>`;
        })
        .join("")}</tbody></table></div>`;
  }
  function sketch(p) {
    // Project the stock envelope. The 1:1 template remains the cutting reference.
    const [l, w, t] = p.stock;
    const s = Math.min(105 / (l + w * 0.52), 53 / (t + w * 0.55));
    const dx = w * 0.52 * s,
      dy = w * 0.55 * s,
      x = l * s,
      z = t * s;
    const top = `0,${dy} ${x},${dy} ${x + dx},0 ${dx},0`;
    const side = `${x},${dy} ${x + dx},0 ${x + dx},${z} ${x},${dy + z}`;
    return `<svg role="img" aria-label="Stock blank" viewBox="-2 -2 110 58" width="104" height="55">
      <g transform="translate(${(105 - x - dx) / 2},${(53 - z - dy) / 2})" stroke="#385a56" stroke-width=".8" stroke-linejoin="round">
      <rect y="${dy}" width="${x}" height="${z}" fill="#aed3c8"/><polygon points="${side}" fill="#639a8c"/><polygon points="${top}" fill="#e0f0e8"/></g></svg>`;
  }
  function printGuide() {
    return `<div class="ga-paper"><strong>${esc(data.name)} · ${esc(data.revision)}</strong>${shopping(true)}</div>
      <div class="ga-paper">${cutList()}</div>${boards.length ? `<div class="ga-paper">${layouts(true)}</div>` : ""}
      <div class="ga-paper"><h3>Piece by piece · repeat for each build</h3>
      <p>Suggested dry-fit sequence. Confirm joints, order and clearances before fastening. Coordinates start at the piece minimum. Check hardware patterns separately. Fittings may appear on both mating pieces. Buy from the totals above.</p>
      ${parts
        .map(
          (
            p,
            i,
          ) => `<article class="ga-item">${sketch(p)}<div><strong>${i + 1}. ${esc(p.name)} · ${esc(dims(p.stock))}</strong>
        <small>${esc(p.id)} · ${esc(stockText(p))}</small>
        ${p.hold ? "<b>Check the opening before final sizing. </b>" : ""}${esc(p.cue)} ${esc(reveal(p))}
        <div>${esc(details(p).join(" / "))}</div><div>${esc(fasteners(p).join(" · "))}</div>
        <div>${esc(connections(p).join(" · "))}</div></div></article>`,
        )
        .join("")}
      <p>Before use, verify actual hardware, connections, movement, stability, load capacity and anchorage.</p></div>`;
  }
  if (options.print) {
    const update = () => {
      root.innerHTML = printGuide();
    };
    update();
    return {
      setUnits(v) {
        units = v;
        update();
      },
    };
  }

  root.innerHTML = `<div class="ga-top"><div><h2>Build Along</h2><small>${n} pieces · ${esc(data.name)} · ${esc(data.revision)}</small></div>
    <div class="ga-row"><label>Build quantity <input type="number" data-qty min="1" max="100" value="${count}"></label>
    <label>Working on <select data-copy></select></label></div></div>
    <div class="ga-row ga-nav">${["Build", "Buy", "Board layouts", "Pieces"].map((s, i) => `<button type="button" data-page="${i}">${s}</button>`).join("")}
    <button type="button" data-guide-print>Print build guide</button>
    ${options.stepFile ? '<button type="button" data-step-file>Download STEP</button>' : ""}
    ${templates?.pdf ? `<button type="button" data-pdf>Templates · ${templates.pages} pages (${esc(templates.paper)})</button>` : ""}</div>
    ${templates?.large ? `<p>Large template set. Select a piece below for its local template command.</p>` : ""}
    <div data-panel="0">
     <div class="ga-layout"><div class="ga-view"><div class="ga-row ga-viewbar">
       <button type="button" data-pose="whole">All parts</button><button type="button" data-pose="piece">Isolate</button>
       <button type="button" data-pose="stage">By step</button>
       <button type="button" data-stations aria-pressed="false">Fitting locations</button>
       <button type="button" data-reset>Reset view</button></div>
       <div class="ga-row"><select data-jump aria-label="Build stages"></select><button data-drawing type="button">Show drawing</button></div>
       <div class="ga-row ga-process-bar" role="group" aria-label="Process playback">
        <button type="button" data-bench>3D workbench</button>
        <button type="button" data-pose="mark">Mark stock</button>
        <button type="button" data-motion="cut">Cut blank</button>
        <button type="button" data-motion="drill">Drill</button>
        <button type="button" data-motion="fit">Fit piece</button>
        <button type="button" data-diagram hidden>Diagram</button>
        <label><input type="checkbox" data-tool-motion ${animateTools ? "checked" : ""}> Animate cuts &amp; drilling</label>
       </div>
       <div data-process-view hidden></div>
       <canvas aria-label="3D assembly. Select a piece or use the piece menu." tabindex="0"></canvas>
       <small data-world-note role="status"></small>
       <section data-workbench hidden>
        <canvas tabindex="0" aria-label="3D workbench. Drag to orbit, scroll to zoom, select a part."></canvas>
        <div><span data-bench-part></span><span data-bench-hint></span></div>
       </section>
       <section data-process-controls hidden>
         <div class="ga-row"><select data-pass aria-label="Pass or location"></select><strong data-motion-title></strong></div>
         <div class="ga-transport" data-motion-transport>
           <button type="button" data-motion-play>Play motion</button>
           <input type="range" data-motion-time min="0" max="1000" aria-label="Motion progress">
           <output data-motion-status></output>
         </div>
         <small data-motion-note></small>
       </section>
       <div data-drawing-host hidden></div>
       <section data-mark-view hidden>
         <strong data-mark-title></strong><small data-mark-origin></small>
         <div data-mark-diagram></div>
         <div class="ga-row"><button type="button" data-play-marks>Play marks</button><strong data-mark-status aria-live="polite"></strong>
           <label><input type="checkbox" data-mark-motion> Animate tools</label></div>
         <div data-mark-choices role="group" aria-label="Blank edge distances"></div>
         <small data-mark-note></small>
       </section>
       <small data-orbit-hint>Drag to orbit · Scroll to zoom · Select a piece to inspect it</small>
       <div data-operation-info hidden aria-live="polite"></div>
       <div class="ga-transport"><button type="button" data-movie aria-pressed="false">Play build</button>
       <select data-speed aria-label="Workbench playback speed"><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option></select>
       <button type="button" data-prev>Previous</button><button type="button" data-play>Play steps</button>
       <input type="range" data-scrub min="0" max="${2 * n - 1}" aria-label="Build step"><button type="button" data-next>Next</button></div>
       <div class="ga-progress" aria-live="polite"></div>
       <div class="ga-ask"><h3>Ask about <span data-subject></span></h3><div data-controls></div>
        <div data-thread aria-live="polite"></div>
        <form><input aria-label="Question about selected piece" placeholder="Ask about size, cuts, fittings or assembly…" required maxlength="850" autocomplete="off"><button type="submit">Ask</button></form>
        <small data-local>Offline · Answers use this piece’s schedule. Open Shop Packet in Studio for provider chat.</small></div>
     </div>
     <div class="ga-info"><label>Piece <select data-piece>${parts.map((p, i) => `<option value="${i}">${i + 1} · ${esc(p.name)}</option>`).join("")}</select></label>
      <div class="ga-row"><button type="button" data-stage="0">Make</button><button type="button" data-stage="1">Assemble</button>${options.edit ? '<button type="button" data-edit>Open in Design</button>' : ""}</div>
      <div data-facts></div>
     </div></div>
     <p class="ga-sub">Concept sequence for dry fitting. Motion illustrates placement only. Check joints, stability, loads and actual hardware before use.</p>
    </div>
    <div data-panel="1" hidden><div class="ga-row"><button type="button" data-clipboard>Copy shopping list</button><button type="button" data-txt>Save shopping list</button><button type="button" data-print>Print list</button><span role="status" data-notice></span></div><div data-list></div></div>
    <div data-panel="2" hidden><div class="ga-row"><button type="button" data-print>Print board layouts</button>
      ${boards.length ? '<button type="button" data-blanks aria-pressed="false">3D blanks</button>' : ""}</div>
      <div class="ga-saw"><div><div class="ga-view" data-blank-pane hidden>
      <h3>Cut blanks · one build</h3>
      <p>Before machining. Stock rows are separated for viewing. Hover a cut-list row to find all matches, or select a blank for its steps.</p>
      <canvas aria-label="Cut blanks in stock order" tabindex="0"></canvas>
      </div><div data-maps></div></div><div data-linked-cuts></div></div></div>
    <div data-panel="3" hidden><div data-cut-list></div><h3>Individual parts · <span data-total></span></h3><div class="ga-pieces"></div></div>
    <div class="ga-paper-copy"></div>`;

  // Mark the actual scheduled stations separately from the representative
  // hardware meshes. An octahedron is a locator, never a drill diameter.
  let showStations = false,
    operation = -1,
    locationTimer = 0;
  function locator(p, h) {
    const r = Math.min(6, Math.max(2, Math.max(...p.size) * 0.018));
    return {
      id: h.id,
      owner: p.id,
      fitting: true,
      station: true,
      role: "hardware",
      cartExcluded: true,
      points: [
        [r, 0, 0],
        [0, r, 0],
        [-r, 0, 0],
        [0, -r, 0],
        [0, 0, r],
        [0, 0, -r],
      ].map((q) => q.map((x, j) => x + h.at[j])),
      faces: [
        [0, 1, 4],
        [1, 2, 4],
        [2, 3, 4],
        [3, 0, 4],
        [1, 0, 5],
        [2, 1, 5],
        [3, 2, 5],
        [0, 3, 5],
      ],
    };
  }
  const markers = parts.flatMap((p) => p.hardware.map((h) => locator(p, h)));
  // Reuse one locator even for long runs of shelf-pin holes.
  const pointer = locator(parts[0], { id: "operation-reference", at: parts[0].origin });
  const bodies = [...data.meshes.map((m) => ({ ...m })), ...markers, pointer];
  const paths = bodies.map((m) => m.points);
  const statuses = bodies.map((m) => index.get(m.owner));
  const canvas = $("canvas");
  let drawing = false;
  const reduce = globalThis.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
  const marking = markingGuide($("[data-mark-view]"), { dim, esc, index, label, reduce });
  let motion = null;
  const panel = $("[data-workbench]"),
    boardCanvas = $("[data-workbench] canvas");
  const speed = () => Number($("[data-speed]").value);
  let world = null,
    loading = null,
    disposed = false,
    unavailable = options.bench === false;
  let benchEnabled = !unavailable,
    context = null,
    time = 0,
    tour = null,
    dwell = 0;
  const sceneShown = () => benchEnabled && !!context && !!world && !drawing;
  function syncWorld() {
    const shown = sceneShown();
    panel.hidden = !shown;
    $(".ga-view").classList.toggle("ga-3d", shown);
    $("[data-bench]").setAttribute("aria-pressed", String(shown));
    $("[data-bench]").disabled = unavailable;
    $("[data-movie]").disabled = unavailable;
    $("[data-diagram]").hidden = !motion || !context || unavailable;
    $("[data-diagram]").textContent = benchEnabled ? "Diagram" : "3D view";
    if (shown) $("[data-reset]").disabled = false;
    $("[data-orbit-hint]").hidden = shown || canvas.hidden;
  }
  function fallback() {
    world?.dispose();
    world = null;
    unavailable = true;
    benchEnabled = false;
    $("[data-world-note]").textContent =
      "3D workbench unavailable. Showing the checked diagram and technical assembly.";
    syncWorld();
  }
  function mountScene(value, ready = false) {
    context = value;
    if (!value && pose === "bench") context = { mode: "bench", part: current() };
    syncWorld();
    if (!benchEnabled || !context) return;
    if (world) {
      try {
        world.show(context);
        if (ready || !motion) world.seek(time);
      } catch {
        fallback();
      }
      return;
    }
    if (!loading) {
      $("[data-world-note]").textContent = "Loading workbench…";
      loading = import("./shop-world.js")
        .then(({ createWorkbench }) => {
          if (disposed) return;
          world = createWorkbench(boardCanvas, data, {
            onPause: stop,
            onHover: (id) => {
              $("[data-bench-part]").textContent = byId(id)?.name || current().name;
            },
            onPick: (id) => go(index.get(id), "bench", false),
            drillTravel,
          });
          $("[data-world-note]").textContent = "";
          mountScene(context, true);
        })
        .catch(fallback);
    }
  }
  function paintScene(t) {
    time = t;
    if (sceneShown()) world.seek(t);
  }
  function endTour() {
    tour = null;
    clearTimeout(dwell);
    $("[data-movie]").textContent = "Play build";
    $("[data-movie]").setAttribute("aria-pressed", "false");
  }
  function nextClip() {
    if (!tour) return;
    const job = tour.shift();
    if (!job) {
      endTour();
      return;
    }
    startMotion(job.mode, 0, true, job.k);
  }
  function playBuild() {
    if (tour) {
      stop();
      return;
    }
    stop();
    benchEnabled = true;
    tour = [];
    for (const id of order) {
      const k = id % n,
        p = parts[k];
      if (id >= n) tour.push({ mode: "fit", k });
      else {
        if (cutPasses(stockLayout(positions.get(p.id), p)).length) tour.push({ mode: "cut", k });
        if (drillOps(p).length) tour.push({ mode: "drill", k });
      }
    }
    const cursor = tour.findIndex(
      (j) => j.k === step % n && (motion ? j.mode === motion.mode : j.mode === (step >= n ? "fit" : "cut")),
    );
    if (cursor > 0 && cursor < tour.length - 1) tour.splice(0, cursor);
    $("[data-movie]").textContent = "Stop build";
    $("[data-movie]").setAttribute("aria-pressed", "true");
    nextClip();
  }
  boardCanvas.addEventListener("webglcontextlost", () => {
    if (!disposed) fallback();
  });
  if (unavailable)
    $("[data-world-note]").textContent = "Open Studio or the offline packet for the 3D workbench.";
  const player = processPlayer(root, {
    dim,
    face,
    details,
    drawFit,
    scene: mountScene,
    onFrame: paintScene,
    speed,
    next: nextClip,
    select: (i, run) => {
      if (!run) endTour();
      startMotion(motion.mode, i, run);
    },
  });
  function redrawStock() {
    const part = parts[step % n],
      slot = positions.get(part.id),
      host = $("[data-drawing-host]"),
      layout = stockLayout(slot, part);
    const drills = drillOps(part);
    const drill = $('[data-motion="drill"]'),
      cutButton = $('[data-motion="cut"]');
    cutButton.disabled = !cutPasses(layout).length;
    cutButton.title = cutButton.disabled
      ? "No scheduled kerf strip for this blank"
      : "Replay the planned splits for this blank";
    drill.disabled = !drills.length;
    drill.textContent =
      !drills.length || drills.every((d) => !d.jig)
        ? "Drill"
        : drills.every((d) => d.jig)
          ? "Locate jig"
          : "Drill / jig";
    drill.title = drill.disabled ? "No round operations for this piece" : "Follow the face schedule";
    all("[data-motion]").forEach((el) =>
      el.setAttribute("aria-pressed", String(el.dataset.motion === motion?.mode)),
    );
    $('[data-pose="mark"]').disabled = !layout;
    if (pose === "mark" && !layout) pose = "stage";
    const measuring = pose === "mark";
    marking.show(measuring ? layout : null, drawing, units, data.kerf, part);
    $("[data-drawing]").disabled = !slot;
    drawing = drawing && !!slot;
    canvas.hidden = drawing || measuring || !!(motion && motion.mode !== "fit");
    $("[data-orbit-hint]").hidden = canvas.hidden;
    $("[data-reset]").disabled = drawing || (canvas.hidden && !measuring);
    $("[data-process-view]").hidden = drawing || !motion || motion.mode === "fit";
    $("[data-process-controls]").hidden = drawing || !motion;
    syncWorld();
    host.hidden = !drawing || measuring;
    $("[data-drawing]").textContent = drawing ? "Hide drawing" : "Show drawing";
    if (host.hidden) {
      host.replaceChildren();
      return;
    }
    const { board, cut } = slot;
    const sheet = !!board.y_mm;
    host.innerHTML = `<h3>Mark stock · slot ${esc(cut.slot)}</h3>
      <p>Origin at ${sheet ? "untrimmed top left" : "untrimmed left end"}. X → ${dim(cut.x_mm)}${sheet ? " · Y ↓ " + dim(cut.y_mm) : ""} · Kerf ${data.kerf == null ? "unspecified" : dim(data.kerf)}.</p>
      ${mapBoard(board, false, cut.id)}<small>Axes show layout directions. Confirm tool path, grain and saw setup separately.</small>`;
    host.querySelector('[data-segment="' + (step % n) + '"]')?.classList.add("ga-focus");
  }
  const stages = [];
  for (const i of order) {
    const name = (i < n ? "Make · " : "Assemble · ") + parts[i % n].group;
    if (stages.at(-1)?.name !== name) stages.push({ name, i });
  }
  $("[data-jump]").innerHTML = stages
    .map(({ name, i }) => `<option value="${i}">${esc(name)}</option>`)
    .join("");
  $("[data-jump]").onchange = (e) => go(+e.target.value);
  let page = 0;
  function stop() {
    endTour();
    marking.pause();
    player.pause();
    clearTimeout(locationTimer);
    locationTimer = 0;
    const next = $("[data-run-locations]");
    if (next) next.textContent = "Play locations";
    clearTimeout(playTimer);
    playTimer = 0;
    $("[data-play]").textContent = "Play steps";
  }
  function showPage(i) {
    if (i !== 0) stop();
    page = i;
    all("[data-panel]").forEach((el) => (el.hidden = Number(el.dataset.panel) !== i));
    all("[data-page]").forEach((el) =>
      el.setAttribute("aria-pressed", String(Number(el.dataset.page) === i)),
    );
  }
  function drawFit(delta, remaining) {
    if (sceneShown() && motion?.mode === "fit") return;
    for (let i = 0; i < bodies.length; i++)
      if (statuses[i] === step % n && bodies[i] !== pointer) {
        bodies[i].points = remaining
          ? paths[i].map((v) => v.map((x, j) => x + delta[j] * remaining))
          : paths[i];
      }
    viewer.updatePose();
  }
  function renderScene(animate, delta) {
    cancelAnimationFrame(frame);
    const k = step % n;
    const single = pose === "piece" || (pose === "stage" && step < n);
    bodies.forEach((m, i) => {
      const active = statuses[i] === k;
      m.cartExcluded = single ? !active : pose === "stage" && statuses[i] > k;
      if (m.station) m.cartExcluded = !showStations || !active || m === pointer;
      else if (m.fitting && operation >= 0) m.cartExcluded = true;
      else if (m.fitting && active && showStations) m.cartExcluded = true;
      m.cartTint = active ? (m.fitting ? [0.99, 0.53, 0.17] : [0.21, 0.72, 0.65]) : null;
      m.points = paths[i];
      // Frame both ends of the move. The viewer draws and picks only m.points.
      m.fitPoints =
        active && delta ? paths[i].concat(paths[i].map((v) => v.map((x, j) => x + delta[j]))) : null;
    });
    if (!viewer) return;
    viewer.act("measure-clear");
    if (operation >= 0) {
      const part = parts[k],
        op = part.ops[operation];
      const { camera, at } = operationLocation(part, op);
      pointer.points = locator(part, { id: op.id, at }).points;
      pointer.cartTint = [1, 0.4, 0.05];
      pointer.cartExcluded = false;
      viewer.act(camera);
    }
    const started = performance.now();
    const slide = animate && !reduce && delta;
    function draw(time) {
      const remaining = slide ? Math.max(0, 1 - (time - started) / 740) ** 3 : 0;
      drawFit(delta, remaining);
      if (remaining) frame = requestAnimationFrame(draw);
    }
    draw(started);
  }
  const threads = new Map();
  const form = $(".ga-ask form"),
    input = form.querySelector("input");
  const current = () => parts[step % n];
  function chatFor(p) {
    if (!threads.has(p.id)) threads.set(p.id, []);
    return threads.get(p.id);
  }
  function thread() {
    const p = current(),
      node = $("[data-thread]"),
      list = chatFor(p);
    $("[data-subject]").textContent = p.name;
    if (options.chat) options.chat.render(node, list);
    else
      node.innerHTML = list
        .map((m) => `<p><b>${m.role === "user" ? "You" : "Workshop"}</b> ${esc(m.content)}</p>`)
        .join("");
    node.scrollTop = node.scrollHeight;
  }
  const assistant = options.chat?.init($("[data-controls]"), () => {
    chatFor(current()).length = 0;
    thread();
  });
  if (assistant)
    $("[data-local]").textContent =
      "The selected piece and current step are included when you ask. Review your prompt before sharing.";
  form.onsubmit = async (e) => {
    e.preventDefault();
    const p = current(),
      question = input.value.trim(),
      chat = chatFor(p);
    if (!question || input.disabled) return;
    stop();
    const facts = {
      id: p.id,
      ...(operation >= 0 ? { selectedOperation: p.ops[operation].id, location: details(p)[operation] } : {}),
      role: p.role,
      material: p.material,
      stock: dims(p.stock),
      allocation: stockText(p),
      stage: step < n ? "Make" : "Assemble",
      ...(p.connections ? { connections: connections(p) } : {}),
      ...(p.advisories ? { review: p.advisories } : {}),
      task: step < n ? prepare(p) : p.cue,
      reveal: reveal(p),
      fittings: fasteners(p),
      operations: details(p),
    };
    if (assistant && !assistant.offline()) {
      await assistant.ask({ chat, input, button: form.querySelector("button"), question, thread, facts });
      return;
    }
    const answers = [...(facts.review || [])];
    if (facts.selectedOperation) answers.push(facts.selectedOperation + " · " + facts.location);
    if (/size|dimension|cut|length|width|thick|stock|board|material|where/i.test(question))
      answers.push(p.material + " · " + facts.stock + ". " + facts.allocation);
    if (/hole|drill|machine|mill|groove|notch|edge|rout/i.test(question))
      if (!facts.selectedOperation)
        answers.push(
          facts.operations.join(". ") ||
            "No machining operations scheduled. Check the hardware template separately.",
        );
    if (/bolt|hardware|fitting|screw|fasten|pull|slide|handle/i.test(question))
      answers.push(facts.fittings.join(". ") || "No assigned fittings. Check the mating piece and joint.");
    if (/fit|assemble|attach|join|mount|install|gap|clearance|reveal|opening/i.test(question))
      answers.push([p.cue, reveal(p)].join(" "));
    if (/make|prep|tool/i.test(question)) answers.push(prepare(p) + " Tools · " + tools(p).join(", "));
    if (!answers.length)
      answers.push("I can look up this piece’s size, cuts, holes, fittings and assembly. " + facts.task);
    chat.push(
      { role: "user", content: question, local: true },
      { role: "assistant", content: answers.join("\n"), local: true },
    );
    input.value = "";
    thread();
  };
  function faceDiagram(p) {
    return [...new Set(p.ops.map((o) => o.face))]
      .map((f) => {
        const [w, h] = p.size.filter((_, i) => i !== "xyz".indexOf(f[0]));
        const reverse = ["x-", "y+", "z-"].includes(f);
        const scale = Math.min(286 / w, 124 / h),
          width = w * scale,
          height = h * scale;
        const shapes = p.ops
          .map((o, i) => {
            if (o.face !== f) return "";
            const x = (reverse ? w - o.uv[0] : o.uv[0]) * scale,
              y = (h - o.uv[1]) * scale;
            const a = o.size[0] * scale,
              b = o.size[1] * scale;
            const shape =
              o.size.length === 1
                ? `<circle cx="${x}" cy="${y}" r="${Math.max(2.6, a / 2)}"/>`
                : `<rect x="${reverse ? x - a : x}" y="${y - b}" width="${a}" height="${b}"/>`;
            return `<g data-op="${i}" class="${i === operation ? "ga-selected-op" : ""}"><title>${i + 1} · ${esc(o.id)}</title>${shape}</g>`;
          })
          .join("");
        return `<figure><figcaption>${esc(face(f))} · zero lower ${reverse ? "right" : "left"}</figcaption>
        <svg width="100%" viewBox="-5 -5 296 ${height + 10}" role="img" aria-label="Outside face, schematic only">
        <g transform="translate(${(286 - width) / 2},0)"><rect width="${width}" height="${height}" stroke="#856746" fill="#f2dfc3"/>
        <g fill="#d37338" stroke="#8f411e">${shapes}</g></g></svg></figure>`;
      })
      .join("");
  }
  function progress() {
    const prefix = "step/" + copy + "/";
    $(".ga-progress").textContent =
      `Step ${position() + 1} of ${2 * n} · ${[...done].filter((s) => String(s).startsWith(prefix)).length} checked · Build ${copy} of ${count}`;
  }
  function focusOperation(i, run = false) {
    const p = current();
    if (!p.ops[i]) return;
    stop();
    motion = null;
    drawing = showStations = false;
    step %= n;
    pose = "piece";
    operation = i;
    if (run)
      locationTimer = setTimeout(() => {
        if (operation + 1 < p.ops.length) focusOperation(operation + 1, true);
        else stop();
      }, 3000);
    refreshStep();
    save();
  }
  function operationControls(p, notes) {
    if (!notes.length) return "";
    const rows = p.ops
      .map(
        (o, i) => `<button type="button" data-op="${i}" aria-pressed="${operation === i}">
      <b>${i + 1} · ${esc(o.id)}</b><br>${esc(notes[i])}</button>`,
      )
      .join("");
    const profiles = notes.slice(p.ops.length);
    return `${
      rows
        ? `<h4>Face operations · ${p.ops.length}</h4>
        <div class="ga-row">
        <button type="button" data-op="${operation - 1}" ${operation <= 0 ? "disabled" : ""}>Previous location</button>
        <button type="button" data-run-locations>${locationTimer ? "Pause locations" : "Play locations"}</button>
        <button type="button" data-op="${operation + 1}" ${operation + 1 >= p.ops.length ? "disabled" : ""}>Next location</button></div>
        ${faceDiagram(p)}<small>Outside view from stock minimum. Select a mark or a row. Use the full-size template for transfer.</small>
        <div class="ga-op-rows">${rows}</div>`
        : ""
    }
        ${profiles.length ? `<h4>Edge profiles</h4><ul>${profiles.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}`;
  }
  function paperTemplate(p, file) {
    const faces = file.faces || [];
    const tiled = faces.some((f) => f.columns * f.rows > 1);
    const pages = faces.map((f) => {
      const last = f.first_page + f.columns * f.rows - 1;
      const range = last === f.first_page ? `Page ${last}` : `Pages ${f.first_page}–${last}`;
      const grid = `${f.columns} × ${f.rows}`;
      const zero = f.reverse_u ? "lower right" : "lower left";
      return `<div>${esc(range)} · ${esc(face(f.face))} · ${esc(grid)} · zero at ${zero}</div>`;
    });
    return `<div class="ga-row"><button type="button" data-piece-pdf>Full-size template · ${file.pages} ${file.pages === 1 ? "page" : "pages"} (${esc(templates.paper)})</button></div>
      <small>Downloads a 1:1 PDF. Print at Actual size (100%). Both scale bars must measure 100 mm.</small>
      <details data-transfer><summary>How to print and transfer</summary>
        ${pages.join("")}
        <p>Turn off Fit to page and mirroring. Print one test sheet and measure both bars before continuing.</p>
        ${tiled ? `<p>Use the column and row labels. Join only tiles for the same face. Align both crosses in the ${esc(file.overlap_mm)} mm overlap, tape the seam and count each mark once.</p>` : ""}
        <p>Keep the printed side facing you. Match the face and zero corner to the stock and check a known distance before marking.</p>
        ${p.ops.some((op) => op.kind === "pocket-hole") ? "<p>Pocket-hole marks locate the jig. Check its angle and stop on scrap.</p>" : ""}
      </details>`;
  }
  function refreshStep(animate = false) {
    $("[data-jump]").value = String(stages.filter((s) => order.indexOf(s.i) <= position()).at(-1).i);
    redrawStock();
    const p = current(),
      fittingStep = step >= n;
    $("[data-bench-part]").textContent = p.name;
    $("[data-bench-hint]").textContent =
      motion && motion.mode !== "fit" ? "Drag to orbit · Scroll to zoom" : "Select a piece · Drag to orbit";
    const patterns = templates?.faces?.filter((r) => r.piece === p.id) || [];
    const mounts = [...p.hardware, ...related(p)];
    $("[data-stations]").disabled = !p.hardware.length || pose === "mark";
    $("[data-stations]").setAttribute("aria-pressed", String(showStations && !$("[data-stations]").disabled));
    const machine = details(p);
    const op = p.ops[operation],
      info = $("[data-operation-info]");
    info.hidden = !op || !!motion;
    info.textContent = op
      ? `${operation + 1} / ${p.ops.length} · ${op.id} · ${machine[operation]}. Amber marks the ${op.size.length === 1 ? "reference center" : "center of the outlined area"}. ${op.kind === "pocket-hole" ? "Verify jig angle and stop collar on scrap. " : ""}Layout only. Confirm setup and sequence.`
      : "";
    const pieceFile = templates?.pieces?.[p.id];
    $("[data-piece]").value = String(step % n);
    $("[data-scrub]").value = String(position());
    $("[data-prev]").disabled = position() === 0;
    $("[data-next]").disabled = position() === 2 * n - 1;
    all("[data-stage]").forEach((el) =>
      el.setAttribute("aria-pressed", String(Number(el.dataset.stage) === Number(fittingStep))),
    );
    all("[data-pose]").forEach((el) => el.setAttribute("aria-pressed", String(el.dataset.pose === pose)));
    $("[data-facts]").innerHTML = `<h3>${fittingStep ? "Fit" : "Make"} · ${esc(p.name)}</h3>
      <small>${esc(p.id)} · ${esc(p.group)}</small><div class="ga-size">${esc(dims(p.stock))}</div>
      <div>${esc(p.material)} · ${esc(stockText(p))}</div>
      ${pose !== "mark" && showStations && p.hardware.length ? `<small>Amber markers show this part’s scheduled stations. Check hole patterns against real fittings.</small>` : ""}
      <p>${esc(fittingStep ? p.cue : prepare(p))}</p>
      ${p.connections ? `<h4>Screw joints</h4>${connections(p).map((s) => `<div>${esc(s)}</div>`).join("")}
        <small>Check actual seating, pilot sizes and clearance. ${p.connections.some(j => !j.priced) ? "Some screw prices are missing." : ""}</small>` : ""}
      ${(p.advisories || []).map((message) => `<p class="ga-advisory"><strong>Review</strong> · ${esc(message)}</p>`).join("")}
      ${p.gaps ? `<p><strong>${esc(reveal(p))}</strong></p>` : ""}
      <div class="ga-confirm">${check("step/" + copy + "/" + step, fittingStep ? "Dry fit and clearances checked" : "Stock and face layout checked")}</div>
      <h4>Tools</h4>${esc(tools(p).join(" · "))}
      ${pieceFile?.pdf ? paperTemplate(p, pieceFile) : ""}
      ${operationControls(p, machine)}
      ${patterns.length ? "<h4>Combined template index</h4>" : ""}
      ${patterns.map((r) => `<div>${esc(r.pattern + " · " + face(r.face) + " · pages " + [...new Set(r.pages)].join(", "))}</div>`).join("")}
      ${templates && !pieceFile?.pdf && p.ops.length ? `<code>cad templates ${esc(data.name)} --piece ${esc(p.id)} --paper ${esc(templates.paper)}</code>` : ""}
      ${
        mounts.length
          ? `<h4>Fittings and fasteners</h4>${fasteners(p)
              .map((s) => `<div>${esc(s)}</div>`)
              .join("")}
      <details><summary>Assembly stations · XYZ</summary><small>Check actual fitting patterns. Stations are reference locations.</small>
        ${mounts.map((h) => `<div>${esc(h.id)} · ${esc(dims(h.at))}</div>`).join("")}</details>`
          : ""
      }`;
    progress();
    thread();
    const delta = pose === "stage" && fittingStep ? approach(parts, step % n) : null;
    if (pose === "mark" || (motion && motion.mode !== "fit")) cancelAnimationFrame(frame);
    else renderScene(animate, delta);
    player.show(motion, p, stockLayout(positions.get(p.id), p), delta, animateTools);
    if (drawing) redrawStock();
  }
  function startMotion(mode, choice, run = !reduce, k = step % n) {
    const entries = drillOps(current());
    const index =
      choice ??
      (mode === "drill"
        ? Math.max(
            0,
            entries.findIndex((d) => d.i === operation),
          )
        : 0);
    drawing = showStations = false;
    go(k + (mode === "fit" ? n : 0), "stage", false, !!tour, { mode, index });
    if (run) {
      if (player.animated) player.play();
      else if (tour)
        dwell = setTimeout(() => {
          if (!root.isConnected || document.hidden) stop();
          else player.advance();
        }, 2400 / speed());
    }
  }
  function go(i, mode = "stage", animate = true, keep = false, nextMotion = null) {
    if (!keep) stop();
    if (operation >= 0) {
      operation = -1;
      viewer.act("iso");
    }
    motion = nextMotion;
    if (motion?.mode === "drill") operation = drillOps(parts[i % n])[motion.index].i;
    if (step % n !== i % n) input.value = "";
    step = Math.max(0, Math.min(2 * n - 1, i));
    if (pose === "mark" && (mode !== "mark" || step >= n)) drawing = false;
    pose = mode === "mark" && step >= n ? "stage" : mode;
    showPage(0);
    refreshStep(animate);
    save();
  }
  viewer = view(canvas, bodies, "wood", true, {
    units,
    fitMotion: true,
    onSelect: (info) => {
      if (!info || bodies[info.index] === pointer) return;
      const k = statuses[info.index];
      if (k !== undefined) go((step >= n ? n : 0) + k, pose === "whole" ? "whole" : "piece", false);
    },
  });
  function play() {
    if (position() === 2 * n - 1) {
      stop();
      return;
    }
    playTimer = setTimeout(() => {
      go(order[position() + 1], "stage", true, true);
      play();
    }, 3300 / speed());
  }

  function refreshLists() {
    $("[data-list]").innerHTML = shopping();
    $("[data-maps]").innerHTML = layouts();
    $("[data-cut-list]").innerHTML = cutList(true);
    $("[data-linked-cuts]").innerHTML = boards.length ? cutList(true) : "";
    $("[data-total]").textContent = `${n} per build · ${n * count} total`;
    $(".ga-pieces").innerHTML = parts
      .map(
        (p, i) => `<button type="button" data-part="${i}"><strong>${i + 1}. ${esc(p.name)}</strong>
      <small>${esc(p.id)} · ${esc(p.material)} · ${esc(dims(p.stock))}</small><small>${esc(stockText(p))}</small></button>`,
      )
      .join("");
    $("[data-copy]").innerHTML = Array.from(
      { length: count },
      (_, i) => `<option value="${i + 1}">${i + 1} of ${count}</option>`,
    ).join("");
    $("[data-copy]").value = String(copy);
    progress();
  }
  function download(filename, blob) {
    const href = URL.createObjectURL(blob),
      a = document.createElement("a");
    a.href = href;
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(href), 30000);
  }
  let blankView,
    blankBodies = [];
  function toggleBlanks() {
    const pane = $("[data-blank-pane]");
    pane.hidden = !pane.hidden;
    $("[data-blanks]").setAttribute("aria-pressed", String(!pane.hidden));
    $("[data-maps]").hidden = !pane.hidden;
    if (pane.hidden || blankView) return;
    // shop.csv X and Y start at the untrimmed top left. Only the stock row
    // spacing is diagrammatic. Cross sections and cut sizes come from the job.
    let row = 0;
    for (const b of boards) {
      let width = Number(b.y_mm);
      for (const c of b.cuts) {
        const piece = byId(c.id);
        if (!piece) continue;
        const x = +c.x_mm,
          y = row + Number(c.y_mm),
          w = +c.x_span_mm,
          d = Number(c.y_span_mm) || piece.stock[1],
          t = piece.stock[2];
        width = Math.max(width, d);
        const points = [0, t].flatMap((z) => [
          [x, -y - d, z],
          [x + w, -y - d, z],
          [x + w, -y, z],
          [x, -y, z],
        ]);
        blankBodies.push({
          id: c.id,
          role: "wood",
          points,
          faces: [
            [2, 1, 0],
            [0, 3, 2],
            [4, 5, 6],
            [6, 7, 4],
            [0, 1, 5],
            [5, 4, 0],
            [1, 2, 6],
            [6, 5, 1],
            [2, 3, 7],
            [7, 6, 2],
            [3, 0, 4],
            [4, 7, 3],
          ],
          color: Number(c.slot) % 2 ? [0.72, 0.85, 0.8] : [0.49, 0.73, 0.69],
        });
      }
      row += width + Math.max(width * 0.05, 40);
    }
    blankView = view(pane.querySelector("canvas"), blankBodies, "wood", true, {
      units,
      onSelect(info) {
        if (info && index.has(info.id)) go(index.get(info.id), "piece");
      },
    });
  }
  function highlight(ids) {
    all("[data-maps] [data-segment],[data-maps] [data-part],[data-linked-cuts] [data-group]").forEach(
      (el) => {
        const keys = (el.dataset.group ?? el.dataset.segment ?? el.dataset.part).split(" ");
        el.classList.toggle(
          "ga-hover",
          keys.some((k) => ids.includes(k)),
        );
      },
    );
    if (blankView && !$("[data-blank-pane]").hidden) {
      for (const b of blankBodies)
        b.cartTint = ids.includes(String(index.get(b.id))) ? [1, 0.64, 0.16] : null;
      blankView.updatePose();
    }
  }
  const mark = (e) => {
    const group = e.target.closest("[data-group]")?.dataset.group;
    const id = e.target.closest("[data-part],[data-segment]");
    const ids = (group ?? id?.dataset.part ?? id?.dataset.segment ?? "").split(" ");
    highlight(ids);
  };
  for (const name of ["pointerover", "focusin"]) $("[data-panel='2']").addEventListener(name, mark);
  $("[data-panel='2']").onpointerleave = () => highlight([]);
  root.addEventListener("click", async (e) => {
    const location = e.target.closest("[data-op]");
    if (location) return focusOperation(+location.dataset.op);
    const segment = e.target.closest("[data-segment]");
    if (segment && parts[+segment.dataset.segment]) {
      go(+segment.dataset.segment, segment.closest("[data-mark-view]") ? "mark" : "piece");
      return;
    }
    const button = e.target.closest("button");
    if (!button || !root.contains(button)) return;
    const d = button.dataset;
    if ("movie" in d) return playBuild();
    if ("bench" in d) {
      drawing = false;
      benchEnabled = true;
      go(step % n, "bench", false);
      return;
    }
    if ("diagram" in d) {
      stop();
      benchEnabled = !benchEnabled;
      refreshStep();
      return;
    }
    if ("motionPlay" in d) endTour();
    if ("motion" in d) {
      endTour();
      if (motion?.mode === d.motion) go(step, "stage", false);
      else startMotion(d.motion);
      return;
    }
    if ("blanks" in d) toggleBlanks();
    if ("runLocations" in d) {
      if (locationTimer) stop();
      else focusOperation(operation < 0 || operation === current().ops.length - 1 ? 0 : operation, true);
      return;
    }
    if ("drawing" in d) {
      stop();
      drawing = !drawing;
      redrawStock();
    }
    if ("stepFile" in d) {
      try {
        await options.stepFile();
      } catch (err) {
        button.textContent = err.message;
      }
    }
    if ("page" in d) showPage(+d.page);
    if ("part" in d) go(+d.part, "piece");
    if ("edit" in d) options.edit?.(current().id);
    if ("pose" in d) {
      drawing = false;
      if (d.pose === "mark") go(step % n, pose === "mark" ? "stage" : "mark", false);
      else go(step, d.pose);
    }
    if ("stations" in d) {
      showStations = !showStations;
      go(step, pose, false);
    }
    if ("stage" in d) go((step % n) + n * Number(d.stage));
    if ("prev" in d) go(order[position() - 1]);
    if ("next" in d) go(order[position() + 1]);
    if ("reset" in d) sceneShown() ? world.reset() : pose === "mark" ? marking.reset() : viewer.act("reset");
    if ("play" in d) {
      if (playTimer) stop();
      else {
        go(step === 2 * n - 1 ? 0 : step, "stage");
        button.textContent = "Pause steps";
        play();
      }
    }
    if ("pdf" in d || "piecePdf" in d) {
      const piece = "piecePdf" in d ? current() : null;
      const file = piece ? templates.pieces[piece.id] : templates;
      download(
        data.name + (piece ? "-" + piece.id : "") + "-templates.pdf",
        new Blob([Uint8Array.from(atob(file.pdf), (c) => c.charCodeAt(0))], { type: "application/pdf" }),
      );
    }
    if ("txt" in d)
      download(data.name + "-buy.txt", new Blob([shoppingText()], { type: "text/plain;charset=utf-8" }));
    if ("clipboard" in d) {
      try {
        await navigator.clipboard.writeText(shoppingText());
        $("[data-notice]").textContent = "List copied.";
      } catch {
        $("[data-notice]").textContent = "Clipboard unavailable. Use Save shopping list.";
      }
    }
    if ("print" in d || "guidePrint" in d) {
      const quick = "guidePrint" in d;
      if (quick) $(".ga-paper-copy").innerHTML = printGuide();
      root.classList.toggle("ga-print-guide", quick);
      document.body.classList.add("ga-print");
      try {
        window.print();
      } finally {
        document.body.classList.remove("ga-print");
        root.classList.remove("ga-print-guide");
        $(".ga-paper-copy").replaceChildren();
      }
    }
  });
  root.addEventListener("change", (e) => {
    const el = e.target,
      d = el.dataset;
    if ("toolMotion" in d) {
      animateTools = el.checked;
      if (motion && motion.mode !== "fit") {
        // Switching views during a tour must not leave a second advance pending.
        clearTimeout(dwell);
        startMotion(motion.mode, motion.index, !!tour || !reduce);
      }
    }
    if ("check" in d) {
      if (el.checked) done.add(d.check);
      else done.delete(d.check);
      progress();
    }
    if ("piece" in d) go(+el.value + (step >= n ? n : 0), pose === "stage" ? "piece" : pose, false);
    if ("qty" in d || "pack" in d) {
      if (!el.value || !el.validity.valid) {
        el.value = "qty" in d ? count : packs[d.pack];
        return;
      }
      if ("qty" in d) {
        count = Number(el.value);
        copy = Math.min(count, copy);
        refreshStep();
      } else packs[d.pack] = Number(el.value);
      refreshLists();
      if ("pack" in d) $('[data-pack="' + d.pack + '"]')?.focus();
    }
    if ("copy" in d) {
      copy = Number(el.value);
      refreshStep();
    }
    save();
  });
  $("[data-scrub]").oninput = (e) => go(order[+e.target.value], "stage", false);
  $("[data-motion-time]").addEventListener("input", endTour);
  canvas.addEventListener("pointerdown", stop);
  input.addEventListener("focus", stop);
  const visibility = new IntersectionObserver((entries) => {
    if (
      entries.some(
        (e) =>
          !e.isIntersecting &&
          e.target ===
            (sceneShown()
              ? panel
              : pose === "mark"
                ? $("[data-mark-view]")
                : motion && motion.mode !== "fit"
                  ? $("[data-process-view]")
                  : canvas),
      ) &&
      !drawing
    )
      stop();
  });
  visibility.observe(canvas);
  visibility.observe($("[data-mark-view]"));
  visibility.observe($("[data-process-view]"));
  visibility.observe(panel);
  if (index.has(options.selected)) step = index.get(options.selected);
  refreshLists();
  showPage(0);
  refreshStep();
  return {
    setUnits(v) {
      units = v;
      viewer.act("units", v);
      refreshLists();
      refreshStep();
    },
    dispose() {
      stop();
      disposed = true;
      world?.dispose();
      cancelAnimationFrame(frame);
      visibility.disconnect();
      blankView?.dispose();
      viewer.dispose();
    },
  };
}

function renderStockScene(layout, mark, drawing, angle, tilt, unit, dim, esc, index, label) {
  // Orthographic projection in mm. Only the annotation glyphs are screen-sized.
  // Positive stock Y runs towards the operator. The top face is Z = 0.
  const { width, depth, thickness, cells, target } = layout;
  const c = drawing ? 1 : Math.cos(angle),
    s = drawing ? 0 : Math.sin(angle);
  const rise = drawing ? 1 : Math.sin(tilt),
    side = drawing ? 0 : Math.cos(tilt);
  const dx = width * c + depth * s,
    dy = (width * s + depth * c) * rise + thickness * side;
  // Reserve gutters for dimension leaders, the reel and pencil at the stock edges.
  const scale = Math.min((layout.sheet ? 498 : 574) / dx, 320 / dy);
  const height = Math.max(254, dy * scale + 158);
  const margin = (720 - dx * scale) / 2 + (layout.sheet ? 56 : 0);
  const left = margin + scale * depth * s,
    top = (height - dy * scale) / 2 + 34;
  const project = ([x, y, z = 0]) => [
    left + scale * (x * c - y * s),
    top + scale * ((x * s + y * c) * rise - z * side),
  ];
  const poly = (points, fill) =>
    `<polygon points="${points.map(project).join(" ")}" fill="${fill}" stroke="#604422" stroke-width="1"/>`;
  const apron = (a, b, color) => poly([a, b, [...b, -thickness], [...a, -thickness]], color);
  const near = [0, depth],
    far = [width, depth],
    end = [width, 0];
  const sides = drawing ? "" : apron(near, far, "#bc9064") + apron(far, end, "#9b734f");
  const slots = cells
    .map((cell) => {
      const { x, y, w, h, cut } = cell;
      const id = index.get(cut.id);
      const [cx, cy] = project([x + w / 2, y + h / 2]);
      const focus = cell === target;
      const title = `${cut.slot} · ${label(cut)} · ${dim(w)} × ${dim(h)}`;
      const size = Math.min(w, h) * scale * rise;
      const showSize = drawing && h * scale > 66 && w * scale > 112;
      return `<g ${id === undefined ? "" : `data-segment="${id}"`}><title>${esc(title)}</title>
      ${poly(
        [
          [x, y],
          [x + w, y],
          [x + w, y + h],
          [x, y + h],
        ],
        focus ? "#ffd493" : "#bfded6",
      )}
      ${size > 16 ? `<text x="${cx}" y="${cy + (showSize ? -13 : 5)}">${esc(cut.slot)}</text>` : ""}
      ${
        showSize
          ? `<text x="${cx}" y="${cy + 6}" font-size="14">X · ${dim(w)}</text>
        <text x="${cx}" y="${cy + 23}" font-size="14">Y · ${dim(h)}</text>`
          : ""
      }</g>`;
    })
    .join("");
  const origin = project([0, 0]);
  const { from, to, tape } = markPosition(mark, 1);
  const xAxis = mark.axis === "X";
  const [vx, vy] = project(xAxis ? [1, 0] : [0, 1]).map((v, i) => v - origin[i]);
  const perMM = Math.hypot(vx, vy);
  const ux = vx / perMM,
    uy = vy / perMM;
  // Local x is distance along the tape and local y is outward from the stock.
  const nx = xAxis ? uy : -uy,
    ny = xAxis ? -ux : ux;
  const pose = `matrix(${ux} ${uy} ${nx} ${ny} ${origin.join(" ")})`;
  const [tx, ty] = project(tape);
  const lx = xAxis ? Math.max(76, Math.min(644, tx)) : margin - 90,
    ly = xAxis ? ty - 90 : ty - 36;
  const stride = (
    unit === "mm" ? [1, 5, 10, 50, 100, 500, 1000] : [1 / 16, 1 / 4, 1, 6, 12, 24, 48].map((v) => v * 25.4)
  ).find((mm) => mm * perMM >= 5);
  const ticks = [];
  if (stride)
    for (let i = 0; i * stride < mark.offset; i++) {
      const major = unit === "mm" ? 5 : stride < 25.4 ? 4 : stride < 304.8 ? Math.round(304.8 / stride) : 1;
      ticks.push(`M${i * stride * perMM} 6v${i % major === 0 ? 10 : 5}`);
    }
  const line = (a, b, style) => `<line x1="${a[0]}" y1="${a[1]}" x2="${b[0]}" y2="${b[1]}" ${style}/>`;
  const graphics = `<svg class="ga-stock-scene" viewBox="0 0 720 ${height}" role="img"
    aria-label="${drawing ? "Stock drawing" : "Stock marking"} · ${mark.edge} edge · ${mark.axis} ${dim(mark.offset)}">
    ${sides}${poly([[0, 0], end, far, near], "#f1e3cd")}${slots}
    <g pointer-events="none">
      ${line(project(from), project(to), 'stroke="#a64c19" stroke-dasharray="5 4" stroke-width="2"')}
      ${line([tx, ty], project(from), 'stroke="#714223" stroke-dasharray="3 4" stroke-width="1.5"')}
      ${line([tx, ty], [lx, ly], 'stroke="#714223" stroke-width="1.5"')}
      <g transform="${pose}">
        ${
          drawing
            ? `<path d="M0 0V16H${mark.offset * perMM}V0" fill="none" stroke="#9e4018" stroke-width="2"/>`
            : `<svg data-tape x="0" y="0" width="0" height="24" overflow="hidden">
          <rect y="5" width="${mark.offset * perMM}" height="14" fill="#ffce51" stroke="#9e6817"/>
          <path d="${ticks.join("")}" stroke="#694312"/></svg>
          <g data-reel><rect x="-4" y="-1" width="29" height="23" rx="6" fill="#143f41"/>
          <circle cx="10" cy="10" r="6" fill="#ffce51"/></g>`
        }
      </g>
      <circle cx="${origin[0]}" cy="${origin[1]}" r="4" fill="#143f41"/>
      <g transform="translate(${lx} ${ly})"><rect x="-73" y="-15" width="146" height="30" rx="7" fill="#143f41"/>
        <text y="5" font-size="15" fill="white">${mark.axis} · ${dim(mark.offset)}</text></g>
      ${line(project(from), project(to), 'data-stroke stroke="#a93911" stroke-width="3.5" stroke-linecap="round"')}
      ${
        drawing
          ? ""
          : `<g data-pencil><path d="M0 0L-6 -16H6Z" fill="#ffe1ac" stroke="#653820"/>
        <path d="M0 0L-2 -6H2Z" fill="#1c3434"/>
        <rect x="-6" y="-64" width="12" height="48" fill="#ee8726" stroke="#854514"/>
        <rect x="-5" y="-62" width="3" height="44" fill="#ffd87e"/>
        <rect x="-6" y="-73" width="12" height="10" fill="#c94e43" rx="2"/>
        <rect x="-6" y="-66" width="12" height="6" fill="#627678"/></g>`
      }
    </g></svg>`;
  return { graphics, project, perMM };
}

function markingGuide(root, { dim, esc, index, label, reduce }) {
  const $ = (sel) => root.querySelector(sel);
  const play = $("[data-play-marks]");
  const motion = $("[data-mark-motion]");
  motion.checked = !reduce;
  const grid = $("[data-mark-choices]");
  const diagram = $("[data-mark-diagram]");
  const duration = 2600;
  let layout,
    drawing,
    unit,
    active = 0,
    elapsed = 0,
    frame = 0,
    started = 0;
  let angle = 0.29,
    tilt = 0.92,
    drag = null,
    scene;
  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    play.textContent = elapsed >= duration ? "Replay marks" : elapsed > 0 ? "Resume marks" : "Play marks";
  }
  function trace(progress) {
    if (drawing) return;
    const mark = layout.marks[active];
    const { tape, tip, ready } = markPosition(mark, progress);
    const distance = Math.max(...tape) * scene.perMM;
    $("[data-tape]").setAttribute("width", distance);
    $("[data-reel]").setAttribute("transform", `translate(${distance} 0)`);
    const [x, y] = scene.project(tip);
    const stroke = $("[data-stroke]");
    stroke.setAttribute("x2", x);
    stroke.setAttribute("y2", y);
    stroke.style.display = ready ? "" : "none";
    const pencil = $("[data-pencil]");
    pencil.style.display = ready ? "" : "none";
    pencil.setAttribute("transform", `translate(${x} ${y}) rotate(29)`);
  }
  function draw() {
    const mark = layout.marks[active];
    scene = renderStockScene(layout, mark, drawing, angle, tilt, unit, dim, esc, index, label);
    diagram.innerHTML = scene.graphics;
    trace(motion.checked && elapsed ? elapsed / duration : 1);
    for (const button of grid.children)
      button.setAttribute("aria-pressed", String(+button.dataset.markEdge === active));
    $("[data-mark-status]").textContent =
      `${active + 1} / ${layout.marks.length} · ${mark.edge} edge · ${mark.axis} ${dim(mark.offset)}`;
  }
  function tick(now) {
    elapsed = Math.max(0, now - started);
    if (elapsed >= duration) {
      if (active === layout.marks.length - 1) {
        elapsed = duration;
        trace(1);
        pause();
        return;
      }
      active++;
      started = now;
      elapsed = 0;
      draw();
    }
    if (motion.checked) trace(elapsed / duration);
    frame = requestAnimationFrame(tick);
  }
  play.onclick = () => {
    if (frame) return pause();
    if (elapsed >= duration) {
      active = 0;
      elapsed = 0;
      draw();
    }
    started = performance.now() - elapsed;
    play.textContent = "Pause marks";
    frame = requestAnimationFrame(tick);
  };
  motion.onchange = () => trace(motion.checked && elapsed ? elapsed / duration : 1);
  grid.onclick = (e) => {
    const button = e.target.closest("[data-mark-edge]");
    if (!button) return;
    elapsed = 0;
    pause();
    active = Number(button.dataset.markEdge);
    draw();
  };
  diagram.onpointerdown = (e) => {
    if (drawing || e.button !== 0) return;
    drag = { x: e.clientX, y: e.clientY, angle, tilt };
  };
  diagram.onpointermove = (e) => {
    if (!drag || !e.buttons) return;
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    if (!diagram.hasPointerCapture(e.pointerId)) {
      if (Math.hypot(dx, dy) < 5) return;
      diagram.setPointerCapture(e.pointerId);
    }
    angle = Math.max(0, Math.min(1.15, drag.angle + dx * 0.006));
    tilt = Math.max(0.35, Math.min(1.45, drag.tilt - dy * 0.006));
    draw();
  };
  diagram.onpointerup = diagram.onpointercancel = () => {
    drag = null;
  };
  return {
    pause,
    reset() {
      angle = 0.29;
      tilt = 0.92;
      draw();
    },
    show(next, flat, units, kerf, piece) {
      if (next?.target.cut !== layout?.target.cut) {
        active = elapsed = 0;
        angle = 0.29;
        tilt = 0.92;
      }
      pause();
      layout = next;
      root.hidden = !layout;
      if (!layout) return;
      drawing = flat;
      unit = units;
      const { board, width, depth, target, sheet, marks } = layout;
      play.hidden = flat;
      motion.parentElement.hidden = flat;
      diagram.classList.toggle("ga-orbit", !flat);
      $("[data-mark-title]").textContent =
        `${board.stock} · ${dim(width)} × ${dim(depth)} · Slot ${target.cut.slot}${target.cut.rotated_90 === "yes" ? " · rotated 90°" : ""}`;
      $("[data-mark-origin]").textContent =
        `${sheet ? "X right, Y down from the untrimmed top left" : "X from the untrimmed left end"}. ${kerf == null ? "Kerf unspecified." : `Kerf ${dim(kerf)} already allowed in spacing.`}`;
      $("[data-mark-note]").textContent =
        `${piece.hold ? "Check the opening before final sizing. " : ""}${flat ? "" : "Drag to rotate. "}Lines show blank edges only. Confirm grain and saw setup separately.`;
      grid.innerHTML = marks
        .map((m, i) => `<button type="button" data-mark-edge="${i}">${m.edge} · ${dim(m.offset)}</button>`)
        .join("");
      draw();
    },
  };
}
