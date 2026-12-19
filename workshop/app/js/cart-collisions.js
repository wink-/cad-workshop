// Millimetres. Exclude touching faces and coordinate roundoff, not a fit allowance.
const CONTACT_MM = 1e-5;

// A combined fitting can contain a plate, collar and two forks with air between them.
// Split by connected triangle indices so the air isn't tested as solid metal.
function components(mesh) {
  if (!mesh.cartHardware || !mesh.faces?.length) return [mesh.points];
  const parent = mesh.points.map((_, i) => i);
  function root(i) {
    while (i !== parent[i]) i = parent[i] = parent[parent[i]];
    return i;
  }
  for (const [i, j, k] of mesh.faces) {
    parent[root(j)] = root(i);
    parent[root(k)] = root(i);
  }
  const sets = new Map();
  mesh.points.forEach((point, i) => {
    const r = root(i);
    if (!sets.has(r)) sets.set(r, []);
    sets.get(r).push(point);
  });
  return [...sets.values()];
}

function primitive(points, part, mesh) {
  const lo = [Infinity, Infinity, Infinity], hi = lo.map(() => -Infinity);
  for (const p of points) for (let i = 0; i < 3; i++) {
    lo[i] = Math.min(lo[i], p[i]);
    hi[i] = Math.max(hi[i], p[i]);
  }
  const [x, y, z] = lo.map((n, i) => (n + hi[i]) / 2);
  const [u, v, h] = hi.map((n, i) => (n - lo[i]) / 2);
  // Vertical hinge barrels are round. For a horizontal wheel, also screen the
  // enclosing disk swept by the tread corners rotating about the modelled post.
  const pin = part.kind === "lift-off-hinge" ? Math.max(u, v) : 0;
  const nominal = mesh.cartWheel ? Math.hypot(u, v) : 0;
  const swivel = nominal ? Math.max(nominal, mesh.cartSwivelRadius || 0) : 0;
  // A brake can reach above the wheel. Stop the swept cylinder at the
  // underside of the fixed plate while retaining the tread's actual Z span.
  const sweepTop = nominal ? Math.max(hi[2], mesh.cartSwivelTop ?? hi[2]) : hi[2];
  const swing = mesh.swing;
  const extent = pin || Math.hypot(u, v);
  const orbit = swing ? Math.hypot(x - swing.pivot[0], y - swing.pivot[1]) + extent : 0;
  return { part, x, y, z, u, v, h, pin, swivel, nominal, saved:swivel, swing, orbit, sweepTop };
}

function position(p, pose, detached) {
  const g = p.swing;
  let x = p.x, y = p.y, c = 1, s = 0;
  if (g && detached) {
    x += g.detached[0];
    y += g.detached[1];
  } else if (g) {
    const [cx, cy] = g.pivot;
    ({ c, s } = pose.get(g.group ?? g));
    x = cx + (p.x - cx) * c - (p.y - cy) * s;
    y = cy + (p.x - cx) * s + (p.y - cy) * c;
  }
  const rx = p.swivel || p.pin || (Math.abs(c) * p.u + Math.abs(s) * p.v);
  const ry = p.swivel || p.pin || (Math.abs(s) * p.u + Math.abs(c) * p.v);
  return { p, x, y, c, s, minX: x-rx, maxX: x+rx, minY: y-ry, maxY: y+ry };
}

function diskBox(d, r, b) {
  const dx = d.x - b.x, dy = d.y - b.y;
  const x = Math.abs(dx*b.c + dy*b.s) - b.p.u;
  const y = Math.abs(dy*b.c - dx*b.s) - b.p.v;
  return r - (x > 0 && y > 0 ? Math.hypot(x, y) : Math.max(x, y));
}

// The cart axes remain horizontal, so Z plus four planar separating axes suffice.
// Wheel and machined-stock bounds are conservative outside the tread centre
// plane or at cutouts. The result is screening against the saved assembly.
function overlap(a, b, swivel) {
  const ra = a.p.pin || (swivel && a.p.swivel);
  const rb = b.p.pin || (swivel && b.p.swivel);
  const dx = b.x - a.x, dy = b.y - a.y;
  if (ra && rb) return ra + rb - Math.hypot(dx, dy);
  if (ra) return diskBox(a, ra, b);
  if (rb) return diskBox(b, rb, a);
  const c = Math.abs(a.c*b.c + a.s*b.s), s = Math.abs(a.c*b.s - a.s*b.c);
  return Math.min(
    a.p.u + b.p.u*c + b.p.v*s - Math.abs(dx*a.c + dy*a.s),
    a.p.v + b.p.u*s + b.p.v*c - Math.abs(dy*a.c - dx*a.s),
    b.p.u + a.p.u*c + a.p.v*s - Math.abs(dx*b.c + dy*b.s),
    b.p.v + a.p.u*s + a.p.v*c - Math.abs(dy*b.c - dx*b.s),
  );
}

