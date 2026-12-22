// Reusable desktop process scene. Z is up. All lengths and locations are in mm.
// Tools, bench, speeds and debris illustrate operations and never enter the CAD record.
import * as T from "../vendor/three.module.min.js";
import { OrbitControls } from "../vendor/OrbitControls.js";
import {
  computeAlignedBoxUVs,
  createWoodTextureSet,
  mulberry32,
  resolveMaterialSpec,
} from "./studio-materials.js";

const Z = new T.Vector3(0, 0, 1);
const V = (...a) => new T.Vector3(...a);
const clamp = (t) => Math.min(1, Math.max(0, t));
const smooth = (t) => clamp(t) ** 2 * (3 - 2 * clamp(t));
const near = (a, b) => Math.abs(a - b) < 1e-5;
const TAU = 2 * Math.PI;

export function stockRegion(layout, pass) {
  // Replay the verified guillotine splits to recover the actual remaining
  // rectangle at the saw. Never infer a pass from a blank's bounding box.
  const { board, depth } = layout;
  if (!board.usable) return null;
  const [x, y, w, h] = board.usable;
  const free = [{ x, y, w, h: h ?? depth }];
  for (let i = 0; i <= pass.i; i++) {
    const p = board.passes[i];
    if (!p) return null;
    const vertical = p.axis === "Y",
      wide = p.w,
      high = p.h ?? depth;
    const at = free.findIndex(
      (r) =>
        p.x >= r.x - 1e-5 &&
        p.y >= r.y - 1e-5 &&
        p.x + wide <= r.x + r.w + 1e-5 &&
        p.y + high <= r.y + r.h + 1e-5 &&
        (vertical ? near(high, r.h) : near(wide, r.w)),
    );
    if (at < 0) return null;
    const [r] = free.splice(at, 1);
    const before = vertical ? p.x - r.x : p.y - r.y,
      kerf = vertical ? wide : high;
    const after = (vertical ? r.w : r.h) - before - kerf;
    if (i === pass.i)
      return { before, after: Math.max(0, after), kerf, span: vertical ? high : wide, vertical };
    const a = vertical ? { ...r, w: before } : { ...r, h: before };
    const b = vertical ? { ...r, x: p.x + wide, w: after } : { ...r, y: p.y + high, h: after };
    if (before > 1e-5) free.push(a);
    if (after > 1e-5) free.push(b);
  }
  return null;
}

export function faceStock(part, entry) {
  const { op } = entry;
  const [w, h] = part.size.filter((_, i) => i !== "xyz".indexOf(op.face[0]));
  const mirrored = ["x-", "y+", "z-"].includes(op.face);
  const locate = (o) => ({
    x: (mirrored ? w - o.uv[0] : o.uv[0]) - w / 2,
    y: o.uv[1] - h / 2,
    r: o.size[0] / 2,
  });
  return {
    w,
    h,
    ...locate(op),
    bores: part.ops
      .slice(0, entry.i + 1)
      .flatMap((o, i) =>
        o.face === op.face && o.size.length === 1 && o.kind !== "pocket-hole"
          ? [{ ...locate(o), depth: o.depth, active: i === entry.i }]
          : [],
      ),
  };
}

export function benchLayout(parts) {
  // Staging space is illustrative. Keep part geometry rigid, with local long axes flat.
  const dims = parts.map((part) => {
    const [i, j, k] = [0, 1, 2].sort((a, b) => part.size[b] - part.size[a]);
    const axes = [i, j, k].map((n) => V().setComponent(n, 1));
    if (axes[0].clone().cross(axes[1]).dot(axes[2]) < 0) axes[1].negate();
    const rotation = new T.Quaternion().setFromRotationMatrix(new T.Matrix4().makeBasis(...axes).transpose());
    return { w: part.size[i], d: part.size[j], h: part.size[k], rotation };
  });
  const gap = Math.max(...dims.map((p) => p.w)) * 0.05;
  const width = Math.max(
    ...dims.map((p) => p.w),
    Math.sqrt(dims.reduce((a, p) => a + (p.w + gap) * (p.d + gap), 0) * 1.55),
  );
  let x = 0,
    y = 0,
    row = 0,
    maxX = 0;
  for (const d of dims) {
    if (x + d.w > width && x) {
      y += row + gap;
      row = x = 0;
    }
    d.center = V(x + d.w / 2, y + d.d / 2, d.h / 2);
    maxX = Math.max(maxX, x + d.w);
    x += d.w + gap;
    row = Math.max(row, d.d);
  }
  const depth = y + row;
  for (const d of dims) d.center.sub(V(maxX / 2, depth / 2, 0));
  return { slots: dims, width: maxX, depth };
}

