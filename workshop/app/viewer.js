// Orthographic CPU renderer. A depth buffer handles overlapping panels and holes
// even on laptops without WebGL. All coordinates come from the native CAD mesh.
const palette = {
  base: [64, 78, 94],
  lid: [90, 105, 125],
  panel: [237, 104, 39],
  coupon: [231, 116, 44],
  part: [104, 160, 176],
  profile: [169, 184, 192],
  custom: [98, 163, 173],
  cabinet: [214, 162, 108],
  wood: [200, 151, 98],
  wall: [198, 218, 210],
  gable: [182, 209, 202],
  roof: [70, 102, 120],
  floor: [144, 155, 158],
  window: [83, 178, 203],
  door: [191, 129, 85],
};
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const cameras = {
  iso: [-0.56, 0.57],
  top: [0, Math.PI / 2],
  front: [0, 0],
  right: [-Math.PI / 2, 0],
};

export function view(canvas, bodies, kind, interactive = false) {
  const ctx = canvas.getContext("2d");
  let [a, b] = cameras.iso,
    scale = 1,
    offset = [0, 0],
    edges = true;
  let frame, drag;
  const low = [Infinity, Infinity, Infinity],
    high = low.map((v) => -v);
  for (const { points } of bodies)
    for (const p of points)
      for (let i = 0; i < 3; i++) {
        low[i] = Math.min(low[i], p[i]);
        high[i] = Math.max(high[i], p[i]);
      }
  const mid = low.map((x, i) => (x + high[i]) / 2);
  function draw() {
    if (!canvas.isConnected) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const ratio = Math.min(drag ? 1 : 2, 1800 / rect.width, 1450 / rect.height);
    const w = (canvas.width = Math.round(rect.width * ratio)),
      h = (canvas.height = Math.round(rect.height * ratio));
    if (!w || !h) return;
    const image = ctx.createImageData(w, h),
      pix = image.data,
      zbuf = new Float32Array(w * h).fill(-Infinity);
    const id = new Uint32Array(w * h);
    const ca = Math.cos(a),
      sa = Math.sin(a),
      cb = Math.cos(b),
      sb = Math.sin(b);
    const rot = ([x, y, z]) => [
      ca * x - sa * y,
      -cb * z - sb * (sa * x + ca * y),
      sb * z - cb * (sa * x + ca * y),
    ];
    const projected = bodies.map((s) =>
      s.points.map((p) => rot(p.map((x, i) => x - mid[i]))),
    );
    let x0 = Infinity,
      x1 = -Infinity,
      y0 = Infinity,
      y1 = -Infinity;
    for (const points of projected)
      for (const [x, y] of points) {
        x0 = Math.min(x0, x);
        x1 = Math.max(x1, x);
        y0 = Math.min(y0, y);
        y1 = Math.max(y1, y);
      }
    const fit =
      Math.min(w / (x1 - x0), h / (y1 - y0)) *
      (interactive ? 0.76 : 0.78) *
      scale;
    for (const [idx, s] of bodies.entries()) {
      const points = projected[idx].map(([x, y, z]) => [
        (x - (x0 + x1) / 2) * fit + w / 2 + offset[0] * ratio,
        (y - (y0 + y1) / 2) * fit + h / 2 + offset[1] * ratio,
        z * fit,
      ]);
      const role = s.role.split("-")[0];
      const color = palette[role] || palette[kind] || [200, 176, 144];
      for (const face of s.faces) {
        const [[ax, ay, az], [bx, by, bz], [cx, cy, cz]] = face.map(
          (n) => points[n],
        );
        const ux = bx - ax,
          uy = by - ay,
          uz = bz - az,
          vx = cx - ax,
          vy = cy - ay,
          vz = cz - az;
        const nz = ux * vy - uy * vx,
          nx = uy * vz - uz * vy,
          ny = uz * vx - ux * vz;
        if (Math.abs(nz) < 0.00001) continue;
        const norm = Math.hypot(nx, ny, nz) * Math.sign(nz);
        const shade =
          0.71 + 0.55 * ((-0.42 * nx - 0.7 * ny + 0.55 * nz) / norm);
        const rgb = color.map((c) => clamp(c * shade + 6, 14, 250));
        const left = Math.max(0, Math.ceil(Math.min(ax, bx, cx))),
          right = Math.min(w - 1, Math.floor(Math.max(ax, bx, cx)));
        const start = Math.max(0, Math.ceil(Math.min(ay, by, cy))),
          stop = Math.min(h - 1, Math.floor(Math.max(ay, by, cy)));
        for (let y = start; y <= stop; y++)
          for (let x = left; x <= right; x++) {
            const u = ((x - ax) * vy - (y - ay) * vx) / nz,
              v = ((y - ay) * ux - (x - ax) * uy) / nz;
            if (u < -0.00001 || v < -0.00001 || u + v > 1.00001) continue;
            const z = az + u * uz + v * vz,
              pos = y * w + x;
            if (z < zbuf[pos]) continue;
            zbuf[pos] = z;
            id[pos] = idx + 1;
            const c = 4 * pos;
            pix[c] = rgb[0];
            pix[c + 1] = rgb[1];
            pix[c + 2] = rgb[2];
            pix[c + 3] = 255;
          }
      }
    }
    if (edges) {
      const lines = [];
      for (let i = w; i < w * h - w; i++) {
        if (!id[i]) continue;
        if (
          id[i] !== id[i + 1] ||
          id[i] !== id[i + w] ||
          !id[i - 1] ||
          !id[i - w] ||
          Math.abs(pix[4 * i] - pix[4 * i + 4]) > 34 ||
          Math.abs(pix[4 * i] - pix[4 * (i + w)]) > 34 ||
          zbuf[i] - zbuf[i + 1] > 6 ||
          zbuf[i] - zbuf[i + w] > 6
        )
          lines.push(i * 4);
      }
      for (const i of lines) for (let j = 0; j < 3; j++) pix[i + j] *= 0.46;
    }
    ctx.putImageData(image, 0, 0);
    if (interactive) {
      ctx.save();
      ctx.scale(ratio, ratio);
      ctx.translate(46, h / ratio - 43);
      ctx.font = "bold 10px system-ui";
      ctx.textAlign = "center";
      ctx.lineWidth = 1.6;
      for (const [n, basis] of [
        [0, [1, 0, 0]],
        [1, [0, 1, 0]],
        [2, [0, 0, 1]],
      ]) {
        const [x, y] = rot(basis);
        if (Math.hypot(x, y) < 0.1) continue;
        ctx.fillStyle = ctx.strokeStyle = ["#b4563e", "#198262", "#3573ac"][n];
        ctx.beginPath();
        ctx.moveTo(0, 0);
        ctx.lineTo(22 * x, 22 * y);
        ctx.stroke();
        ctx.fillText("XYZ"[n], 31 * x, 31 * y + 4);
      }
      ctx.restore();
    }
  }
  function redraw() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(draw);
  }
  const resize = new ResizeObserver(redraw);
  resize.observe(canvas);
  const zoom = (f) => {
    scale = clamp(scale * f, 0.25, 8);
    redraw();
  };
  if (interactive) {
    canvas.oncontextmenu = (e) => e.preventDefault();
    canvas.onpointerdown = (e) => {
      canvas.setPointerCapture(e.pointerId);
      drag = [e.clientX, e.clientY, e.shiftKey || e.button !== 0];
    };
    canvas.onpointermove = (e) => {
      if (!drag) return;
      const dx = e.clientX - drag[0],
        dy = e.clientY - drag[1];
      if (drag[2]) {
        offset[0] += dx;
        offset[1] += dy;
      } else {
        a += dx * 0.012;
        b = clamp(b + dy * 0.012, -Math.PI / 2, Math.PI / 2);
      }
      drag = [e.clientX, e.clientY, drag[2]];
      redraw();
    };
    canvas.onlostpointercapture = () => {
      drag = null;
      redraw();
    };
    canvas.onwheel = (e) => {
      e.preventDefault();
      zoom(Math.exp(-e.deltaY * 0.001));
    };
  }
  return {
    dispose() {
      resize.disconnect();
      cancelAnimationFrame(frame);
    },
    act(key) {
      if (cameras[key]) {
        [a, b] = cameras[key];
        scale = 1;
        offset = [0, 0];
      }
      if (key === "edges") edges = !edges;
      if (key === "in" || key === "out") zoom(key === "in" ? 1.2 : 1 / 1.2);
      redraw();
    },
  };
}