// SAT gives a separating distance along one axis. For diagonal gaps between
// rectangles, a closest vertex and the opposite rectangle give the true gap.
function cornerGap(a, b) {
  let gap = Infinity;
  for (const u of [-a.p.u, a.p.u]) for (const v of [-a.p.v, a.p.v]) {
    const vertex = { x:a.x + u*a.c - v*a.s, y:a.y + u*a.s + v*a.c };
    gap = Math.min(gap, -diskBox(vertex, 0, b));
  }
  return gap;
}

function planGap(a, b) {
  const depth = overlap(a, b, true);
  if (depth >= 0) return 0;
  if (a.p.pin || b.p.pin || a.p.swivel || b.p.swivel) return -depth;
  return Math.min(cornerGap(a, b), cornerGap(b, a));
}

function category(left, right) {
  const kinds = [left.kind, right.kind];
  if (kinds.includes("caster")) return "Caster";
  if (kinds.includes("lift-off-hinge")) return "Hinge";
  if (kinds.some((k) => k.includes("latch"))) return "Latch";
  if (kinds.includes("field-fit-spacer")) return "Spacer";
  return kinds.every((k) => k === "wood") ? "Wood" : "Fitting";
}

function pair(a, b) {
  if (a.part.index > b.part.index) [a, b] = [b, a];
  const left = a.part, right = b.part;
  return { key:left.index + "/" + right.index, left, right,
    type:category(left, right), primitives:[a, b] };
}

// Bound relative travel per radian. For a fixed body beside a moving pivot
// we can instead hold the cart still and rotate the fixed body about the pin.
function travelBound(a, b, pose) {
  const moving = (p) => p.swing && pose.get(p.swing.group ?? p.swing).moving;
  const ma = moving(a.p), mb = moving(b.p);
  if (ma && mb) return a.p.orbit + b.p.orbit;
  if (!ma && !mb) return 0;
  const [movingPart, fixed] = ma ? [a.p, b] : [b.p, a];
  const [cx, cy] = movingPart.swing.pivot;
  const extent = fixed.p.pin ? 0 : Math.hypot(fixed.p.u, fixed.p.v);
  return Math.min(movingPart.orbit, Math.hypot(fixed.x-cx, fixed.y-cy) + extent);
}

const GAP_LIMIT_MM = 25.4;
const STEP_DEG = .25;
const MIN_STEP_DEG = STEP_DEG / 32;