export function sawTravel(spec, thickness, t) {
  const radius = Math.max(92, thickness * 1.45);
  const z = radius - thickness - 3;
  const reach = Math.sqrt(radius * radius - z * z);
  // A short approach and withdrawal surround the measured stroke.
  const front = spec.span * clamp((t - 0.12) / 0.76);
  return {
    radius,
    z,
    reach,
    center: front - reach - 42 * (1 - smooth(t / 0.12)) + 2 * reach * clamp((t - 0.88) / 0.08),
    front,
    separation: smooth((t - 0.96) / 0.04),
  };
}

function toolsForScene(resources) {
  const stockTexture = createWoodTextureSet(T, "#e4c294", { contrast: 0.13 });
  const materials = new Map();
  function paint(color, metal = 0) {
    if (color?.isMaterial) return color;
    const key = color + "/" + metal;
    if (!materials.has(key)) {
      const mat = new T.MeshStandardMaterial({
        color,
        metalness: metal,
        roughness: metal ? 0.31 : 0.61,
        side: T.DoubleSide,
      });
      materials.set(key, mat);
      resources.add(mat);
    }
    return materials.get(key);
  }
  function timber(tint = "#fff7e8") {
    const mat = paint(tint);
    if (stockTexture) mat.map = stockTexture.map;
    return mat;
  }
  if (stockTexture) {
    resources.add(stockTexture.map);
    resources.add(stockTexture.bumpMap);
  }
  const steel = paint("#c5ced0", 0.43),
    dark = paint("#233340", 0.2),
    rubber = paint("#14242c"),
    enamel = paint("#08736e", 0.16),
    orange = paint("#ff8c25"),
    brass = paint("#eab462", 0.34);
  const wood = timber();
  function group(parent, x = 0, y = 0, z = 0) {
    const g = new T.Group();
    parent.add(g);
    g.position.set(x, y, z);
    return g;
  }
  function mesh(parent, geo, material, x = 0, y = 0, z = 0) {
    const obj = new T.Mesh(geo, paint(material));
    obj.position.set(x, y, z);
    obj.castShadow = obj.receiveShadow = true;
    parent.add(obj);
    return obj;
  }
  function box(g, m, x, y, z, w, d, h) {
    return mesh(g, new T.BoxGeometry(w, d, h), m, x, y, z);
  }
  function cylinder(g, m, x, y, z, r, length, axis = "z", segments = 32, r2 = r) {
    const obj = mesh(g, new T.CylinderGeometry(r, r2, length, segments), m, x, y, z);
    if (axis === "z") obj.rotation.x = Math.PI / 2;
    if (axis === "x") obj.rotation.z = -Math.PI / 2;
    return obj;
  }
  function tube(g, m, points, r) {
    return mesh(
      g,
      new T.TubeGeometry(new T.CatmullRomCurve3(points.map((p) => V(...p))), 32, r, 12, false),
      m,
    );
  }
  function woodMesh(g, geo, mat = wood) {
    const raw = geo.index ? geo.toNonIndexed() : geo;
    if (raw !== geo) geo.dispose();
    raw.setAttribute(
      "uv",
      new T.BufferAttribute(computeAlignedBoxUVs(raw.attributes.position.array, 1 / 530), 2),
    );
    raw.computeVertexNormals();
    return mesh(g, raw, mat);
  }
  function plank(g, x, y, z, w, d, h, mat) {
    const obj = woodMesh(g, new T.BoxGeometry(w, d, h), mat);
    obj.position.set(x, y, z);
    return obj;
  }
  function saw(g, r, kerf) {
    const unit = group(g);
    const blade = group(unit);
    const scale = r / 92;
    // Build a toothed disk in the XZ plane. Its width follows the swept strip.
    const path = new T.Shape();
    for (let i = 0; i < 48; i++)
      for (const [f, s] of [
        [0, 0.929],
        [0.55, 1],
        [0.82, 1],
        [0.83, 0.939],
      ]) {
        const a = ((i + f) * TAU) / 48;
        path[i === 0 && f === 0 ? "moveTo" : "lineTo"](Math.cos(a) * r * s, Math.sin(a) * r * s);
      }
    path.closePath();
    const disk = mesh(
      blade,
      new T.ExtrudeGeometry(path, { depth: kerf, bevelEnabled: false }),
      steel,
      0,
      kerf / 2,
      0,
    );
    disk.rotation.x = Math.PI / 2;
    for (const size of [r * 0.42, r * 0.78])
      mesh(blade, new T.TorusGeometry(size, 0.55, 5, 48), dark, 0, -kerf / 2 - 0.1, 0).rotation.x =
        Math.PI / 2;
    for (let i = 0; i < 6; i++)
      cylinder(
        blade,
        dark,
        Math.cos((i * TAU) / 6) * r * 0.65,
        -kerf / 2 - 0.2,
        Math.sin((i * TAU) / 6) * r * 0.65,
        4,
        1,
        "y",
      );
    const shell = group(unit);
    shell.scale.setScalar(scale);
    const guard = new T.Shape();
    guard.absarc(0, 0, 99, 0, Math.PI, false);
    guard.lineTo(-16, 0);
    guard.absarc(0, 0, 16, Math.PI, 0, true);
    guard.closePath();
    mesh(
      shell,
      new T.ExtrudeGeometry(guard, {
        depth: 19,
        bevelEnabled: true,
        bevelThickness: 2,
        bevelSize: 2,
        bevelSegments: 2,
      }),
      enamel,
      0,
      10,
      0,
    ).rotation.x = Math.PI / 2;
    mesh(shell, new T.TorusGeometry(91, 2.8, 8, 52, Math.PI), steel, 0, -11, 0).rotation.x = Math.PI / 2;
    for (const x of [-76, 76]) cylinder(shell, dark, x, -12, 29, 4, 3, "y", 6);
    cylinder(shell, dark, 0, -13, 0, 18, 8, "y");
    cylinder(shell, steel, 0, -18, 0, 10, 5, "y", 6);
    cylinder(shell, enamel, 0, 61, 15, 44, 102, "y");
    for (let j = 0; j < 5; j++) cylinder(shell, rubber, 0, 86 + 6 * j, 15, 45, 3, "y");
    cylinder(shell, dark, 0, 116, 15, 42, 10, "y");
    tube(
      shell,
      rubber,
      [
        [-75, 22, -8],
        [-98, 39, 30],
        [-68, 45, 102],
        [15, 45, 108],
        [43, 35, 53],
      ],
      12,
    );
    tube(
      shell,
      orange,
      [
        [18, 25, 46],
        [31, 42, 89],
        [81, 43, 84],
        [85, 24, 34],
      ],
      8,
    );
    box(shell, orange, -26, 45, 96, 29, 13, 12);
    const shoe = group(unit);
    for (const side of [-1, 1]) {
      const w = side > 0 ? 114 : 39;
      box(shoe, steel, 2, side * (w / 2 + kerf / 2 + 4), 2, 244 * scale, w, 4);
    }
    for (const x of [-111, 111]) box(shoe, steel, x * scale, 0, 2, 18 * scale, kerf + 12, 4);
    return ({ center, z }, t) => {
      unit.position.set(center, 0, z);
      blade.rotation.y = TAU * 6 * t;
      shoe.position.z = -z + 0.25;
    };
  }
  function drill(g, dia, depth) {
    const body = group(g),
      bit = group(body);
    const r = dia / 2,
      L = Math.max(65, depth + 34);
    cylinder(bit, brass, 0, 0, L * 0.5, r * 0.76, L);
    for (const phase of [0, Math.PI]) {
      const helix = Array.from({ length: 70 }, (_, j) => {
        const a = phase + (TAU * j) / 18;
        return [Math.sin(a) * r * 0.78, Math.cos(a) * r * 0.78, r * 0.22 + ((L * 0.76 - r * 0.44) * j) / 69];
      });
      tube(bit, brass, helix, r * 0.22);
    }
    const head = group(body, 0, 0, L);
    cylinder(head, steel, 0, 0, 8, 19, 18, "z", 24, Math.max(9, r));
    cylinder(head, rubber, 0, 0, 27, 22, 24);
    for (let i = 0; i < 22; i++)
      cylinder(
        head,
        dark,
        21 * Math.cos((i * TAU) / 22),
        21 * Math.sin((i * TAU) / 22),
        28,
        1.65,
        20,
        "z",
        6,
      );
    cylinder(head, orange, 0, 0, 43, 24, 7);
    cylinder(head, dark, 0, 0, 55, 28, 18);
    cylinder(head, enamel, 0, 0, 99, 34, 76);
    cylinder(head, rubber, 0, 0, 140, 34, 14);
    for (let i = 0; i < 5; i++) box(head, dark, -12 + 6 * i, -33, 119, 3, 3, 17);
    box(head, enamel, 48, 0, 102, 75, 43, 46);
    box(head, orange, 38, 0, 80, 16, 29, 18);
    box(head, rubber, 82, 0, 90, 58, 54, 62);
    box(head, orange, 105, 0, 91, 18, 59, 76);
    box(head, dark, 121, 0, 91, 22, 60, 77);
    return (tip, t) => {
      body.position.z = -tip;
      bit.rotation.z = -t * TAU * 9;
    };
  }
  function locator(g, diameter) {
    const r = Math.max(6, diameter * 0.72);
    const body = group(g);
    for (const y of [-1, 1]) box(body, enamel, 0, y * (r + 7), 7, r * 4.8, 12, 14);
    for (const x of [-1, 1]) box(body, dark, x * (r + 4), 0, 7, 7, 2 * r + 2, 14);
    const ring = new T.Shape();
    ring.absarc(0, 0, r + 5, 0, TAU);
    const hole = new T.Path();
    hole.absarc(0, 0, r, 0, TAU, true);
    ring.holes.push(hole);
    mesh(body, new T.ExtrudeGeometry(ring, { depth: 18, bevelEnabled: false }), steel);
    for (const x of [-1, 1])
      for (const y of [-1, 1]) cylinder(body, brass, x * (r + 3), y * (r + 7), 15, 2.1, 3);
    return body;
  }
  return {
    wood,
    steel,
    dark,
    orange,
    paint,
    timber,
    box,
    group,
    mesh,
    woodMesh,
    plank,
    cylinder,
    saw,
    drill,
    locator,
  };
}

