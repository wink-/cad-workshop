// Browser-native Three.js PBR Studio renderer (local/offline, zero CDN, Z-up mm).

import * as THREE from "../vendor/three.module.min.js";
import { OrbitControls } from "../vendor/OrbitControls.js";
import { RoomEnvironment } from "../vendor/RoomEnvironment.js";
import {
  computeAlignedBoxUVs,
  createContactShadowTexture,
  createWoodTextureSet,
  resolveMaterialSpec,
} from "./studio-materials.js";

const MM_TO_M = 0.001;
const DEG = Math.PI / 180;
const PRESETS = {
  hero: [0.6, -1.0, 0.44],
  iso: [0.56, -0.84, 0.68],
  front: [0.0, -1.0, 0.0],
  back: [0.0, 1.0, 0.0],
  side: [1.0, 0.0, 0.0],
  right: [1.0, 0.0, 0.0],
  top: [0.0, -0.002, 1.0],
};

const LIGHTING_MOODS = {
  studio: {
    bg: "#eef1ec",
    keyColor: "#fff4e4",
    keyInt: 2.35,
    fillColor: "#d6e6ff",
    fillInt: 0.62,
    rimColor: "#fff8eb",
    rimInt: 0.58,
    hemiSky: "#fafcf9",
    hemiGround: "#cfc6b8",
    hemiInt: 0.36,
    envInt: 0.42,
    exposure: 1.04,
  },
  warm: {
    bg: "#f2efe9",
    keyColor: "#ffe8c8",
    keyInt: 2.45,
    fillColor: "#dde6f5",
    fillInt: 0.54,
    rimColor: "#fff0d6",
    rimInt: 0.55,
    hemiSky: "#fff9ef",
    hemiGround: "#c7baa4",
    hemiInt: 0.34,
    envInt: 0.38,
    exposure: 1.05,
  },
  bright: {
    bg: "#f5f7f5",
    keyColor: "#ffffff",
    keyInt: 2.5,
    fillColor: "#e6f0ff",
    fillInt: 0.72,
    rimColor: "#ffffff",
    rimInt: 0.64,
    hemiSky: "#ffffff",
    hemiGround: "#d9dad4",
    hemiInt: 0.46,
    envInt: 0.5,
    exposure: 1.06,
  },
};

export function swapCanvas(oldCanvas, attrs = {}) {
  const next = document.createElement("canvas");
  if (oldCanvas?.id) next.id = oldCanvas.id;
  if (oldCanvas?.className) next.className = oldCanvas.className;
  const aria = oldCanvas?.getAttribute?.("aria-label");
  if (aria) next.setAttribute("aria-label", aria);
  if (oldCanvas?.hasAttribute?.("tabindex")) {
    next.setAttribute("tabindex", oldCanvas.getAttribute("tabindex") || "0");
  }
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined) continue;
    next.setAttribute(k, String(v));
  }
  oldCanvas?.replaceWith?.(next);
  return next;
}

function buildPositionsArray(body) {
  const pts = body?.points || [];
  const faces = body?.faces || [];
  let triCount = 0;
  for (const f of faces) {
    if (Array.isArray(f) && f.length >= 3) triCount++;
  }
  const pos = new Float32Array(triCount * 9);
  let w = 0;
  for (const f of faces) {
    if (!Array.isArray(f) || f.length < 3) continue;
    for (let k = 0; k < 3; k++) {
      const p = pts[f[k]];
      if (!p) {
        pos[w++] = 0;
        pos[w++] = 0;
        pos[w++] = 0;
      } else {
        pos[w++] = (Number(p[0]) || 0) * MM_TO_M;
        pos[w++] = (Number(p[1]) || 0) * MM_TO_M;
        pos[w++] = (Number(p[2]) || 0) * MM_TO_M;
      }
    }
  }
  return pos;
}

function computeCreasedNormals(positions, creaseDeg = 32) {
  const vCount = Math.floor(positions.length / 3);
  const normals = new Float32Array(positions.length);
  if (vCount === 0) return normals;

  const faceNormals = new Float32Array(vCount);
  const triCount = Math.floor(vCount / 3);
  const buckets = new Map();
  const invTol = 1e4; // 0.1 mm quantization key

  for (let t = 0; t < triCount; t++) {
    const i0 = t * 9;
    const ax = positions[i0 + 3] - positions[i0];
    const ay = positions[i0 + 4] - positions[i0 + 1];
    const az = positions[i0 + 5] - positions[i0 + 2];
    const bx = positions[i0 + 6] - positions[i0];
    const by = positions[i0 + 7] - positions[i0 + 1];
    const bz = positions[i0 + 8] - positions[i0 + 2];
    let nx = ay * bz - az * by;
    let ny = az * bx - ax * bz;
    let nz = ax * by - ay * bx;
    const len = Math.hypot(nx, ny, nz) || 1;
    nx /= len;
    ny /= len;
    nz /= len;
    faceNormals[t * 3] = nx;
    faceNormals[t * 3 + 1] = ny;
    faceNormals[t * 3 + 2] = nz;

    for (let k = 0; k < 3; k++) {
      const vi = t * 3 + k;
      const px = positions[vi * 3];
      const py = positions[vi * 3 + 1];
      const pz = positions[vi * 3 + 2];
      const key = `${Math.round(px * invTol)},${Math.round(py * invTol)},${Math.round(pz * invTol)}`;
      let list = buckets.get(key);
      if (!list) {
        list = [];
        buckets.set(key, list);
      }
      list.push(t);
    }
  }

  const cosThresh = Math.cos(creaseDeg * DEG);
  for (let t = 0; t < triCount; t++) {
    const fnx = faceNormals[t * 3];
    const fny = faceNormals[t * 3 + 1];
    const fnz = faceNormals[t * 3 + 2];
    for (let k = 0; k < 3; k++) {
      const vi = t * 3 + k;
      const key = `${Math.round(positions[vi * 3] * invTol)},${Math.round(positions[vi * 3 + 1] * invTol)},${Math.round(positions[vi * 3 + 2] * invTol)}`;
      const adj = buckets.get(key);
      let sx = 0;
      let sy = 0;
      let sz = 0;
      if (adj && adj.length > 1) {
        for (let j = 0; j < adj.length; j++) {
          const ot = adj[j];
          const onx = faceNormals[ot * 3];
          const ony = faceNormals[ot * 3 + 1];
          const onz = faceNormals[ot * 3 + 2];
          if (fnx * onx + fny * ony + fnz * onz >= cosThresh) {
            sx += onx;
            sy += ony;
            sz += onz;
          }
        }
      } else {
        sx = fnx;
        sy = fny;
        sz = fnz;
      }
      const sl = Math.hypot(sx, sy, sz) || 1;
      normals[vi * 3] = sx / sl;
      normals[vi * 3 + 1] = sy / sl;
      normals[vi * 3 + 2] = sz / sl;
    }
  }
  return normals;
}