export function cartCollisions(source) {
  const fittings = new Map(), pieces = [], swings = new Map();
  const bodies = [];
  for (const [i, m] of source.entries()) {
    if (m.swing) swings.set(m.swing.group ?? m.swing, m.swing);
    if (!m.points?.length || ["keepout", "prop", "tote", "props"].includes(m.role)) continue;
    const hardware = m.cartHardware;
    const id = hardware?.id || m.id || String(i + 1);
    let part = hardware && fittings.get(id);
    if (!part) {
      const group = m.swing ? m.swing.group ?? JSON.stringify(m.swing) : null;
      part = { index: pieces.length, id, group, kind: hardware?.kind || "wood", meshes: [] };
      pieces.push(part);
      if (hardware) fittings.set(id, part);
    }
    part.meshes.push(i);
    for (const points of components(m)) bodies.push(primitive(points, part, m));
  }
  const missing = (source[0]?.cartStations || []).filter((id) => !fittings.has(id));
  const groups = swings.size === 2 && [...swings.keys()].every((id) => typeof id === "string")
    ? [...swings.keys()] : [];
  const nominal = Math.max(0, ...bodies.map((p) => p.nominal));
  const saved = Math.max(0, ...bodies.map((p) => p.saved));
  const offsetCount = source.filter((m) => m.cartWheel && m.cartSwivelOffset).length;
  const orbit = Math.max(0, ...bodies.map((p) => p.orbit));
  function setRadius(mm) {
    if (mm !== null && (!Number.isFinite(mm) || mm < nominal)) {
      throw new RangeError("Swivel radius cannot shrink the modelled tread envelope");
    }
    for (const p of bodies) if (p.nominal) p.swivel = mm ?? p.saved;
  }

  // A sequential run uses total travel from 0 to 360 degrees. Both the
  // rendered vertices and collision primitives consume this exact pose.
  function pose(travel, first = null) {
    const result = new Map();
    for (const [key, g] of swings) {
      const leading = key === first;
      const angle = !first ? travel : leading ? Math.min(180, travel) : Math.max(0, travel-180);
      const radians = angle * Math.PI / 180;
      result.set(key, { angle, c:Math.cos(radians), s:Math.sin(radians)*g.direction,
        moving:!first || leading === (travel < 180) });
    }
    return result;
  }

  function inspect(angle, detached, first, study, interval = 0) {
    const transforms = pose(angle, first);
    const sorted = bodies.map((p) => position(p, transforms, detached)).sort((a, b) => a.minX - b.minX);
    const hits = new Map();
    const radians = interval * Math.PI / 180;
    const window = study ? Math.max(GAP_LIMIT_MM, 2 * orbit * radians) : -CONTACT_MM;
    let advance = interval;
    for (const [i, x] of sorted.entries()) {
      for (let j = i + 1; j < sorted.length; j++) {
        const y = sorted[j];
        if (y.minX > x.maxX + window) break;
        if (y.minY > x.maxY + window || x.minY > y.maxY + window) continue;
        // Attached stock stays rigid. Two distinct swivels on that same
        // stock still turn independently and can foul one another.
        if (x.p.part.group === y.p.part.group &&
          (x.p.part === y.p.part || x.p.part.kind !== "caster" || y.p.part.kind !== "caster")) continue;
        const dz = x.p.h + y.p.h - Math.abs(x.p.z - y.p.z);
        const wheel = x.p.swivel || y.p.swivel;
        const sweepZ = wheel ? Math.min(
          x.p.sweepTop - (y.p.z - y.p.h), y.p.sweepTop - (x.p.z - x.p.h)
        ) : dz;
        if (sweepZ <= CONTACT_MM) continue;
        const solid = dz > CONTACT_MM ? overlap(x, y, false) : -Infinity;
        const envelope = wheel ? overlap(x, y, true) : solid;
        // Probe clear pairs close enough to cross in the next step. Also
        // refine a swivel warning if it could turn into solid interference.
        if (advance > MIN_STEP_DEG && solid <= CONTACT_MM) {
          const limit = envelope > CONTACT_MM ? solid : envelope;
          const perDegree = travelBound(x, y, transforms) * Math.PI / 180;
          while (advance > MIN_STEP_DEG && limit + perDegree * advance > CONTACT_MM) {
            advance = Math.max(MIN_STEP_DEG, advance / 2);
          }
        }
        if (envelope <= CONTACT_MM) {
          if (!study || envelope < -GAP_LIMIT_MM) continue;
          const type = category(x.p.part, y.p.part);
          const best = study.nearest.get(type)?.gap ?? GAP_LIMIT_MM + 2 * CONTACT_MM;
          if (-envelope >= best - CONTACT_MM) continue;
          const gap = planGap(x, y);
          if (gap < best - CONTACT_MM) {
            study.nearest.set(type, { ...pair(x.p, y.p), gap, peak:angle });
          }
          continue;
        }
        const risk = solid <= CONTACT_MM;
        const depth = risk ? Math.min(sweepZ, envelope) : Math.min(dz, solid);
        const finding = pair(x.p, y.p);
        const prior = hits.get(finding.key);
        // One finding per pair of stations, even if several subparts overlap.
        if (prior && (risk !== prior.risk ? risk : depth <= prior.depth)) continue;
        const type = risk ? "Swivel" : finding.type;
        hits.set(finding.key, { ...finding, depth, type, risk });
      }
    }
    return { hits:[...hits.values()], advance };
  }

  function at(angle, detached = false, first = null) {
    return inspect(angle, detached, first).hits;
  }

  function scan(first = null, observe = null) {
    const last = new Map(), ranges = [], affected = new Set();
    const study = { nearest:new Map() };
    let samples = 0;
    const end = first ? 360 : 180;
    // Keep samples chronological. A split interval reuses its left endpoint,
    // and a clear sample breaks the range even on the finer grid.
    for (let angle = 0; angle <= end;) {
      const interval = Math.min(STEP_DEG - angle % STEP_DEG, end - angle);
      const { hits, advance } = inspect(angle, false, first, study, interval);
      if (observe) observe(angle, hits);
      samples++;
      for (const hit of hits) {
        affected.add(category(hit.left, hit.right));
        const prev = last.get(hit.key);
        if (!prev || prev.sample !== samples - 1 || prev.row.risk !== hit.risk) {
          const row = { ...hit, start:angle, end:angle, peak:angle };
          last.set(hit.key, { row, sample:samples });
          ranges.push(row);
        } else {
          prev.sample = samples;
          const row = prev.row;
          row.end = angle;
          if (hit.depth > row.depth + CONTACT_MM) {
            row.peak = angle;
            row.depth = hit.depth;
            row.primitives = hit.primitives;
          }
        }
      }
      if (!advance) break;
      angle += advance;
    }
    const gaps = [...study.nearest.values()].filter((item) => !affected.has(item.type))
      .sort((a, b) => a.gap - b.gap);
    return { ranges, gaps, samples };
  }

  function detail(item, angle, first = null) {
    const transforms = pose(angle, first);
    return item.primitives.map((p) => position(p, transforms, false));
  }
  return { at, scan, sweep:(first) => scan(first).ranges, detail, planGap, pose,
    groups, nominal, saved, setRadius, missing, offsetCount };
}