function woodChips(parent, kit, saw = false) {
  // Fixed seeds and ballistic motion keep reverse scrubbing repeatable.
  const seed = mulberry32(739),
    count = saw ? 680 : 195,
    prop = new T.Object3D();
  const bits = new T.InstancedMesh(new T.BoxGeometry(1, 1, 1), kit.paint("#f2c579"), count);
  bits.frustumCulled = false;
  parent.add(bits);
  const grains = Array.from({ length: count }, (_, i) => ({
    birth: (i + seed()) / count,
    velocity: saw
      ? V(-180 - seed() * 600, -130 - seed() * 820, 210 + seed() * 706)
      : V(-80 - seed() * 480, (seed() - 0.76) * 840, 165 + seed() * 550),
    scale: 0.65 + seed() * 2.25,
  }));
  return (t, start, end, position, floor, seconds) => {
    let n = 0;
    for (const g of grains) {
      const birth = start + (end - start) * g.birth;
      const age = (t - birth) * seconds;
      if (age < 0 || age > 1.1) continue;
      const p = position(birth);
      const landing = typeof floor === "function" ? floor(p, g.velocity) : floor;
      const dt = Math.min(
        age,
        (g.velocity.z + Math.sqrt(g.velocity.z * g.velocity.z + 19620 * (p.z - landing))) / 9810,
      );
      prop.position.copy(p).addScaledVector(g.velocity, dt);
      prop.position.z -= 4905 * dt * dt;
      prop.rotation.set(dt * 24, dt * 41, g.birth * 70);
      prop.scale.set(2.4, 0.6, 1.2).multiplyScalar(g.scale * clamp((1.1 - age) / 0.3));
      prop.updateMatrix();
      bits.setMatrixAt(n++, prop.matrix);
    }
    bits.count = n;
    bits.instanceMatrix.needsUpdate = true;
  };
}

