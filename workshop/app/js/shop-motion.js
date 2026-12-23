// Stock and machining playback is illustrative. Only the planner supplies passes.
// Board packing uses a unit-height sentinel. Resolve its real width at the boundary.
export function cutPasses(layout) {
  if (!layout) return [];
  const { board, depth, width, target, sheet } = layout;
  const passes = (board.passes || []).map((p, i) => ({ ...p, i, h: sheet ? p.h : depth }));
  if (
    passes.some(
      ({ x, y, w, h, axis }) =>
        !["X", "Y"].includes(axis) ||
        ![x, y, w, h].every(Number.isFinite) ||
        x < 0 ||
        y < 0 ||
        w <= 0 ||
        h <= 0 ||
        x + w > width + 1e-5 ||
        y + h > depth + 1e-5,
    )
  )
    return [];
  return passes.filter((p) => p.id === target.cut.id);
}

export function drillOps(piece) {
  return piece.ops.flatMap((op, i) => {
    const normal = "xyz".indexOf(op.face[0]);
    const thickness = piece.size[normal];
    if (op.size.length !== 1 || !(op.size[0] > 0) || !(op.depth > 0 && op.depth <= thickness + 1e-6))
      return [];
    return [{ i, op, thickness, jig: op.kind === "pocket-hole" }];
  });
}

// Sweep a closed blank toward its checked pose. Test against the earlier blanks,
// allowing touching faces. A captured panel may have no simple straight approach.
// This is conservative for joinery and does not assess fittings, tooling or hands.
export function approach(parts, k) {
  const piece = parts[k];
  const travel = Math.max(...piece.size) * 0.38;
  const axes = [
    [2, 1],
    [1, -1],
    [0, 1],
    [0, -1],
    [1, 1],
    [2, -1],
  ];
  if (piece.role.startsWith("drawer")) axes.unshift(axes.splice(1, 1)[0]);
  for (const [axis, sign] of axes) {
    const delta = [0, 0, 0];
    delta[axis] = travel * sign;
    const blocked = parts
      .slice(0, k)
      .some((prev) =>
        piece.origin.every(
          (x, j) =>
            Math.min(x, x + delta[j]) < prev.origin[j] + prev.size[j] - 1e-6 &&
            Math.max(x, x + delta[j]) + piece.size[j] > prev.origin[j] + 1e-6,
        ),
      );
    if (!blocked) return delta;
  }
  return null;
}

export function drillTravel(item, t) {
  if (item.jig) return null;
  const { depth } = item.op;
  const gap = Math.min(depth, item.thickness * 0.24);
  const tip =
    t < 0.2
      ? -gap * (1 - t / 0.2)
      : t < 0.65
        ? (depth * (t - 0.2)) / 0.45
        : t < 0.76
          ? depth
          : depth - (depth + gap) * ((t - 0.76) / 0.24);
  return { tip, bored: t >= 0.65 ? depth : Math.max(0, tip) };
}