function makeBoundsMm(list) {
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  let count = 0;
  for (const s of list) {
    if (s?.cartExcluded) continue;
    for (const p of s?.points || []) {
      if (!p || p.length < 3 || !Number.isFinite(p[0] + p[1] + p[2])) continue;
      count++;
      for (let j = 0; j < 3; j++) {
        if (p[j] < min[j]) min[j] = p[j];
        if (p[j] > max[j]) max[j] = p[j];
      }
    }
  }
  if (!count) {
    return {
      min: [-0.5, -0.5, 0],
      max: [0.5, 0.5, 1],
      minMm: [-500, -500, 0],
      maxMm: [500, 500, 1000],
      center: [0, 0, 0.5],
      radius: 0.866,
    };
  }
  const minM = min.map((v) => v * MM_TO_M);
  const maxM = max.map((v) => v * MM_TO_M);
  const center = [0, 1, 2].map((j) => (minM[j] + maxM[j]) / 2);
  const radius = Math.max(
    0.02,
    Math.hypot(maxM[0] - minM[0], maxM[1] - minM[1], maxM[2] - minM[2]) * 0.5,
  );
  return { min: minM, max: maxM, minMm: min, maxMm: max, center, radius };
}

function computeBodyShiftM(body, centerMm) {
  if (Array.isArray(body?.offset) && body.offset.length >= 3) {
    return [
      (Number(body.offset[0]) || 0) * MM_TO_M,
      (Number(body.offset[1]) || 0) * MM_TO_M,
      (Number(body.offset[2]) || 0) * MM_TO_M,
    ];
  }
  const pts = body?.points || [];
  if (!pts.length) return [0, 0, 0];
  const sum = [0, 0, 0];
  for (const p of pts) {
    sum[0] += p[0] || 0;
    sum[1] += p[1] || 0;
    sum[2] += p[2] || 0;
  }
  return [
    (sum[0] / pts.length - centerMm[0]) * 0.55 * MM_TO_M,
    (sum[1] / pts.length - centerMm[1]) * 0.55 * MM_TO_M,
    (sum[2] / pts.length - centerMm[2]) * 0.55 * MM_TO_M,
  ];
}