function benchTexture(mat) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 512;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = mat ? "#325457" : "#bf9c70";
  ctx.fillRect(0, 0, 512, 512);
  if (mat) {
    for (let i = 0; i < 10; i++) {
      ctx.fillStyle = i % 5 ? "#416367" : "#57777b";
      ctx.fillRect(i * 51.2, 0, i % 5 ? 1 : 2, 512);
      ctx.fillRect(0, i * 51.2, 512, i % 5 ? 1 : 2);
    }
  } else {
    const rand = mulberry32(92);
    for (let i = 0; i < 12000; i++) {
      ctx.fillStyle = rand() > 0.5 ? "#58453020" : "#f7edda2b";
      ctx.fillRect(rand() * 512, rand() * 512, rand() * 4, rand() * 1.5);
    }
    for (let i = 0; i < 4; i++)
      for (let j = 0; j < 4; j++) {
        const x = 64 + i * 128,
          y = 64 + j * 128;
        for (const [dy, r, color] of [
          [2, 15, "#dfc599"],
          [0, 14, "#604931"],
          [-2, 11, "#2d241c"],
        ]) {
          ctx.fillStyle = color;
          ctx.beginPath();
          ctx.arc(x, y + dy, r, 0, TAU);
          ctx.fill();
        }
      }
  }
  return canvas;
}