function cutDiagram(host, layout, pass, dim) {
  const { width, depth, cells, target } = layout;
  const { x, y, w, h, axis, i } = pass;
  const vertical = axis === "Y";
  const span = vertical ? h : w,
    loss = vertical ? w : h,
    offset = vertical ? x : y,
    start = vertical ? y : x;
  const scale = Math.min(586 / width, 176 / depth);
  const left = (660 - width * scale) / 2,
    top = 138 - (depth * scale) / 2;
  const rect = (box, fill, extra = "") =>
    `<rect x="${left + box.x * scale}" y="${top + box.y * scale}" width="${box.w * scale}" height="${(box.h ?? depth) * scale}" fill="${fill}" ${extra}/>`;
  const slots = cells
    .map((c) => rect(c, c === target ? "#ffce81" : "#b5d8cd", 'stroke="#597f74" stroke-width=".8"'))
    .join("");
  const previous = layout.board.passes
    .slice(0, i)
    .map((p) => rect(p, "#254a45"))
    .join("");
  const tx = left + (x + (vertical ? w / 2 : 0)) * scale,
    ty = top + (y + (vertical ? 0 : h / 2)) * scale;
  const teeth = Array.from(
    { length: 18 },
    (_, i) => `<path d="M-4 -26L5 -31L3 -25" transform="rotate(${i * 20})"/>`,
  ).join("");
  host.innerHTML = `<svg class="ga-motion-scene" viewBox="0 0 660 390" role="img" aria-label="Stock overview and enlarged saw pass">
 <text x="24" y="29">Stock · top view</text><text x="636" y="29" text-anchor="end">${vertical ? "X" : "Y"} ${dim(offset)} · near edge</text>
 <g>${rect({ x: 0, y: 0, w: width, h: depth }, "#f4e5ce", 'stroke="#88653d"')}${slots}${previous}
 <g transform="translate(${tx} ${ty}) rotate(${vertical ? 90 : 0})">
 <path d="M0 0H${span * scale}" stroke="#b44013" stroke-width="3" stroke-dasharray="4 3"/>
 <rect data-kerf height="${loss * scale}" y="${(-loss * scale) / 2}" width="0" fill="#293f40"/>
 <circle data-blade-at r="6" fill="#c94e12" stroke="white" stroke-width="2"/></g></g>
 <path d="M22 247H638" stroke="#acc7c3"/>
 <text x="24" y="274">${axis} pass · ${dim(span)}</text><text x="636" y="274" text-anchor="end">Strip · ${dim(loss)}</text>
 <path d="M52 337H608V353H52Z" fill="#d6a971" stroke="#885a2d"/>
 <path data-slit d="M52 341H608" stroke="#314646" stroke-width="8" pathLength="1" stroke-dasharray="1"/>
 <g data-saw><g fill="#6d838b" stroke="#304e55">${teeth}<circle r="26" fill="#cddee2"/>
 <path d="M-21 0H21M0 -21V21" stroke="#87a2a9" stroke-width="4"/><circle r="9" fill="#ed862e"/><circle r="4" fill="#29474b"/></g></g>
 <text x="52" y="378">${dim(start)}</text><text x="608" y="378" text-anchor="end">${dim(start + span)}</text></svg>`;
  const saw = host.querySelector("[data-saw]"),
    tip = host.querySelector("[data-blade-at]"),
    kerf = host.querySelector("[data-kerf]"),
    slit = host.querySelector("[data-slit]");
  return (t) => {
    saw.setAttribute("transform", `translate(${52 + 556 * t} 320) rotate(${t * 740})`);
    tip.setAttribute("cx", span * scale * t);
    kerf.setAttribute("width", span * scale * t);
    slit.setAttribute("stroke-dashoffset", 1 - t);
    return `${dim(span * t)} / ${dim(span)}`;
  };
}