function nextFrameTick(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function gcd(a, b) {
  return b ? gcd(b, a % b) : a;
}

function fmtIn(mm, quote = true) {
  const inc = mm / 25.4;
  const ai = Math.abs(inc);
  const s16 = Math.round(ai * 16);
  const ex = Math.abs(ai - s16 / 16) < 0.004;
  const neg = inc < 0 && s16 > 0 ? "-" : "";
  const w = Math.floor(s16 / 16);
  const r = s16 % 16;
  const t =
    (ex ? "" : "~") +
    neg +
    (r ? `${w > 0 ? w + "-" : ""}${r / gcd(r, 16)}/${16 / gcd(r, 16)}` : w);
  return quote ? t + '"' : t;
}

export function createStudioView(canvas, bodies, kind, interactive = true, opts = {}) {
  const list = Array.isArray(bodies) ? bodies : [];
  const opt = opts || {};

  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: false,
    preserveDrawingBuffer: true,
    powerPreference: "high-performance",
  });
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.AgXToneMapping;
  renderer.toneMappingExposure = LIGHTING_MOODS.studio.exposure;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.localClippingEnabled = true;

  const scene = new THREE.Scene();
  const moodKeyInitial = LIGHTING_MOODS[opt.lighting] ? opt.lighting : "studio";
  let moodName = moodKeyInitial;
  let mood = LIGHTING_MOODS[moodName];
  scene.background = new THREE.Color(mood.bg);

  const pmrem = new THREE.PMREMGenerator(renderer);
  const roomEnv = new RoomEnvironment();
  const envTarget = pmrem.fromScene(roomEnv, 0.04);
  scene.environment = envTarget.texture;
  scene.environmentIntensity = mood.envInt;
  roomEnv.dispose();

  const textureCache = new Map();
  const materialCache = new Map();
  const contactTex = createContactShadowTexture(THREE);

  const baseBounds = makeBoundsMm(list);
  const sweptBounds = (() => {
    const mb = opt.motionBounds;
    if (mb && Array.isArray(mb.min) && Array.isArray(mb.max)) {
      const min = mb.min.map((v) => v * MM_TO_M);
      const max = mb.max.map((v) => v * MM_TO_M);
      const center = [0, 1, 2].map((j) => (min[j] + max[j]) / 2);
      const radius = Math.max(
        0.02,
        Math.hypot(max[0] - min[0], max[1] - min[1], max[2] - min[2]) * 0.5,
      );
      return { min, max, minMm: mb.min, maxMm: mb.max, center, radius };
    }
    return baseBounds;
  })();

  const floorZ = Math.min(0, sweptBounds.min[2]) === 0 && sweptBounds.min[2] >= -0.005
    ? sweptBounds.min[2]
    : sweptBounds.min[2];
  const R = sweptBounds.radius;
  scene.fog = new THREE.Fog(mood.bg, R * 6.5, R * 18.0);

  const camera = new THREE.PerspectiveCamera(32, 16 / 9, Math.max(0.002, R * 0.01), Math.max(25, R * 40));
  camera.up.set(0, 0, 1);

  const controls = interactive ? new OrbitControls(camera, canvas) : null;
  if (controls) {
    controls.enableDamping = false;
    controls.enablePan = true;
    controls.enableZoom = true;
    controls.screenSpacePanning = true;
    controls.minDistance = Math.max(0.05, R * 0.35);
    controls.maxDistance = Math.max(6, R * 10);
  }

  // Three-point studio lighting + hemisphere fill scaled to assembly radius.
  const hemi = new THREE.HemisphereLight(mood.hemiSky, mood.hemiGround, mood.hemiInt);
  hemi.position.set(0, 0, R * 5);
  scene.add(hemi);

  const keyLight = new THREE.DirectionalLight(mood.keyColor, mood.keyInt);
  keyLight.castShadow = true;
  keyLight.shadow.mapSize.set(2048, 2048);
  const shadowSpan = Math.max(0.4, R * 1.85);
  keyLight.shadow.camera.left = -shadowSpan;
  keyLight.shadow.camera.right = shadowSpan;
  keyLight.shadow.camera.top = shadowSpan;
  keyLight.shadow.camera.bottom = -shadowSpan;
  keyLight.shadow.camera.near = Math.max(0.05, R * 0.25);
  keyLight.shadow.camera.far = Math.max(8, R * 10);
  keyLight.shadow.bias = -0.0004;
  keyLight.shadow.normalBias = Math.max(0.001, R * 0.012);
  keyLight.target.position.set(...sweptBounds.center);
  keyLight.position.set(
    sweptBounds.center[0] + R * 2.1,
    sweptBounds.center[1] - R * 2.5,
    sweptBounds.center[2] + R * 3.4,
  );
  scene.add(keyLight, keyLight.target);

  const fillLight = new THREE.DirectionalLight(mood.fillColor, mood.fillInt);
  fillLight.position.set(
    sweptBounds.center[0] - R * 2.6,
    sweptBounds.center[1] - R * 1.4,
    sweptBounds.center[2] + R * 1.7,
  );
  scene.add(fillLight);

  const rimLight = new THREE.DirectionalLight(mood.rimColor, mood.rimInt);
  rimLight.position.set(
    sweptBounds.center[0] - R * 0.4,
    sweptBounds.center[1] + R * 2.9,
    sweptBounds.center[2] + R * 2.2,
  );
  scene.add(rimLight);

  // Seamless cyclorama shadow receiver + soft radial contact shadow.
  const floorGeo = new THREE.PlaneGeometry(R * 36, R * 36);
  const floorMat = new THREE.ShadowMaterial({
    color: "#1e2420",
    opacity: 0.16,
  });
  const floorMesh = new THREE.Mesh(floorGeo, floorMat);
  floorMesh.position.set(sweptBounds.center[0], sweptBounds.center[1], floorZ - 0.0005);
  floorMesh.receiveShadow = true;
  floorMesh.name = "__studio_floor";
  scene.add(floorMesh);

  const contactGeo = new THREE.PlaneGeometry(1, 1);
  const contactMat = contactTex
    ? new THREE.MeshBasicMaterial({
        map: contactTex,
        transparent: true,
        depthWrite: false,
      })
    : null;
  const contactMesh = contactMat ? new THREE.Mesh(contactGeo, contactMat) : null;
  if (contactMesh) {
    contactMesh.position.set(sweptBounds.center[0], sweptBounds.center[1], floorZ - 0.0001);
    contactMesh.scale.set(
      Math.max(0.2, (sweptBounds.max[0] - sweptBounds.min[0]) * 1.45),
      Math.max(0.2, (sweptBounds.max[1] - sweptBounds.min[1]) * 1.45),
      1,
    );
    contactMesh.name = "__studio_contact_shadow";
    scene.add(contactMesh);
  }

  let clipAxis = -1;
  let clipPercent = 50;
  let explodePct = 0;
  let showEdges = Boolean(opt.showEdges);
  let showKeepouts = true;
  let showHardware = true;
  let units = opt.units === "in" ? "in" : "mm";
  let camName = opt.defaultCamera || "hero";
  let selectedIdx = -1;
  let lastRenderMs = 0;
  let isDisposed = false;
  let rafId = 0;
  const clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 1e6);

  function getActiveClipPlanes() {
    if (clipAxis < 0) return [];
    const lo = sweptBounds.min[clipAxis];
    const hi = sweptBounds.max[clipAxis];
    const lim = lo + (hi - lo) * (clipPercent / 100);
    const n = [0, 0, 0];
    n[clipAxis] = -1;
    clipPlane.set(new THREE.Vector3(n[0], n[1], n[2]), lim);
    return [clipPlane];
  }

  function makeMaterial(spec, isSelected = false) {
    const key = [
      spec.category,
      spec.colorHex,
      spec.roughness.toFixed(2),
      spec.metalness.toFixed(2),
      spec.opacity.toFixed(2),
      spec.grain ? spec.grainContrast.toFixed(2) : "0",
      isSelected ? "sel" : "n",
    ].join("|");
    if (materialCache.has(key)) return materialCache.get(key);

    const clipPlanes = getActiveClipPlanes();
    const matOpts = {
      color: new THREE.Color(spec.colorHex),
      roughness: spec.roughness,
      metalness: spec.metalness,
      transparent: spec.transparent,
      opacity: spec.opacity,
      depthWrite: spec.depthWrite,
      clippingPlanes: clipPlanes,
      side: spec.transparent ? THREE.DoubleSide : THREE.FrontSide,
    };

    if (spec.emissiveIntensity > 0) {
      matOpts.emissive = new THREE.Color(spec.emissiveHex);
      matOpts.emissiveIntensity = spec.emissiveIntensity;
    } else if (isSelected) {
      matOpts.emissive = new THREE.Color("#0d8a78");
      matOpts.emissiveIntensity = 0.25;
    }

    if (spec.grain) {
      const texSet = createWoodTextureSet(
        THREE,
        spec.colorHex,
        { contrast: spec.grainContrast },
        textureCache,
      );
      if (texSet) {
        matOpts.map = texSet.map;
        matOpts.color = new THREE.Color("#ffffff");
        matOpts.bumpMap = texSet.bumpMap;
        matOpts.bumpScale = 0.0022;
      }
    }

    const mat =
      spec.clearcoat > 0
        ? new THREE.MeshPhysicalMaterial({
            ...matOpts,
            clearcoat: spec.clearcoat,
            clearcoatRoughness: spec.clearcoatRoughness,
          })
        : new THREE.MeshStandardMaterial(matOpts);
    materialCache.set(key, mat);
    return mat;
  }

  function updateMaterialClipPlanes() {
    const planes = getActiveClipPlanes();
    for (const mat of materialCache.values()) {
      mat.clippingPlanes = planes;
      mat.needsUpdate = true;
    }
    edgeLineMat.clippingPlanes = planes;
    keepoutLineMat.clippingPlanes = planes;
  }

  const edgeLineMat = new THREE.LineBasicMaterial({
    color: "#222b29",
    transparent: true,
    opacity: 0.48,
    clippingPlanes: [],
  });
  const keepoutLineMat = new THREE.LineBasicMaterial({
    color: "#d45a28",
    transparent: true,
    opacity: 0.72,
    clippingPlanes: [],
  });

  const assemblyGroup = new THREE.Group();
  assemblyGroup.name = "cad_assembly";
  scene.add(assemblyGroup);

  const entries = [];
  const pickableMeshes = [];
  let hasKeepouts = false;
  let hasHardware = false;
  const centerMm = baseBounds.center.map((v) => v / MM_TO_M);

  list.forEach((body, idx) => {
    if (!body?.points?.length || !body?.faces?.length) return;
    const role = String(body.role || "model").toLowerCase();
    if (role === "keepout" || role === "prop") hasKeepouts = true;
    if (role === "hardware" || role === "screw" || role === "washer" || role === "bearing") {
      hasHardware = true;
    }

    const posArr = buildPositionsArray(body);
    if (!posArr.length) return;

    const geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.BufferAttribute(posArr, 3));
    const normArr = computeCreasedNormals(posArr, body.kind === "wheel" ? 45 : 28);
    geom.setAttribute("normal", new THREE.BufferAttribute(normArr, 3));
    const uvArr = computeAlignedBoxUVs(posArr, 1.8);
    geom.setAttribute("uv", new THREE.BufferAttribute(uvArr, 2));
    geom.computeBoundingSphere();

    const spec = resolveMaterialSpec(body, kind, opt.appearance || null);
    const mat = makeMaterial(spec, false);
    const mesh = new THREE.Mesh(geom, mat);
    mesh.name = String(body.id || body.name || `part-${idx + 1}`);
    mesh.castShadow = !spec.transparent;
    mesh.receiveShadow = !spec.transparent;
    mesh.userData = {
      index: idx,
      id: body.id ?? body.name ?? String(idx + 1),
      label:
        body.label ||
        body.id ||
        body.name ||
        (body.detail ? String(body.detail).split(/\s+\/\s+/)[0].trim() : `#${idx + 1}`),
      role: String(body.role || "model"),
      detail: body.detail ? String(body.detail) : "",
    };

    const edgesGeom = new THREE.EdgesGeometry(geom, 24);
    const edgeLines = new THREE.LineSegments(
      edgesGeom,
      spec.wireframeAccent ? keepoutLineMat : edgeLineMat,
    );
    edgeLines.visible = spec.wireframeAccent ? showKeepouts : showEdges;
    edgeLines.renderOrder = spec.wireframeAccent ? 2 : 1;
    mesh.add(edgeLines);

    assemblyGroup.add(mesh);
    if (role !== "keepout") pickableMeshes.push(mesh);
    entries.push({
      body,
      idx,
      mesh,
      geom,
      edgeLines,
      spec,
      baseShift: computeBodyShiftM(body, centerMm),
      lastColorSig: JSON.stringify(body.color || null),
    });
  });

  function applyVisibilityAndExplode() {
    const sp = explodePct / 100;
    for (const entry of entries) {
      const b = entry.body;
      const role = String(b.role || "").toLowerCase();
      const hiddenByFlag =
        !b.cartFocus &&
        (b.cartExcluded ||
          b.cartHidden ||
          ((role === "keepout" || role === "prop") && !showKeepouts) ||
          (role === "hardware" && !showHardware));
      entry.mesh.visible = !hiddenByFlag;
      entry.edgeLines.visible =
        !hiddenByFlag && (entry.spec.wireframeAccent ? showKeepouts : showEdges);
      entry.mesh.position.set(
        entry.baseShift[0] * sp,
        entry.baseShift[1] * sp,
        entry.baseShift[2] * sp,
      );
    }
  }

  function applyCameraPreset(name, bounds = sweptBounds) {
    const key = PRESETS[name] ? name : "hero";
    camName = key;
    const rawDir = PRESETS[key];
    const dir = new THREE.Vector3(rawDir[0], rawDir[1], rawDir[2]).normalize();
    const target = new THREE.Vector3(...bounds.center);
    const upRef = Math.abs(dir.z) > 0.98 ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(0, 0, 1);
    const right = new THREE.Vector3().crossVectors(upRef, dir).normalize();
    const camUp = new THREE.Vector3().crossVectors(dir, right).normalize();

    const corners = [
      [bounds.min[0], bounds.min[1], bounds.min[2]],
      [bounds.max[0], bounds.min[1], bounds.min[2]],
      [bounds.min[0], bounds.max[1], bounds.min[2]],
      [bounds.max[0], bounds.max[1], bounds.min[2]],
      [bounds.min[0], bounds.min[1], bounds.max[2]],
      [bounds.max[0], bounds.min[1], bounds.max[2]],
      [bounds.min[0], bounds.max[1], bounds.max[2]],
      [bounds.max[0], bounds.max[1], bounds.max[2]],
    ];
    let minU = Infinity;
    let maxU = -Infinity;
    let minV = Infinity;
    let maxV = -Infinity;
    let minD = Infinity;
    let maxD = -Infinity;
    for (const c of corners) {
      const rel = new THREE.Vector3(c[0] - target.x, c[1] - target.y, c[2] - target.z);
      const u = rel.dot(right);
      const v = rel.dot(camUp);
      const d = rel.dot(dir);
      if (u < minU) minU = u;
      if (u > maxU) maxU = u;
      if (v < minV) minV = v;
      if (v > maxV) maxV = v;
      if (d < minD) minD = d;
      if (d > maxD) maxD = d;
    }

    const halfW = Math.max(0.02, (maxU - minU) * 0.5);
    const halfH = Math.max(0.02, (maxV - minV) * 0.5);
    const halfDepth = Math.max(0.02, (maxD - minD) * 0.5);
    const vFov = camera.fov * DEG;
    const tanV = Math.tan(vFov * 0.5);
    const tanH = tanV * Math.max(0.4, camera.aspect || 16 / 9);
    const margin = key === "hero" ? 1.12 : 1.18;
    const distV = (halfH * margin) / tanV;
    const distH = (halfW * margin) / tanH;
    const dist = Math.max(distV, distH) + halfDepth;

    const shiftU = (minU + maxU) * 0.5;
    const shiftV = (minV + maxV) * 0.5;
    target.addScaledVector(right, shiftU).addScaledVector(camUp, shiftV);

    camera.position.copy(target).addScaledVector(dir, dist);
    camera.lookAt(target);
    camera.updateProjectionMatrix();
    if (controls) {
      controls.target.copy(target);
      controls.update();
    }
  }

  function resizeToContainer() {
    if (isDisposed || canvas.isConnected === false) return false;
    const rect = canvas.getBoundingClientRect?.();
    const w = Math.max(1, Math.round(rect?.width || canvas.clientWidth || canvas.width || 640));
    const h = Math.max(1, Math.round(rect?.height || canvas.clientHeight || canvas.height || 360));
    const dpr = Math.min(globalThis.devicePixelRatio || 1, 2);
    renderer.setPixelRatio(dpr);
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    return true;
  }

  function drawSync({ syncGpu = false } = {}) {
    if (isDisposed) return 0;
    const t0 = performance.now();
    renderer.render(scene, camera);
    if (syncGpu) renderer.getContext?.()?.finish?.();
    lastRenderMs = performance.now() - t0;
    return lastRenderMs;
  }

  function scheduleDraw() {
    if (isDisposed) return;
    cancelAnimationFrame(rafId);
    rafId = requestAnimationFrame(() => drawSync());
  }

  function refreshBodyVisual(entry) {
    const posAttr = entry.geom.getAttribute("position");
    const arr = posAttr.array;
    const pts = entry.body.points || [];
    const faces = entry.body.faces || [];
    let w = 0;
    for (const f of faces) {
      if (!Array.isArray(f) || f.length < 3) continue;
      for (let k = 0; k < 3; k++) {
        const p = pts[f[k]];
        if (!p) {
          arr[w++] = 0;
          arr[w++] = 0;
          arr[w++] = 0;
        } else {
          arr[w++] = (Number(p[0]) || 0) * MM_TO_M;
          arr[w++] = (Number(p[1]) || 0) * MM_TO_M;
          arr[w++] = (Number(p[2]) || 0) * MM_TO_M;
        }
      }
    }
    posAttr.needsUpdate = true;

    const normAttr = entry.geom.getAttribute("normal");
    normAttr.array.set(computeCreasedNormals(arr, entry.body.kind === "wheel" ? 45 : 28));
    normAttr.needsUpdate = true;
    entry.geom.computeBoundingSphere();

    // Update wireframe overlay if visible so edges track animated geometry.
    if (entry.edgeLines.visible) {
      entry.edgeLines.geometry.dispose();
      entry.edgeLines.geometry = new THREE.EdgesGeometry(entry.geom, 24);
      entry.edgeDirty = false;
    } else {
      entry.edgeDirty = true;
    }

    const sig = JSON.stringify(entry.body.color || null);
    if (sig !== entry.lastColorSig) {
      entry.lastColorSig = sig;
      entry.spec = resolveMaterialSpec(entry.body, kind, opt.appearance || null);
      entry.mesh.material = makeMaterial(entry.spec, entry.idx === selectedIdx);
    }
  }

  function fmtD(s) {
    return units === "in"
      ? String(s).replace(
          /(-?\d+(?:\.\d+)?(?:\s*[×x]\s*-?\d+(?:\.\d+)?)*)\s*mm\b/g,
          (_, n) =>
            n
              .split(/\s*[×x]\s*/)
              .map((v) => fmtIn(Number(v), false))
              .join(" × ") + " in",
        )
      : String(s);
  }

  function selectInfo(idx) {
    const entry = entries.find((e) => e.idx === idx);
    if (!entry) return null;
    const u = entry.mesh.userData;
    return {
      index: idx,
      id: u.id,
      label: u.label,
      role: u.role,
      detail: fmtD(u.detail || u.label),
    };
  }

  function setSelection(nextIdx) {
    if (selectedIdx >= 0) {
      const prev = entries.find((e) => e.idx === selectedIdx);
      if (prev) prev.mesh.material = makeMaterial(prev.spec, false);
    }
    selectedIdx = nextIdx;
    if (selectedIdx >= 0) {
      const cur = entries.find((e) => e.idx === selectedIdx);
      if (cur) cur.mesh.material = makeMaterial(cur.spec, true);
    }
    opt.onSelect?.(selectedIdx >= 0 ? selectInfo(selectedIdx) : null);
  }

  const raycaster = new THREE.Raycaster();
  const pointerDownPos = { x: 0, y: 0 };
  const onPointerDown = (e) => {
    pointerDownPos.x = e.clientX;
    pointerDownPos.y = e.clientY;
  };
  const onPointerUp = (e) => {
    if (e.button !== 0 || e.shiftKey) return;
    if (Math.hypot(e.clientX - pointerDownPos.x, e.clientY - pointerDownPos.y) >= 5) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const ndc = new THREE.Vector2(
      ((e.clientX - rect.left) / rect.width) * 2 - 1,
      -((e.clientY - rect.top) / rect.height) * 2 + 1,
    );
    raycaster.setFromCamera(ndc, camera);
    const hits = raycaster.intersectObjects(
      pickableMeshes.filter((m) => m.visible),
      false,
    );
    if (hits.length) setSelection(hits[0].object.userData.index);
    else setSelection(-1);
    scheduleDraw();
  };
  const onDblClick = () => {
    applyCameraPreset("hero", sweptBounds);
    scheduleDraw();
  };
  const onControlsChange = () => {
    camName = "custom";
    scheduleDraw();
  };
  if (interactive && controls) {
    controls.addEventListener("change", onControlsChange);
    canvas.addEventListener("pointerdown", onPointerDown);
    canvas.addEventListener("pointerup", onPointerUp);
    canvas.addEventListener("dblclick", onDblClick);
  }

  const resizeObs =
    typeof ResizeObserver !== "undefined"
      ? new ResizeObserver(() => {
          if (resizeToContainer()) scheduleDraw();
        })
      : null;
  if (resizeObs) resizeObs.observe(canvas);

  applyVisibilityAndExplode();
  resizeToContainer();
  applyCameraPreset(camName, sweptBounds);
  drawSync();

  async function renderStill({
    width = 1920,
    height = 1080,
    mime = "image/png",
    cameraPreset = null,
  } = {}) {
    if (isDisposed) throw new Error("Studio viewer disposed");
    const w = Math.max(256, Math.round(Number(width) || 1920));
    const h = Math.max(256, Math.round(Number(height) || 1080));
    const prevSize = new THREE.Vector2();
    renderer.getSize(prevSize);
    const prevRatio = renderer.getPixelRatio();
    const prevAspect = camera.aspect;
    const prevCamPos = camera.position.clone();
    const prevTarget = controls ? controls.target.clone() : null;
    const prevCamName = camName;

    try {
      renderer.setPixelRatio(1);
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      if (cameraPreset && PRESETS[cameraPreset]) {
        applyCameraPreset(cameraPreset, sweptBounds);
      }
      const renderMs = drawSync({ syncGpu: true });
      const dataUrl = canvas.toDataURL(mime);
      const blob = await new Promise((resolve) =>
        canvas.toBlob((b) => resolve(b), mime),
      );
      return { dataUrl, blob, width: w, height: h, renderMs };
    } finally {
      renderer.setPixelRatio(prevRatio);
      renderer.setSize(Math.max(1, prevSize.x), Math.max(1, prevSize.y), false);
      camera.aspect = prevAspect;
      camera.position.copy(prevCamPos);
      if (controls && prevTarget) {
        controls.target.copy(prevTarget);
        controls.update();
      }
      camera.updateProjectionMatrix();
      camName = prevCamName;
      drawSync();
    }
  }

  async function recordMotionWebm({
    applyPose,
    frames = 48,
    fps = 24,
    width = 1280,
    height = 720,
    pingPong = true,
    onProgress = null,
  } = {}) {
    if (isDisposed) throw new Error("Studio viewer disposed");
    if (typeof applyPose !== "function") throw new Error("Missing applyPose callback");
    if (typeof MediaRecorder === "undefined" || typeof canvas.captureStream !== "function") {
      throw new Error("WebM recording is not supported in this browser.");
    }
    const candidates = [
      "video/webm;codecs=vp8",
      "video/webm;codecs=vp9",
      "video/webm",
    ];
    const mimeType = candidates.find((m) => MediaRecorder.isTypeSupported?.(m)) || "";
    if (!mimeType) {
      throw new Error("No supported WebM video codec found in this browser.");
    }

    const total = Math.max(2, Math.round(Number(frames) || 48));
    const rate = Math.max(6, Math.round(Number(fps) || 24));
    const w = Math.max(320, Math.round(Number(width) || 1280));
    const h = Math.max(240, Math.round(Number(height) || 720));

    const prevSize = new THREE.Vector2();
    renderer.getSize(prevSize);
    const prevRatio = renderer.getPixelRatio();
    const prevAspect = camera.aspect;
    const t0 = performance.now();

    const recCanvas = document.createElement("canvas");
    recCanvas.width = w;
    recCanvas.height = h;
    const recCtx = recCanvas.getContext("2d");
    const gl = renderer.getContext?.();
    const waitCompositorFrame = (delayMs) =>
      new Promise((resolve) =>
        requestAnimationFrame(() => setTimeout(resolve, delayMs)),
      );

    let stream = null;
    try {
      renderer.setPixelRatio(1);
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();

      // Capture via a dedicated 2D canvas with manual requestFrame + rAF yield
      // so Chromium encodes every stepped frame reliably under GPU and SwiftShader.
      const captureTarget = recCtx ? recCanvas : canvas;
      stream = captureTarget.captureStream(0);
      const track = stream.getVideoTracks?.()[0];
      const chunks = [];
      const recorder = new MediaRecorder(stream, {
        mimeType,
        videoBitsPerSecond: 4_500_000,
      });
      const done = new Promise((resolve, reject) => {
        recorder.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) chunks.push(ev.data);
        };
        recorder.onerror = (ev) =>
          reject(ev.error || new Error("MediaRecorder failed."));
        recorder.onstop = () => resolve();
      });

      const drawFrame = (u) => {
        applyPose(u);
        drawSync({ syncGpu: true });
        if (recCtx) recCtx.drawImage(canvas, 0, 0, w, h);
        gl?.flush?.();
        if (typeof track?.requestFrame === "function") {
          track.requestFrame();
        }
      };

      recorder.start(100);
      const frameDelay = Math.max(25, Math.round(1000 / rate));
      for (let i = 0; i < total; i++) {
        if (isDisposed) break;
        const t = i / (total - 1);
        const u = pingPong ? (t <= 0.5 ? t * 2 : (1 - t) * 2) : t;
        drawFrame(u);
        onProgress?.(i + 1, total);
        await waitCompositorFrame(frameDelay);
      }
      await waitCompositorFrame(Math.max(120, frameDelay * 2));
      if (recorder.state === "recording") {
        recorder.requestData?.();
        recorder.stop();
      }
      await done;

      const blob = new Blob(chunks, { type: mimeType });
      return {
        blob,
        mimeType,
        frames: total,
        fps: rate,
        width: w,
        height: h,
        elapsedMs: performance.now() - t0,
      };
    } finally {
      if (stream) {
        for (const t of stream.getTracks?.() || []) t.stop();
      }
      renderer.setPixelRatio(prevRatio);
      renderer.setSize(Math.max(1, prevSize.x), Math.max(1, prevSize.y), false);
      camera.aspect = prevAspect;
      camera.updateProjectionMatrix();
      drawSync();
    }
  }

  return {
    updatePose() {
      if (isDisposed) return;
      for (const entry of entries) refreshBodyVisual(entry);
      applyVisibilityAndExplode();
      drawSync();
    },
    renderStill,
    recordMotionWebm,
    snapshot(mime = "image/png") {
      drawSync();
      return canvas.toDataURL(mime);
    },
    getState() {
      return {
        renderer: "threejs-studio",
        camera: camName,
        edges: showEdges,
        keepouts: showKeepouts,
        hardware: showHardware,
        hasKeepouts,
        hasHardware,
        measure: false,
        lighting: moodName,
        cut: {
          axis: clipAxis,
          percent: clipPercent,
          positionMm:
            clipAxis < 0
              ? null
              : sweptBounds.minMm[clipAxis] +
                (sweptBounds.maxMm[clipAxis] - sweptBounds.minMm[clipAxis]) * (clipPercent / 100),
        },
        explode: explodePct,
        units,
        selected: selectedIdx,
        selectedB: -1,
        measurement: null,
        bounds: [0, 1, 2].map((j) => [sweptBounds.minMm[j], sweptBounds.maxMm[j]]),
        lastRenderMs,
        meshCount: entries.length,
        clashCount: entries.filter((e) => e.spec.category === "clash").length,
      };
    },
    act(key, val) {
      if (isDisposed) return;
      if (key === "select") {
        setSelection(entries.some((e) => e.idx === val && e.mesh.visible) ? val : -1);
      } else if (PRESETS[key]) {
        applyCameraPreset(key, sweptBounds);
      } else if (key === "edges") {
        showEdges = typeof val === "boolean" ? val : !showEdges;
        for (const entry of entries) {
          if (!entry.spec.wireframeAccent) {
            if (showEdges && entry.edgeDirty) {
              entry.edgeLines.geometry.dispose();
              entry.edgeLines.geometry = new THREE.EdgesGeometry(entry.geom, 24);
              entry.edgeDirty = false;
            }
            entry.edgeLines.visible = entry.mesh.visible && showEdges;
          }
        }
      } else if (key === "keepouts") {
        showKeepouts = typeof val === "boolean" ? val : !showKeepouts;
        applyVisibilityAndExplode();
      } else if (key === "hardware") {
        showHardware = typeof val === "boolean" ? val : !showHardware;
        applyVisibilityAndExplode();
      } else if (key === "explode") {
        explodePct = Math.max(0, Math.min(100, Number(val) || 0));
        applyVisibilityAndExplode();
      } else if (key === "cut") {
        if (val && typeof val === "object") {
          if (val.axis !== undefined) clipAxis = Math.max(-1, Math.min(2, Number(val.axis) | 0));
          if (val.percent !== undefined) {
            clipPercent = Math.max(0, Math.min(100, Number(val.percent) || 0));
          }
        } else {
          clipAxis = typeof val === "number" ? Math.max(-1, Math.min(2, val | 0)) : -1;
        }
        updateMaterialClipPlanes();
      } else if (key === "in" || key === "out") {
        const factor = key === "in" ? 0.84 : 1.19;
        const target = controls ? controls.target : new THREE.Vector3(...sweptBounds.center);
        const offset = camera.position.clone().sub(target).multiplyScalar(factor);
        const len = offset.length();
        const minD = controls ? controls.minDistance : R * 0.3;
        const maxD = controls ? controls.maxDistance : R * 10;
        if (len >= minD && len <= maxD) {
          camera.position.copy(target).add(offset);
          controls?.update();
        }
      } else if (key === "units") {
        units = val === "in" ? "in" : "mm";
        if (selectedIdx >= 0) opt.onSelect?.(selectInfo(selectedIdx));
      } else if (key === "lighting" && LIGHTING_MOODS[val]) {
        moodName = val;
        mood = LIGHTING_MOODS[val];
        scene.background = new THREE.Color(mood.bg);
        if (scene.fog) scene.fog.color.set(mood.bg);
        scene.environmentIntensity = mood.envInt;
        renderer.toneMappingExposure = mood.exposure;
        hemi.color.set(mood.hemiSky);
        hemi.groundColor.set(mood.hemiGround);
        hemi.intensity = mood.hemiInt;
        keyLight.color.set(mood.keyColor);
        keyLight.intensity = mood.keyInt;
        fillLight.color.set(mood.fillColor);
        fillLight.intensity = mood.fillInt;
        rimLight.color.set(mood.rimColor);
        rimLight.intensity = mood.rimInt;
      } else if (key === "reset") {
        showKeepouts = showHardware = true;
        clipAxis = -1;
        clipPercent = 50;
        explodePct = 0;
        updateMaterialClipPlanes();
        setSelection(-1);
        applyVisibilityAndExplode();
        applyCameraPreset("hero", sweptBounds);
      } else if (key === "measure-clear") {
        setSelection(-1);
      }
      drawSync();
    },
    dispose() {
      if (isDisposed) return;
      isDisposed = true;
      cancelAnimationFrame(rafId);
      resizeObs?.disconnect();
      if (interactive && controls) {
        controls.removeEventListener("change", onControlsChange);
        canvas.removeEventListener("pointerdown", onPointerDown);
        canvas.removeEventListener("pointerup", onPointerUp);
        canvas.removeEventListener("dblclick", onDblClick);
      }
      controls?.dispose();
      for (const entry of entries) {
        entry.geom.dispose();
        entry.edgeLines.geometry.dispose();
      }
      for (const mat of materialCache.values()) mat.dispose();
      materialCache.clear();
      for (const set of textureCache.values()) {
        set.map.dispose();
        set.bumpMap.dispose();
      }
      textureCache.clear();
      contactTex?.dispose();
      contactMat?.dispose();
      contactGeo.dispose();
      floorGeo.dispose();
      floorMat.dispose();
      edgeLineMat.dispose();
      keepoutLineMat.dispose();
      envTarget.dispose();
      pmrem.dispose();
      renderer.dispose();
      renderer.forceContextLoss?.();
    },
  };
}
