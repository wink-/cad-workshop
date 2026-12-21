// Pure PBR material resolver, deterministic wood grain generator, and box UV aligner.
// Safe to import in Node.js (no Three.js or DOM required for pure helpers).

const WOOD_TOKENS = new Set([
  "wood",
  "cabinet",
  "deck",
  "decks",
  "arm",
  "arms",
  "return",
  "returns",
  "rail",
  "rail0",
  "rail1",
  "rails",
  "post",
  "posts",
  "leg",
  "legs",
  "runner",
  "runners",
  "filler",
  "fillers",
  "brace",
  "braces",
  "tie",
  "ties",
  "saddle",
  "joist",
  "rim",
  "header",
  "king",
  "jack",
  "rafter",
  "lookout",
  "door",
  "shelf",
  "apron",
  "frame",
  "panel",
  "gable",
]);

const METAL_TOKENS = new Set([
  "screw",
  "washer",
  "bearing",
  "hardware",
  "caster",
  "mount",
  "mounts",
  "steel",
  "metal",
  "profile",
  "bolt",
  "pin",
  "axle",
  "bracket",
  "plate",
]);

const RUBBER_TOKENS = new Set(["wheel", "wheels", "tire", "tires", "rubber"]);

const ROLE_DEFAULT_HEX = {
  base: "#404e5e",
  lid: "#5a697d",
  panel: "#ed6827",
  coupon: "#e7742c",
  part: "#8b9aa3",
  profile: "#9eb0ba",
  custom: "#62a3ad",
  cabinet: "#d6a26c",
  wood: "#c89762",
  wall: "#d9dfd6",
  gable: "#d0d8ce",
  roof: "#466678",
  floor: "#909b9e",
  window: "#53b2cb",
  glazing: "#53b2cb",
  door: "#bf8155",
  model: "#7ca2ad",
  screw: "#b87a4b",
  washer: "#89949f",
  bearing: "#9fb0c2",
  hardware: "#7c8996",
  clash: "#eb412a",
  "roof-zone": "#305c66",
  "floor-zone": "#5e7a82",
  header: "#d16e36",
  king: "#e08042",
  jack: "#eb9659",
  rafter: "#458f8c",
  lookout: "#549e9c",
  joist: "#bd8a5c",
  rim: "#a6704c",
  keepout: "#e05729",
  prop: "#ed8619",
};

const PAINT_SHEEN_ROUGHNESS = {
  matte: 0.78,
  satin: 0.44,
  gloss: 0.2,
};

const CLASH_REF_RGB = [
  [235, 65, 42], // motion.js conflict highlight
  [245, 61, 36], // viewer.js palette clash
];

const clamp01 = (v) => Math.max(0, Math.min(1, v));

const toHex2 = (byte) =>
  Math.max(0, Math.min(255, Math.round(byte)))
    .toString(16)
    .padStart(2, "0");

export function rgbToHex(rgb) {
  return `#${toHex2(rgb[0])}${toHex2(rgb[1])}${toHex2(rgb[2])}`;
}