function worktop(parent, kit, w, d, mat = false) {
  const { box, steel, paint, plank, timber, mesh } = kit;
  const tex = new T.CanvasTexture((kit[mat ? "grid" : "dogs"] ??= benchTexture(mat)));
  tex.colorSpace = T.SRGBColorSpace;
  tex.wrapS = tex.wrapT = T.RepeatWrapping;
  tex.repeat.set(w / 400, d / 400);
  tex.anisotropy = 4;
  const finish = new T.MeshStandardMaterial({ map: tex, roughness: 0.84 });
  const surface = mesh(parent, new T.PlaneGeometry(w, d), finish);
  surface.castShadow = false;
  plank(parent, 0, 0, -31, w + 70, d + 70, 58, timber("#d6ae87"));
  for (const sign of [-1, 1]) {
    box(parent, steel, 0, sign * (d / 2 + 5), -6, w + 20, 10, 12);
    box(parent, steel, sign * (w / 2 + 5), 0, -6, 10, d, 12);
    for (const side of [-1, 1])
      box(parent, paint("#28424a"), side * (w / 2 - 60), sign * (d / 2 - 60), -355, 66, 66, 608);
  }
  return () => {
    tex.dispose();
    finish.dispose();
  };
}

function cuttingStation(root, kit, layout, pass) {
  const cut = stockRegion(layout, pass);
  if (!cut) throw new Error("Pass cannot be placed on this stock");
  const { before, after, span, kerf, vertical } = cut,
    thick = layout.thickness;
  const { plank, group } = kit;
  const bench = group(root, span / 2, (after - before) / 2, -thick - 8);
  const clear = worktop(bench, kit, Math.max(span + 480, 1180), Math.max(before + after + 360, 810));
  const waste = group(root);
  const side = vertical ? 1 : -1;
  // In this camera frame the pass runs along X. Positive stock Y points down the drawing.
  const offset = ((after - before) / 2) * side;
  bench.position.y = offset;
  // Keep the top grain in the original stock axes, including on the moving
  // sliver. A split can change the long axis of the smaller rectangle.
  function grain(obj) {
    const { position, normal, uv } = obj.geometry.attributes;
    for (let i = 0; i < position.count; i++) {
      if (Math.abs(normal.getZ(i)) < 0.9) continue;
      const x = position.getX(i) * obj.scale.x + obj.position.x;
      const y = position.getY(i) + obj.position.y;
      uv.setXY(
        i,
        (vertical ? pass.x + kerf / 2 + y : pass.x + x) / 530,
        (vertical ? pass.y + x : pass.y + kerf / 2 - y) / 530,
      );
    }
    uv.needsUpdate = true;
  }
  if (before > 1e-6)
    grain(plank(root, span / 2, (-side * (kerf + before)) / 2, -thick / 2, span, before, thick));
  if (after > 1e-6)
    grain(plank(waste, span / 2, (side * (kerf + after)) / 2, -thick / 2, span, after, thick));
  const strip = plank(root, span / 2, 0, -thick / 2, span, kerf, thick);
  const { radius } = sawTravel(cut, thick, 0);
  const saw = kit.saw(root, radius, kerf),
    chips = woodChips(root, kit, true);
  const target = Math.min(span * 0.45, 320);
  return {
    clear,
    update(t) {
      const pose = sawTravel(cut, thick, t);
      const left = span - pose.front;
      strip.visible = left > 1e-6;
      strip.scale.x = left / span;
      strip.position.x = pose.front + left / 2;
      grain(strip);
      waste.position.y = side * pose.separation * 22;
      saw(pose, t);
      // Chips leave the blade port only during the material-removal stroke.
      chips(
        t,
        0.12,
        0.88,
        (birth) => V(sawTravel(cut, thick, birth).center, -kerf / 2 - 4, 15),
        (p, v) => {
          const fall = (v.z + Math.sqrt(v.z * v.z + 19620 * p.z)) / 9810;
          const x = p.x + v.x * fall,
            y = (p.y + v.y * fall) * side;
          return x >= 0 && x <= span && y >= -before && y <= after ? 0 : -thick - 8;
        },
        3.6,
      );
      const distance = Math.max(500, radius * 5.8, Math.min(880, span * 1.36));
      const follow = target + (span - 2 * target) * clamp((t - 0.12) / 0.76);
      return [V(follow, 0, radius * 0.45), distance, V(0.69, -1.25, 0.96)];
    },
  };
}