function drillDiagram(host, piece, item, dim, face) {
  const { op, thickness, jig } = item;
  const [w, h] = piece.size.filter((_, i) => i !== "xyz".indexOf(op.face[0]));
  const reverse = ["x-", "y+", "z-"].includes(op.face);
  const scale = Math.min(276 / w, 238 / h),
    left = 174 - (w * scale) / 2,
    top = 180 - (h * scale) / 2;
  const point = (o) => [left + (reverse ? w - o.uv[0] : o.uv[0]) * scale, top + (h - o.uv[1]) * scale];
  const [x, y] = point(op),
    zeroX = reverse ? left + w * scale : left;
  const peers = piece.ops
    .filter((o) => o.face === op.face && o.size.length === 1)
    .map((o) => {
      const [cx, cy] = point(o);
      return `<circle cx="${cx}" cy="${cy}" r="${Math.max(2, (o.size[0] * scale) / 2)}" fill="${o === op ? "#c45515" : "#996a40"}"/>`;
    })
    .join("");
  const dia = op.size[0],
    sideScale = Math.min(154 / thickness, 118 / dia);
  const d = dia * sideScale,
    depth = op.depth * sideScale,
    thick = thickness * sideScale;
  const jigView = `<path d="M432 118h128v109H432z" fill="#a3c5bc" stroke="#174038" stroke-width="2"/>
 <circle cx="496" cy="172" r="35" fill="#f6fbfd" stroke="#57776e" stroke-width="12"/>
 <path d="M445 172H547M496 122V222" stroke="#b85821" stroke-width="2" stroke-dasharray="4 5"/>
 <circle cx="496" cy="172" r="6" fill="#b85821"/>
 <text x="496" y="270">Jig reference only</text><text x="496" y="298">Angle unspecified</text>`;
  const section = `<rect x="385" y="166" width="226" height="${thick}" fill="#eec790" stroke="#895c35"/>
 <rect x="${498 - d / 2}" y="166" width="${d}" height="${depth}" fill="none" stroke="#ac5117" stroke-dasharray="4 3"/>
 <rect data-bore x="${498 - d / 2}" y="166" width="${d}" height="0" fill="#f4faf9" stroke="#865e38"/>
 <path d="M371 ${166 + depth}H624" stroke="#99501c" stroke-dasharray="5 5"/>
 <svg y="50" width="660" height="276" viewBox="0 50 660 276" overflow="hidden">
 <g data-bit>
 <rect x="${498 - d / 2}" y="-194" width="${d}" height="194" fill="#516972"/>
 <path d="M${498 - d * 0.25} -194V-3" stroke="#b9d2d7" stroke-width="${d * 0.26}"/>
 <rect x="${498 - Math.max(18, d / 2 + 4)}" y="-210" width="${Math.max(36, d + 8)}" height="24" rx="4" fill="#244744"/>
 <path d="M${498 - d / 2} 0h${d}" stroke="#df6618" stroke-width="3"/></g></svg>
 <text x="498" y="350">Stock · ${dim(thickness)}</text>`;
  host.innerHTML = `<svg class="ga-motion-scene" viewBox="0 0 660 380" role="img" aria-label="${jig ? "Pocket-jig alignment" : "Bore location and depth section"}">
 <g text-anchor="middle">
 <text x="174" y="33">${face(op.face)} · outside</text>
 <rect x="${left}" y="${top}" width="${w * scale}" height="${h * scale}" fill="#eec790" stroke="#845532"/>
 ${peers}
 <path d="M${zeroX} ${y}H${x}V${top + h * scale}" fill="none" stroke="#923e16" stroke-dasharray="4 3" stroke-width="2"/>
 <circle cx="${zeroX}" cy="${top + h * scale}" r="4" fill="#213d39"/>
 <g data-jig stroke="#0b5d52" stroke-width="2" fill="none"><circle r="15" fill="#fcffff66"/><path d="M-23 0H23M0 -23V23"/></g>
 <text x="174" y="350">Zero · lower ${reverse ? "right" : "left"}</text>
 <path d="M347 24V356" stroke="#acc7c3"/>
 <text x="498" y="33">${jig ? "Align jig" : "Section · Ø " + dim(dia)}</text>
 ${jig ? jigView : section}</g></svg>`;
  const cursor = host.querySelector("[data-jig]"),
    bit = host.querySelector("[data-bit]"),
    bore = host.querySelector("[data-bore]");
  return (t) => {
    const reach = Math.min(1, t / (jig ? 0.82 : 0.2));
    cursor.setAttribute(
      "transform",
      `translate(${zeroX + (x - zeroX) * reach} ${top + h * scale + (y - top - h * scale) * reach})`,
    );
    if (jig) return reach === 1 ? "Aligned" : "Locating";
    const { tip, bored } = drillTravel(item, t);
    bit.setAttribute("transform", `translate(0 ${166 + tip * sideScale})`);
    bore.setAttribute("height", bored * sideScale);
    return `${t < 0.2 ? "Align" : t < 0.65 ? "Drill" : t < 0.76 ? "Depth" : t < 1 ? "Retract" : "Done"} · ${dim(bored)}`;
  };
}