export function hexToRgb(hex) {
  if (typeof hex !== "string") return null;
  const s = hex.trim().replace(/^#/, "");
  if (/^[0-9a-f]{3}$/i.test(s)) {
    return [
      parseInt(s[0] + s[0], 16),
      parseInt(s[1] + s[1], 16),
      parseInt(s[2] + s[2], 16),
    ];
  }
  if (/^[0-9a-f]{6}$/i.test(s)) {
    return [
      parseInt(s.slice(0, 2), 16),
      parseInt(s.slice(2, 4), 16),
      parseInt(s.slice(4, 6), 16),
    ];
  }
  return null;
}

export function normalizeColorRgb(color) {
  if (typeof color === "string") return hexToRgb(color);
  if (Array.isArray(color) && color.length >= 3) {
    const vals = [Number(color[0]), Number(color[1]), Number(color[2])];
    if (!vals.every(Number.isFinite)) return null;
    const scale = vals.some((v) => v > 1.001) ? 1 : 255;
    return vals.map((v) => Math.max(0, Math.min(255, Math.round(v * scale))));
  }
  return null;
}

export function normalizeColorHex(color, fallback = "#c8b090") {
  const rgb = normalizeColorRgb(color);
  return rgb ? rgbToHex(rgb) : fallback;
}

export function isClashColor(color) {
  const rgb = normalizeColorRgb(color);
  if (!rgb) return false;
  return CLASH_REF_RGB.some(
    (ref) =>
      Math.abs(rgb[0] - ref[0]) <= 3 &&
      Math.abs(rgb[1] - ref[1]) <= 3 &&
      Math.abs(rgb[2] - ref[2]) <= 3,
  );
}

function isWarmWoodRgb(rgb) {
  if (!rgb) return false;
  const [r, g, b] = rgb;
  if (r < 120 || g < 70) return false;
  return r > g && g > b && r - b >= 45 && g - b >= 20;
}

function tokenize(...values) {
  const out = new Set();
  for (const val of values) {
    if (!val) continue;
    for (const tok of String(val).toLowerCase().split(/[^a-z0-9]+/)) {
      if (tok) out.add(tok);
    }
  }
  return out;
}

function hasAny(tokens, target) {
  for (const t of tokens) {
    if (target.has(t)) return true;
  }
  return false;
}

export function resolveMaterialSpec(body = {}, kind = "", appearance = null) {
  const role = String(body?.role || "").toLowerCase();
  const group = String(body?.group || "").toLowerCase();
  const baseRole = role.split("-")[0];
  const kindLow = String(kind || "").toLowerCase();
  const roleTokens = tokenize(role, baseRole, group);

  // Authoritative clash override: never mute or hide collisions.
  if (role === "clash" || baseRole === "clash" || body?.clash === true || isClashColor(body?.color)) {
    return {
      category: "clash",
      colorHex: "#eb412a",
      emissiveHex: "#c92a1a",
      emissiveIntensity: 0.42,
      roughness: 0.35,
      metalness: 0.05,
      clearcoat: 0.0,
      clearcoatRoughness: 0.4,
      transparent: false,
      opacity: 1.0,
      depthWrite: true,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: false,
    };
  }

  const fallbackHex =
    ROLE_DEFAULT_HEX[role] ||
    ROLE_DEFAULT_HEX[baseRole] ||
    ROLE_DEFAULT_HEX[kindLow] ||
    "#c8b090";
  const colorHex = normalizeColorHex(body?.color, fallbackHex);
  const rgb = hexToRgb(colorHex) || [200, 176, 144];

  if (role === "keepout" || baseRole === "keepout") {
    return {
      category: "keepout",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness: 0.55,
      metalness: 0.0,
      clearcoat: 0.0,
      clearcoatRoughness: 0.5,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: true,
    };
  }

  if (role === "window" || role === "glazing" || baseRole === "window" || baseRole === "glazing") {
    return {
      category: "glazing",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness: 0.1,
      metalness: 0.05,
      clearcoat: 0.8,
      clearcoatRoughness: 0.08,
      transparent: true,
      opacity: 0.42,
      depthWrite: false,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: false,
    };
  }

  if (role === "prop" || baseRole === "prop") {
    return {
      category: "prop",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness: 0.42,
      metalness: 0.1,
      clearcoat: 0.18,
      clearcoatRoughness: 0.32,
      transparent: false,
      opacity: 1.0,
      depthWrite: true,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: false,
    };
  }

  if (hasAny(roleTokens, RUBBER_TOKENS) || body?.kind === "wheel") {
    return {
      category: "rubber",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness: 0.72,
      metalness: 0.12,
      clearcoat: 0.0,
      clearcoatRoughness: 0.6,
      transparent: false,
      opacity: 1.0,
      depthWrite: true,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: false,
    };
  }

  if (hasAny(roleTokens, METAL_TOKENS) || kindLow === "part" || kindLow === "profile") {
    return {
      category: "metal",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness: 0.32,
      metalness: 0.78,
      clearcoat: 0.0,
      clearcoatRoughness: 0.3,
      transparent: false,
      opacity: 1.0,
      depthWrite: true,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: false,
    };
  }

  const isWoodHue = isWarmWoodRgb(rgb) || (rgb[0] > rgb[2] + 15 && rgb[1] > rgb[2]);
  const isWoodCandidate =
    kindLow === "wood" ||
    kindLow === "cabinet" ||
    hasAny(roleTokens, WOOD_TOKENS) ||
    ((role === "model" || role === "") && isWarmWoodRgb(rgb));

  const finish = String(appearance?.finish || "").toLowerCase();
  if (isWoodCandidate && finish.startsWith("painted")) {
    const sheen =
      String(appearance?.sheen || "").toLowerCase() ||
      (finish.includes("gloss") ? "gloss" : finish.includes("satin") ? "satin" : "matte");
    const roughness = PAINT_SHEEN_ROUGHNESS[sheen] ?? 0.56;
    return {
      category: "painted",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness,
      metalness: 0.02,
      clearcoat: sheen === "gloss" ? 0.45 : sheen === "satin" ? 0.14 : 0.0,
      clearcoatRoughness: sheen === "gloss" ? 0.14 : 0.35,
      transparent: false,
      opacity: 1.0,
      depthWrite: true,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: false,
    };
  }

  // Cool blue/teal/green or neutral gray/white panels in wood assemblies read as painted/laminate, not bare wood grain.
  if (isWoodCandidate && !isWoodHue) {
    return {
      category: "painted",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness: 0.46,
      metalness: 0.02,
      clearcoat: 0.12,
      clearcoatRoughness: 0.36,
      transparent: false,
      opacity: 1.0,
      depthWrite: true,
      grain: false,
      grainContrast: 0.0,
      wireframeAccent: false,
    };
  }

  if (isWoodCandidate) {
    const luma = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255;
    const isLightPly = luma > 0.68 || group === "decks";
    const isDarkRail = luma < 0.48 || group.startsWith("rail");
    return {
      category: "wood",
      colorHex,
      emissiveHex: "#000000",
      emissiveIntensity: 0.0,
      roughness: isLightPly ? 0.5 : isDarkRail ? 0.56 : 0.53,
      metalness: 0.0,
      clearcoat: isLightPly ? 0.14 : 0.12,
      clearcoatRoughness: isLightPly ? 0.36 : 0.42,
      transparent: false,
      opacity: 1.0,
      depthWrite: true,
      grain: true,
      grainContrast: isLightPly ? 0.08 : isDarkRail ? 0.15 : 0.11,
      wireframeAccent: false,
    };
  }

  const isRoof = role.includes("roof");
  return {
    category: "solid",
    colorHex,
    emissiveHex: "#000000",
    emissiveIntensity: 0.0,
    roughness: isRoof ? 0.72 : 0.6,
    metalness: isRoof ? 0.15 : 0.04,
    clearcoat: 0.0,
    clearcoatRoughness: 0.5,
    transparent: false,
    opacity: 1.0,
    depthWrite: true,
    grain: false,
    grainContrast: 0.0,
    wireframeAccent: false,
  };
}

export function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function hashString(text) {
  let h = 2166136261 >>> 0;
  const s = String(text || "");
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h >>> 0;
}

// Project box UVs with U aligned along the body's longest bounding-box axis.
// Positions are flat non-indexed triangle coordinates [x0, y0, z0, ...].
export function computeAlignedBoxUVs(positions, repeatsPerUnit = 1.8) {
  const count = Math.floor(positions.length / 3);
  const uvs = new Float32Array(count * 2);
  if (count === 0) return uvs;

  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < count; i++) {
    for (let k = 0; k < 3; k++) {
      const v = positions[i * 3 + k];
      if (v < min[k]) min[k] = v;
      if (v > max[k]) max[k] = v;
    }
  }
  const span = [max[0] - min[0], max[1] - min[1], max[2] - min[2]];
  let longest = 0;
  if (span[1] >= span[0] && span[1] >= span[2]) longest = 1;
  else if (span[2] >= span[0] && span[2] >= span[1]) longest = 2;

  const others = [0, 1, 2].filter((k) => k !== longest);

  for (let tri = 0; tri + 2 < count; tri += 3) {
    const i0 = tri * 3;
    const i1 = (tri + 1) * 3;
    const i2 = (tri + 2) * 3;
    const ux = positions[i1] - positions[i0];
    const uy = positions[i1 + 1] - positions[i0 + 1];
    const uz = positions[i1 + 2] - positions[i0 + 2];
    const vx = positions[i2] - positions[i0];
    const vy = positions[i2 + 1] - positions[i0 + 1];
    const vz = positions[i2 + 2] - positions[i0 + 2];
    const nx = Math.abs(uy * vz - uz * vy);
    const ny = Math.abs(uz * vx - ux * vz);
    const nz = Math.abs(ux * vy - uy * vx);
    const dom = nx >= ny && nx >= nz ? 0 : ny >= nx && ny >= nz ? 1 : 2;

    let uAxis = longest;
    let vAxis = others[0] === dom ? others[1] : others[0];
    if (dom === longest) {
      uAxis = others[0];
      vAxis = others[1];
    }

    for (let k = 0; k < 3; k++) {
      const vi = tri + k;
      uvs[vi * 2] = (positions[vi * 3 + uAxis] - min[uAxis]) * repeatsPerUnit;
      uvs[vi * 2 + 1] = (positions[vi * 3 + vAxis] - min[vAxis]) * repeatsPerUnit;
    }
  }
  return uvs;
}