function boringStation(root, kit, part, entry, travel) {
  const { thickness, op, jig } = entry;
  const { x, y, w, h, bores } = faceStock(part, entry);
  const { group, woodMesh, plank, box, steel } = kit;
  const bench = group(root, 0, 0, -thickness - 14);
  const clear = worktop(bench, kit, Math.max(1020, w + 240), Math.max(740, h + 240));
  plank(bench, 0, 0, 7, w + 35, h + 35, 14, kit.timber("#dcad83"));
  // Through openings with recessed floors show only scheduled round features on this face.
  // A pocket reference never creates a vertical cavity.
  const outline = new T.Shape();
  outline.moveTo(-w / 2, -h / 2);
  outline.lineTo(w / 2, -h / 2);
  outline.lineTo(w / 2, h / 2);
  outline.lineTo(-w / 2, h / 2);
  outline.closePath();
  const floors = [];
  for (const b of bores) {
    const path = new T.Path();
    path.absarc(b.x, b.y, b.r, 0, TAU, true);
    outline.holes.push(path);
    const plug = kit.cylinder(root, kit.timber("#be9067"), b.x, b.y, 0, b.r, 1);
    floors.push([b, plug]);
  }
  const board = woodMesh(
    root,
    new T.ExtrudeGeometry(outline, { depth: thickness, bevelEnabled: false, curveSegments: 16 }),
  );
  board.position.z = -thickness;
  const tool = group(root, x, y, 0);
  if (jig) {
    const guide = kit.locator(tool, op.size[0]);
    const dot = kit.cylinder(tool, kit.orange, 0, 0, 0.3, 2, 0.6);
    for (const sign of [-1, 1]) box(tool, kit.orange, sign * 15, 0, 0.16, 17, 0.7, 0.32);
    return {
      clear,
      update(t) {
        const remaining = 1 - smooth(t / 0.82);
        guide.position.set(-remaining * 38, remaining * 24, remaining * 52);
        dot.visible = true;
        return [V(x, y, 8), 230, V(0.25, -0.76, 1.22)];
      },
    };
  }
  const drill = kit.drill(tool, op.size[0], op.depth),
    chips = woodChips(tool, kit);
  return {
    clear,
    update(t) {
      const { tip, bored } = travel(entry, t);
      for (const [b, plug] of floors) {
        const depth = b.active ? bored : b.depth;
        plug.visible = depth < thickness - 1e-6;
        plug.scale.y = Math.max(0.001, thickness - depth);
        plug.position.z = -(thickness + depth) / 2;
      }
      const lift = 53 * (1 - smooth(t / 0.2) + smooth((t - 0.76) / 0.24));
      drill(tip - lift, t);
      chips(t, 0.2, 0.65, () => V(0, 0, 1), 0, 3.4);
      const zoom = 1 - 0.24 * smooth(t / 0.24) + 0.24 * smooth((t - 0.76) / 0.24);
      const length = Math.max(300, op.depth + 257);
      return [V(x + 34, y, length * 0.44 * zoom), length * 1.53 * zoom, V(-0.63, -1, 0.69)];
    },
  };
}