export function processPlayer(root, { dim, face, details, select, drawFit, scene, onFrame, speed, next }) {
  const get = (s) => root.querySelector(s);
  const host = get("[data-process-view]"),
    selectBox = get("[data-pass]"),
    controls = get("[data-process-controls]"),
    slider = get("[data-motion-time]"),
    button = get("[data-motion-play]"),
    status = get("[data-motion-status]");
  let frame = 0,
    fraction = 0,
    paint,
    duration,
    active = null,
    selected = 0,
    count = 0,
    title = "";
  function seek(t) {
    fraction = t;
    slider.value = Math.round(t * 1000);
    status.textContent = paint(t);
    onFrame(t);
    if (!frame) updateButton();
  }
  function updateButton() {
    button.textContent = fraction === 1 ? "Replay" : fraction > 0 ? "Resume" : "Play motion";
  }
  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    updateButton();
  }
  function advance() {
    if (selected + 1 < count) select(selected + 1, true);
    else next();
  }
  function play() {
    if (!paint) return;
    if (fraction === 1) seek(0);
    let last = performance.now();
    function tick(time) {
      if (!root.isConnected || document.hidden) {
        pause();
        return;
      }
      const t = Math.min(1, fraction + (Math.max(0, time - last) * speed()) / duration);
      last = Math.max(last, time);
      if (t === 1) frame = 0;
      seek(t);
      if (t < 1) frame = requestAnimationFrame(tick);
      else advance();
    }
    frame = requestAnimationFrame(tick);
    button.textContent = "Pause";
  }
  button.onclick = () => (frame ? pause() : play());
  slider.oninput = () => {
    pause();
    seek(slider.value / 1000);
  };
  selectBox.onchange = () => select(+selectBox.value, false);
  function show(state, part, layout, delta, animateTools) {
    pause();
    host.replaceChildren();
    controls.hidden = !state;
    host.hidden = !state || state.mode === "fit";
    paint = null;
    if (active !== state) fraction = 0;
    active = state;
    if (!state) {
      scene(null);
      return;
    }
    const mode = state.mode;
    selected = state.index;
    let note,
      choices = [];
    const context = { mode, part, layout, delta };
    if (mode === "cut") {
      const passes = cutPasses(layout);
      const pass = passes[selected];
      context.pass = pass;
      choices = passes.map((p) => `${layout.board.stock} · Pass ${p.i + 1} · ${p.axis}`);
      title = `${layout.board.stock} · Slot ${layout.target.cut.slot} · ${layout.sheet ? "Sheet" : "Board"}`;
      note = `${pass.axis} pass · ${dim(pass.axis === "X" ? pass.w : pass.h)} · kerf strip ${dim(pass.axis === "X" ? pass.h : pass.w)}. Check trim, grain and saw setup.`;
      if (animateTools) note += " Tool and speed are illustrative.";
      const diagram = cutDiagram(host, layout, pass, dim);
      paint = (t) => diagram(Math.min(1, Math.max(0, (t - 0.12) / 0.76)));
      duration = 3600;
    } else if (mode === "drill") {
      const entries = drillOps(part),
        entry = entries[selected];
      context.entry = entry;
      choices = entries.map(({ op, i }) => `${i + 1} · ${op.id}`);
      title = details(part)[entry.i];
      note = entry.jig
        ? "Jig location only. Check the actual jig angle and collar on scrap."
        : "Straight bore from the marked face. Check the bit, stop and back clearance. The section shows nominal depth.";
      paint = drillDiagram(host, part, entry, dim, face);
      duration = entry.jig ? 2100 : 3400;
    } else {
      const axis = delta?.findIndex((v) => v !== 0);
      title = delta
        ? `Dry fit · from ${face("xyz"[axis] + (delta[axis] > 0 ? "+" : "-"))}`
        : "Check placement by hand";
      note = delta
        ? "Illustrative approach using blank extents. Check joinery, hardware and working clearance."
        : "Blank extents overlap on all six approaches. Check the joint and assembly order before closing the frame.";
      if (delta)
        paint = (t) => {
          const remaining = 1 - t * t * (3 - 2 * t);
          drawFit(delta, remaining);
          return t === 1 ? "In position" : `${Math.round(t * 100)}%`;
        };
      duration = 2300;
    }
    count = choices.length;
    selectBox.replaceChildren(...choices.map((s, i) => new Option(s, String(i))));
    selectBox.value = String(selected);
    selectBox.hidden = !count;
    get("[data-motion-title]").textContent = title;
    get("[data-motion-note]").textContent = note;
    // A single measured view needs no workbench, particles or animation frames.
    const diagramOnly = !animateTools && mode !== "fit";
    get("[data-motion-transport]").hidden = diagramOnly || !paint;
    if (diagramOnly) {
      scene(null);
      paint(1);
      paint = null;
      host.querySelectorAll("[data-saw], [data-blade-at], [data-bit]").forEach((el) => el.remove());
      return;
    }
    scene(context);
    if (paint) seek(fraction);
    else onFrame(1);
  }
  return {
    show,
    pause,
    play,
    advance,
    get animated() {
      return !!paint;
    },
  };
}