export function createWoodTextureSet(THREE, baseHex, opts = {}, cache = null) {
  const contrast = Number.isFinite(opts.contrast) ? opts.contrast : 0.17;
  const size = 512;
  const key = `${baseHex.toLowerCase()}|${contrast.toFixed(3)}|${size}`;
  if (cache?.has(key)) return cache.get(key);
  if (typeof document === "undefined") return null;

  const base = hexToRgb(baseHex) || [216, 172, 117];
  const rand = mulberry32(hashString(key));

  const albedoCanvas = document.createElement("canvas");
  const bumpCanvas = document.createElement("canvas");
  albedoCanvas.width = bumpCanvas.width = size;
  albedoCanvas.height = bumpCanvas.height = size;
  const actx = albedoCanvas.getContext("2d");
  const bctx = bumpCanvas.getContext("2d");
  if (!actx || !bctx) return null;

  const aImg = actx.createImageData(size, size);
  const bImg = bctx.createImageData(size, size);
  const aData = aImg.data;
  const bData = bImg.data;

  const phaseA = rand() * Math.PI * 2;
  const phaseB = rand() * Math.PI * 2;
  const rowBias = new Float32Array(size);
  const rowFreq = new Float32Array(size);
  for (let y = 0; y < size; y++) {
    rowBias[y] = (rand() - 0.5) * 0.35;
    rowFreq[y] = 0.04 + rand() * 0.05;
  }

  for (let y = 0; y < size; y++) {
    const yf = y / size;
    for (let x = 0; x < size; x++) {
      const xf = x / size;
      // Seamless periodic grain running along U (horizontal X), gentle straighter cathedral figure.
      const warp =
        Math.sin(xf * Math.PI * 2 + phaseA) * 0.01 +
        Math.sin(xf * Math.PI * 4 + phaseB) * 0.004;
      const ringArg = (yf + warp) * 10.0 * Math.PI * 2;
      const rings = 0.5 + 0.5 * Math.sin(ringArg + Math.sin(yf * 4 * Math.PI * 2) * 0.7);
      const fiber =
        0.5 +
        0.5 * Math.sin(x * rowFreq[y] * 0.5 + y * 1.9 + phaseA) * 0.35 +
        0.25 * Math.cos((xf * 4 + yf * 42) * Math.PI * 2);
      const fine = (rand() - 0.5) * 0.1;
      const shade = clamp01(0.5 + (rings - 0.5) * 0.42 + (fiber - 0.5) * 0.28 + rowBias[y] * 0.75 + fine);
      const mul = 1 + (shade - 0.5) * 2 * contrast;
      const idx = (y * size + x) * 4;
      aData[idx] = Math.max(0, Math.min(255, Math.round(base[0] * mul)));
      aData[idx + 1] = Math.max(0, Math.min(255, Math.round(base[1] * (mul * 0.99 + 0.01))));
      aData[idx + 2] = Math.max(0, Math.min(255, Math.round(base[2] * (mul * 0.96 + 0.02))));
      aData[idx + 3] = 255;

      const bump = Math.max(0, Math.min(255, Math.round(shade * 255)));
      bData[idx] = bData[idx + 1] = bData[idx + 2] = bump;
      bData[idx + 3] = 255;
    }
  }
  actx.putImageData(aImg, 0, 0);
  bctx.putImageData(bImg, 0, 0);

  const map = new THREE.CanvasTexture(albedoCanvas);
  map.wrapS = map.wrapT = THREE.RepeatWrapping;
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 4;
  map.needsUpdate = true;

  const bumpMap = new THREE.CanvasTexture(bumpCanvas);
  bumpMap.wrapS = bumpMap.wrapT = THREE.RepeatWrapping;
  bumpMap.colorSpace = THREE.NoColorSpace;
  bumpMap.anisotropy = 4;
  bumpMap.needsUpdate = true;

  const set = { map, bumpMap };
  if (cache) cache.set(key, set);
  return set;
}

export function createContactShadowTexture(THREE) {
  if (typeof document === "undefined") return null;
  const size = 256;
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const g = ctx.createRadialGradient(
    size / 2,
    size / 2,
    size * 0.04,
    size / 2,
    size / 2,
    size * 0.48,
  );
  g.addColorStop(0, "rgba(28, 34, 30, 0.24)");
  g.addColorStop(0.55, "rgba(28, 34, 30, 0.09)");
  g.addColorStop(1, "rgba(28, 34, 30, 0.0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}