function pieceScene(parts, meshes, kit) {
  const group = new T.Group(),
    layout = benchLayout(parts),
    bounds = new T.Box3();
  const registry = new Map();
  parts.forEach((p, i) => {
    const middle = V(...p.origin).addScaledVector(V(...p.size), 0.5);
    bounds.expandByPoint(V(...p.origin));
    bounds.expandByPoint(V(...p.origin).add(V(...p.size)));
    const model = kit.group(group);
    model.name = p.id;
    registry.set(p.id, { model, middle, slot: layout.slots[i], i });
  });
  for (const m of meshes) {
    const record = registry.get(m.owner);
    if (!record) continue;
    const vertices = [];
    for (const face of m.faces)
      for (let j = 1; j + 1 < face.length; j++) {
        for (const idx of [face[0], face[j], face[j + 1]]) vertices.push(...m.points[idx]);
      }
    const geo = new T.BufferGeometry();
    geo.setAttribute("position", new T.Float32BufferAttribute(vertices, 3));
    geo.computeVertexNormals();
    const spec = resolveMaterialSpec(m, "wood");
    const obj = m.fitting
      ? kit.mesh(record.model, geo, kit.steel)
      : kit.woodMesh(record.model, geo, kit.wood);
    obj.position.copy(record.middle).negate();
    obj.userData = { id: m.owner, fitting: m.fitting };
    if (!m.fitting) {
      obj.material = kit.wood.clone();
      obj.material.color.set(spec.colorHex).lerp(new T.Color("#fff5e0"), 0.57);
      obj.userData.woodColor = obj.material.color.clone();
    }
  }
  const size = bounds.getSize(V()),
    center = bounds.getCenter(V());
  const maxSpan = Math.max(size.x, size.y, size.z);
  const offset = V(center.x, center.y, bounds.min.z);
  const stage = kit.group(group);
  const tableWidth = layout.width + size.x * 1.3 + maxSpan * 0.4,
    tableDepth = Math.max(layout.depth * 1.15, size.y * 1.45);
  const clear = worktop(stage, kit, tableWidth, tableDepth, true);
  function select(part, fit, delta) {
    const k = registry.get(part.id).i;
    const toRight = fit ? (size.x + layout.width) / 2 + maxSpan * 0.15 : 0;
    stage.position.x = fit ? layout.width / 2 : 0;
    for (const { model, middle, slot, i } of registry.values()) {
      const placed = fit && i <= k;
      if (placed) {
        model.position.copy(middle).sub(offset);
        model.quaternion.identity();
      } else {
        model.position.copy(slot.center);
        model.position.x += toRight;
        model.quaternion.copy(slot.rotation);
      }
      for (const obj of model.children) {
        obj.visible = !obj.userData.fitting || placed;
        if (!obj.userData.fitting) {
          obj.material.color.copy(obj.userData.woodColor);
          if (i === k && !fit) obj.material.color.set("#3bdbe1");
          obj.material.emissive.set(i === k && fit ? "#673307" : "#000000");
        }
      }
    }
    const selected = registry.get(part.id);
    const end = selected.model.position.clone();
    return (t) => {
      if (!fit) return [V(0, 0, 0), Math.max(layout.width * 1.03, layout.depth * 1.68), V(0.055, -0.43, 1)];
      const move = V(...(delta || [0, 0, 0]));
      selected.model.position.copy(end).addScaledVector(move, 1 - smooth(t));
      const target = V(0, 0, size.z * 0.5)
        .lerp(end, 0.16)
        .addScaledVector(move, 0.25);
      return [target, maxSpan * 1.94 + move.length() * 0.49, V(0.7, -1.13, 0.72)];
    };
  }
  return {
    group,
    select,
    clear() {
      clear();
      for (const { model } of registry.values())
        for (const obj of model.children) if (!obj.userData.fitting) obj.material.dispose();
    },
  };
}

export function createWorkbench(canvas, data, { onPick, onPause, onHover, drillTravel }) {
  const resources = new Set(),
    kit = toolsForScene(resources);
  const renderer = new T.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: false,
    powerPreference: "high-performance",
  });
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  renderer.setPixelRatio(Math.min(1.5, window.devicePixelRatio || 1));
  const scene = new T.Scene();
  scene.background = new T.Color("#162228");
  const camera = new T.PerspectiveCamera(42, 1, 1, 20000);
  camera.up.copy(Z);
  const controls = new OrbitControls(camera, canvas);
  controls.enablePan = true;
  controls.maxPolarAngle = Math.PI * 0.495;
  const light = new T.DirectionalLight(0xffedd5, 2.45);
  light.castShadow = true;
  light.shadow.mapSize.set(1024, 1024);
  light.shadow.bias = -0.00035;
  const fill = new T.DirectionalLight(0xe2f3ff, 1.08);
  fill.position.set(4, 1, 3);
  scene.add(new T.HemisphereLight(0xfff5e3, 0xe3eeff, 1.43), light, light.target, fill);
  let rig = null,
    draw = null,
    station = null,
    framing,
    disposed = false,
    manual = false,
    updating = false;
  let invalidate = 0;
  const render = () => {
    if (!disposed && !updating && canvas.clientWidth && canvas.clientHeight) renderer.render(scene, camera);
  };
  function request() {
    if (!updating && !invalidate)
      invalidate = requestAnimationFrame(() => {
        invalidate = 0;
        render();
      });
  }
  function frame() {
    if (!framing || !canvas.clientWidth || !canvas.clientHeight) return;
    const [target, span, dir] = framing;
    const distance = span * Math.max(1, 1.3 / camera.aspect);
    if (!manual) {
      updating = true;
      camera.near = Math.max(0.1, distance * 0.005);
      camera.far = distance * 36;
      controls.minDistance = distance * 0.12;
      controls.maxDistance = distance * 8;
      camera.position.copy(dir).normalize().multiplyScalar(distance).add(target);
      camera.updateProjectionMatrix();
      controls.target.copy(target);
      controls.update();
      updating = false;
    }
    light.position.copy(target).addScaledVector(V(-0.85, -1.2, 2), span);
    light.target.position.copy(target);
    const range = span * 1.13;
    Object.assign(light.shadow.camera, {
      left: -range,
      right: range,
      top: range,
      bottom: -range,
      near: 1,
      far: span * 7,
    });
    light.shadow.normalBias = 0.00065 * span;
    light.shadow.camera.updateProjectionMatrix();
    render();
  }
  function resize() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h || disposed) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    frame();
  }
  const observer = new ResizeObserver(resize);
  observer.observe(canvas);
  controls.addEventListener("change", request);
  controls.addEventListener("start", () => {
    manual = true;
    onPause();
  });
  const ray = new T.Raycaster();
  let down = null;
  function pick(e) {
    if (!rig?.group.visible) return null;
    const box = canvas.getBoundingClientRect();
    ray.setFromCamera(
      { x: (2 * (e.clientX - box.left)) / box.width - 1, y: 1 - (2 * (e.clientY - box.top)) / box.height },
      camera,
    );
    const hit = ray
      .intersectObjects(rig.group.children, true)
      .find((h) => h.object.visible && h.object.userData.id);
    return hit?.object.userData.id;
  }
  const events = new AbortController();
  const listen = (type, handler) => canvas.addEventListener(type, handler, { signal: events.signal });
  listen("pointerdown", (e) => (down = [e.clientX, e.clientY]));
  listen("pointerup", (e) => {
    if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 5) {
      const id = pick(e);
      if (id) onPick(id);
    }
    down = null;
  });
  listen("pointermove", (e) => {
    if (!e.buttons && rig?.group.visible) onHover(pick(e));
  });
  listen("pointerleave", () => onHover(null));
  const release = (g) =>
    g.traverse((obj) => {
      obj.geometry?.dispose();
      if (obj.isInstancedMesh) obj.dispose();
    });
  function resetStation() {
    if (station) {
      station.clear();
      scene.remove(station.root);
      release(station.root);
      station = null;
    }
    if (rig) rig.group.visible = false;
  }
  return {
    show(context) {
      const { mode, part, layout, pass, entry, delta } = context;
      resetStation();
      if (mode !== "bench" || canvas.dataset.scene !== "bench") manual = false;
      if (mode === "cut" || mode === "drill") {
        const root = kit.group(scene);
        try {
          station =
            mode === "cut"
              ? cuttingStation(root, kit, layout, pass)
              : boringStation(root, kit, part, entry, drillTravel);
        } catch (e) {
          scene.remove(root);
          release(root);
          throw e;
        }
        station.root = root;
        draw = station.update;
      } else {
        if (!rig) {
          rig = pieceScene(data.parts, data.meshes, kit);
          scene.add(rig.group);
        }
        rig.group.visible = true;
        draw = rig.select(part, mode === "fit", delta);
      }
      canvas.dataset.scene = mode;
      canvas.dataset.owner = part.id;
      canvas.dataset.tool =
        mode === "cut" ? "saw" : mode === "drill" ? (entry.jig ? "locator" : "drill") : "assembly";
      framing = null;
      resize();
    },
    seek(t) {
      if (!draw || disposed) return;
      framing = draw(t);
      frame();
    },
    reset() {
      manual = false;
      frame();
    },
    dispose() {
      disposed = true;
      observer.disconnect();
      events.abort();
      controls.dispose();
      cancelAnimationFrame(invalidate);
      resetStation();
      rig?.clear();
      release(scene);
      light.shadow.dispose();
      for (const resource of resources) resource.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
    },
  };
}
