// Shared DOM, unit formatting, SVG icons, notifications, and native <dialog> helpers.

import {
  getSetting,
  isSettingsHydrated,
  setSettingOptimistic,
} from "./settings.js";

export const $ = (s, root = document) => root.querySelector(s);
export const all = (s, root = document) => [...root.querySelectorAll(s)];
export const entries = Object.entries;

export const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );

export function shortRev(rev) {
  if (!rev) return "";
  const s = String(rev).trim();
  return /^[0-9a-f]{12,}$/i.test(s) ? s.slice(0, 8) : s;
}

export const label = (v) =>
  esc(v)
    .replace(/[_-]/g, " ")
    .replace(/^\w/, (x) => x.toUpperCase());

export const fmt = (x) =>
  esc(
    Array.isArray(x)
      ? x.join(" × ")
      : typeof x === "number"
        ? +x.toFixed(4)
        : typeof x === "object"
          ? JSON.stringify(x)
          : x,
  );

function gcd(a, b) {
  return b ? gcd(b, a % b) : a;
}

export function getImperialPrecision(fallback = 16) {
  const val = Number(getSetting("units.imperial_precision", fallback));
  return val === 8 || val === 16 || val === 32 ? val : 16;
}

export function getUnits(fallback = "mm") {
  if (isSettingsHydrated()) {
    const val = getSetting("units.display_units", fallback);
    return val === "in" ? "in" : "mm";
  }
  try {
    const saved = localStorage.getItem("cad_workshop_units");
    if (saved === "in" || saved === "mm") return saved;
  } catch {}
  return fallback === "in" ? "in" : "mm";
}

export function setUnits(u) {
  const next = u === "in" ? "in" : "mm";
  try {
    localStorage.setItem("cad_workshop_units", next);
  } catch {}
  if (isSettingsHydrated()) {
    setSettingOptimistic("units.display_units", next);
  } else {
    window.dispatchEvent(
      new CustomEvent("cad-units-change", { detail: { units: next } }),
    );
  }
  return next;
}

export function fmtLen(mm, units = getUnits(), opts = {}) {
  const n = Number(mm);
  if (!Number.isFinite(n)) return "—";
  if (units !== "in") {
    const v = +n.toFixed(opts.decimals ?? 2);
    return opts.bare ? String(v) : `${v} mm`;
  }
  const denom =
    opts.precision === 8 || opts.precision === 16 || opts.precision === 32
      ? opts.precision
      : getImperialPrecision(16);
  const inches = n / 25.4;
  const neg = inches < 0 ? "-" : "";
  const absIn = Math.abs(inches);
  const ticks = Math.round(absIn * denom);
  const exact = Math.abs(absIn - ticks / denom) < 0.004;
  const whole = Math.floor(ticks / denom);
  const rem = ticks % denom;
  let text;
  if (rem === 0) {
    text = `${neg}${whole}`;
  } else {
    const g = gcd(rem, denom);
    const frac = `${rem / g}/${denom / g}`;
    text = whole > 0 ? `${neg}${whole}-${frac}` : `${neg}${frac}`;
  }
  if (!exact) {
    const decimal = absIn.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
    text = `${neg}${decimal}`;
  }
  return opts.bare ? text : `${text}"`;
}

export function fmtDims(arr, units = getUnits()) {
  if (!Array.isArray(arr) || !arr.length) return "";
  if (units === "in") {
    return arr.map((v) => fmtLen(v, "in", { bare: true })).join(" × ") + " in";
  }
  return arr.map((v) => (typeof v === "number" ? +v.toFixed(2) : v)).join(" × ") + " mm";
}

export const size = (p, units = "mm") => {
  const m = p?.metrics || {},
    dims = m.envelope_mm || m.size_mm;
  return dims ? esc(fmtDims(dims, units)) : label(p?.kind || "");
};

export const dateOf = (p) =>
  new Date(p.updated * 1000).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });

export const svgURL = (s) =>
  "data:image/svg+xml;charset=utf-8," + encodeURIComponent(s);

export const launcherFor = (os) => (os === "Windows" ? ".\\cad.cmd" : "./cad");

export const navNames = {
  zen: "Designer",
  home: "Projects",
  design: "Design",
  packet: "Shop Packet",
  drawings: "Drawings",
  history: "History",
  materials: "Materials",
  manufacturing: "Manufacturing",
  engineering: "Engineering",
  skills: "Skills",
  fleet: "Fleet",
  benchmarks: "Benchmarks",
  keys: "Settings",
};

export const paths = {
  zen: "M4 5a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2ZM9 3v18M9 11h11",
  home: "M3 4h7v7H3zM14 4h7v7h-7zM3 15h7v6H3zM14 15h7v6h-7z",
  design: "M12 2 2.8 7.2v10L12 22l9.2-4.8v-10ZM3 7l9 5 9-5M12 12v10",
  packet:
    "M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M9 5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2M9 5h6M9 12h6M9 16h4",
  drawings: "M3 3h18v18H3zM3 12h7V3m4 10h7M9 16v5",
  history: "M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l4 2",
  materials: "m2 7 10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5",
  manufacturing: "M6 9V3h12v6M6 18H2V9h20v9h-4M6 14h12v8H6zM17 11.4h1",
  engineering: "M2 13h5l3-10 5 18 2-8h5",
  skills:
    "M9 3v18M3 7h4m4 0h10M3 17h10m4 0h4M15 3v11m0 6v1M7 5h4v4H7zM13 15h4v4h-4z",
  fleet: "M2 4h20v13H2zM8 21h8m-4-4v4",
  benchmarks: "M3 3v18h18M7 16v-5m6 5V5m6 11V8",
  settings: "M10 3h4l.6 2.3 2 1.2L19 5.8l2 3.4-1.8 1.7v2.2l1.8 1.7-2 3.4-2.4-.7-2 1.2L14 21h-4l-.6-2.3-2-1.2-2.4.7-2-3.4 1.8-1.7v-2.2L3 9.2l2-3.4 2.4.7 2-1.2L10 3ZM15.4 12a3.4 3.4 0 1 1-6.8 0 3.4 3.4 0 0 1 6.8 0Z",
  keys: "M10 13a6 6 0 1 1 3 3l-3 3H7v3H2v-5l8-8M16 7h.01",
  plus: "M5 12h14M12 5v14",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  search: "M17 10.5A6.5 6.5 0 1 1 4 10.5a6.5 6.5 0 1 1 13 0ZM15 15l6 6",
  refresh: "M20 10a8 8 0 1 0-.8 6M20 4v6h-6",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5",
  minus: "M5 12h14",
  close: "M5 5l14 14M5 19 19 5",
  check: "m4 13 5 5L20 6",
  folder: "M2 5h8l2 3h10v12H2Z",
  assistant:
    "m10 4 2.4 6.6L19 13l-6.6 2.4L10 22l-2.4-6.6L1 13l6.6-2.4ZM19 1v6m-3-3h6",
  send: "M4 12h16M12 4l8 8-8 8",
  menu: "M3 5h18M3 12h18M3 19h18",
  sidebar: "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM9 3v18m7.5-12-3 3 3 3",
  print: "M6 9V3h12v6M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2M6 14h12v7H6z",
  ruler: "M3 7h18v10H3zM7 7v4m4-4v3m4-3v4m4-4v3",
  cut: "M4 6h16M4 18h16M12 2v20M7 10l-3 2 3 2M17 10l3 2-3 2",
  explode: "M12 2v5m0 10v5M2 12h5m10 0h5M5 5l3.5 3.5M15.5 15.5 19 19M19 5l-3.5 3.5M8.5 15.5 5 19",
  copy: "M9 9h11v11H9zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1",
  more: "M5 12h.01M12 12h.01M19 12h.01",
  undo: "M9 14 4 9l5-5M4 9h10a6 6 0 1 1 0 12h-3",
  redo: "m15 14 5-5-5-5M20 9H10a6 6 0 1 0 0 12h3",
  code: "m8 7-5 5 5 5m8-10 5 5-5 5m-3-13-2 16",
  archive: "M3 4h18v4H3zM5 8v12h14V8m-9 4h4",
  rename: "M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z",
  duplicate: "M8 8h12v12H8zM16 8V4H4v12h4",
};

export const icon = (k) =>
  `<svg width="18" height="18" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7"><path d="${paths[k] || paths.design}"/></svg>`;

export const btn = (id, text, symbol, style = "") =>
  `<button type="button" id="${id}" class="${style}">${symbol ? icon(symbol) : ""}${text}</button>`;

export const tiny = (id, titleText, key) =>
  `<button type="button" id="${id}" class="tiny" title="${esc(titleText)}" aria-label="${esc(titleText)}">${icon(key)}</button>`;

export const select = (id, arr, cur, desc) =>
  `<select id="${id}" aria-label="${esc(desc || id)}">${arr.map((x) => `<option value="${esc(x)}" ${x === cur ? "selected" : ""}>${label(x)}</option>`).join("")}</select>`;

export const tag = (p) =>
  `<span class="tag ${p.status === "Current" ? "good" : ""}">${esc(p.status)}</span>`;

export const title = (h, sub, actions = "") =>
  `<div class="title"><div><h1>${h}</h1><p>${sub}</p></div><div class="actions">${actions}</div></div>`;

export const facts = (data) =>
  `<dl>${entries(data)
    .map(([k, v]) => `<div><dt>${label(k)}</dt><dd>${fmt(v)}</dd></div>`)
    .join("")}</dl>`;

export const details = (titleText, data) =>
  `<details><summary>${esc(titleText)}</summary><pre>${esc(typeof data === "string" ? data : JSON.stringify(data, null, 2))}</pre></details>`;

export const note = (message) => `<p class="notice">${esc(message)}</p>`;

export const warnings = (arr) =>
  (arr || []).map((w) => note(w.action || w)).join("");

export const table = (columns, rows) =>
  `<div class="scroll"><table><thead><tr>${columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${rows.map((arr) => `<tr>${arr.map((c) => `<td>${fmt(c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;

let flashTimer;
export function toast(msg) {
  const el = $("#toast");
  if (!el) return;
  clearTimeout(flashTimer);
  el.textContent = msg;
  el.hidden = false;
  flashTimer = setTimeout(() => {
    el.hidden = true;
  }, 5000);
}

export function task(fn) {
  return async (e) => {
    const b = e?.currentTarget;
    const dlg = $("#dialog");
    if (b?.tagName === "BUTTON") {
      b.disabled = true;
      b.classList.add("busy");
    }
    try {
      await fn(e);
    } catch (err) {
      if (err?.name === "AbortError") return;
      if (dlg?.open && $("#dialogError")) {
        $("#dialogError").textContent = err.message;
      } else {
        toast(err.message);
      }
    } finally {
      if (b) {
        b.disabled = false;
        b.classList.remove("busy");
      }
    }
  };
}

export const click = (s, fn, root = document) => {
  const el = typeof s === "string" ? $(s, root) : s;
  if (el) el.onclick = task(fn);
};

export function download(name, blob) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

export function safeInlineSvg(svgText) {
  if (!svgText || typeof svgText !== "string") return "";
  const cleaned = svgText
    .replace(/^\s*(?:<\?[^?]*\?>\s*|<!DOCTYPE[^>]*>\s*)+/gi, "")
    .trim();
  if (!cleaned.toLowerCase().includes("<svg")) return "";
  if (/<script\b/i.test(cleaned) || /\bon\w+\s*=/i.test(cleaned)) return "";
  return cleaned;
}

export function formatReviewSvgUnits(svgText, units = getUnits()) {
  if (!svgText || (units !== "in" && units !== "mm") || typeof DOMParser === "undefined") {
    return svgText || "";
  }
  const imp = units === "in";
  try {
    const styleBlocks = [];
    const masked = svgText.replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, (m) => {
      const idx = styleBlocks.length;
      styleBlocks.push(m);
      return `<!--CAD_STYLE_${idx}-->`;
    });
    const doc = new DOMParser().parseFromString(masked, "application/xml");
    if (doc.querySelector("parsererror")) return svgText;
    doc.querySelectorAll("[data-unit-label]").forEach((el) => {
      const txt = el.textContent || "";
      if (txt === "mm" || txt === "in") el.textContent = imp ? "in" : "mm";
      else if (imp) el.textContent = txt.replace(/\bMM\b/g, "IN").replace(/\bmm\b/g, "in");
      else el.textContent = txt.replace(/\bIN\b/g, "MM").replace(/\bin\b/g, "mm");
    });
    doc.querySelectorAll("[data-mm-size]").forEach((el) => {
      const nums = (el.getAttribute("data-mm-size") || "").split(",").map(Number);
      if (nums.length && nums.every(Number.isFinite)) {
        if (imp) {
          el.textContent = nums.map((n) => fmtLen(n, "in", { bare: true })).join(" × ") + " in";
        } else {
          const suffix = el.getAttribute("data-mm-unit") === "in" ? " mm" : "";
          el.textContent =
            nums.map((n) => fmtLen(n, "mm", { bare: true, decimals: 3 })).join(" × ") + suffix;
        }
      }
    });
    doc.querySelectorAll("[data-mm-val]").forEach((el) => {
      const n = Number(el.getAttribute("data-mm-val"));
      if (Number.isFinite(n)) {
        if (imp) {
          const suffix = el.getAttribute("data-mm-unit") === "in" ? " in" : "";
          el.textContent = suffix
            ? fmtLen(n, "in", { bare: true }) + suffix
            : fmtLen(n, "in");
        } else {
          const suffix = el.getAttribute("data-mm-unit") === "in" ? " mm" : "";
          el.textContent = fmtLen(n, "mm", { bare: true, decimals: 3 }) + suffix;
        }
      }
    });
    for (const [attr, sep] of [["data-mm-pos", ", "], ["data-mm-vec", " × "]]) {
      doc.querySelectorAll(`[${attr}]`).forEach((el) => {
        const nums = (el.getAttribute(attr) || "").split(",").map(Number);
        if (nums.length && nums.every(Number.isFinite)) {
          el.textContent = nums
            .map((n) => fmtLen(n, units, { bare: true, decimals: 3 }))
            .join(sep);
        }
      });
    }
    const serialized = new XMLSerializer().serializeToString(doc.documentElement);
    return styleBlocks.length
      ? serialized.replace(/<!--CAD_STYLE_(\d+)-->/g, (_, idx) => styleBlocks[Number(idx)] ?? "")
      : serialized;
  } catch {
    return svgText;
  }
}

export function cloneJson(val, fallback = null) {
  if (val === null || val === undefined) return fallback;
  try {
    return JSON.parse(JSON.stringify(val));
  } catch {
    return fallback;
  }
}

export function readFileAsDataUrl(file, errMsg = "Could not read the local file.") {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reader.onabort = () => reject(new Error(errMsg));
    reader.readAsDataURL(file);
  });
}

let dialogFallbackInstalled = false;
let activeDialogCleanup = null;

function installDialogFallback(dlg) {
  if (dialogFallbackInstalled || "closedBy" in HTMLDialogElement.prototype) return;
  dialogFallbackInstalled = true;
  let pressedOutside = false;
  const outside = (e) => {
    const r = dlg.getBoundingClientRect();
    return (
      e.clientX < r.left ||
      e.clientX > r.right ||
      e.clientY < r.top ||
      e.clientY > r.bottom
    );
  };
  dlg.addEventListener("pointerdown", (e) => {
    pressedOutside = dlg.open && dlg.getAttribute("closedby") === "any" && outside(e);
  });
  dlg.addEventListener("pointerup", (e) => {
    if (
      pressedOutside &&
      dlg.open &&
      dlg.getAttribute("closedby") === "any" &&
      outside(e)
    ) {
      dlg.close("dismiss");
    }
    pressedOutside = false;
  });
}

export function closeDialog(returnValue = "") {
  const dlg = $("#dialog");
  if (!dlg) return;
  if (dlg.open) dlg.close(returnValue);
}

export function openDialog(html, opts = {}) {
  const dlg = $("#dialog");
  if (!dlg) return null;
  installDialogFallback(dlg);
  if (dlg.open) dlg.close();
  if (activeDialogCleanup) {
    activeDialogCleanup();
    activeDialogCleanup = null;
  }

  const returnTo = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const closedBy = opts.closedBy || "any";
  dlg.setAttribute("closedby", closedBy);
  if (opts.labelledBy) dlg.setAttribute("aria-labelledby", opts.labelledBy);
  else dlg.removeAttribute("aria-labelledby");
  if (opts.className) dlg.classList.add(opts.className);

  dlg.innerHTML = html;

  const onCancel = (e) => {
    if (opts.onCancel) opts.onCancel(e);
  };
  const onClose = () => {
    const val = dlg.returnValue;
    dlg.returnValue = "";
    if (opts.className) dlg.classList.remove(opts.className);
    dlg.removeEventListener("cancel", onCancel);
    dlg.removeEventListener("close", onClose);
    activeDialogCleanup = null;
    if (opts.onClose) opts.onClose(val);
    if (
      returnTo &&
      returnTo.isConnected &&
      (document.activeElement === document.body || !document.activeElement)
    ) {
      returnTo.focus();
    }
  };
  activeDialogCleanup = () => {
    dlg.removeEventListener("cancel", onCancel);
    dlg.removeEventListener("close", onClose);
    if (opts.className) dlg.classList.remove(opts.className);
  };

  dlg.addEventListener("cancel", onCancel);
  dlg.addEventListener("close", onClose);
  dlg.showModal();
  if (opts.focusSelector) {
    $(opts.focusSelector, dlg)?.focus();
  }
  return dlg;
}

export function confirmDialog({
  title: heading = "Confirm action",
  message = "",
  confirmLabel = "Continue",
  cancelLabel = "Cancel",
  secondaryLabel = "",
  tone = "",
} = {}) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (result) => {
      if (settled) return;
      settled = true;
      resolve(result);
    };
    const primaryCls = tone === "danger" ? "btnDanger" : "primary";
    const html = `<div class="row"><h1 class="dialogTitle" id="confirmDialogTitle">${esc(heading)}</h1><div class="grow"></div>${tiny("confirmCloseTop", "Close", "close")}</div>
      ${message ? `<p class="confirmMessage">${esc(message)}</p>` : ""}
      <div class="confirmActions">
        <button type="button" id="confirmCancel">${esc(cancelLabel)}</button>
        ${secondaryLabel ? `<button type="button" id="confirmSecondary">${esc(secondaryLabel)}</button>` : ""}
        <button type="button" id="confirmPrimary" class="${primaryCls}">${esc(confirmLabel)}</button>
      </div>`;
    const dlg = openDialog(html, {
      className: "confirmDialog",
      closedBy: "any",
      labelledBy: "confirmDialogTitle",
      focusSelector: tone === "danger" ? "#confirmCancel" : "#confirmPrimary",
      onClose: (val) => {
        if (val === "confirm" || val === "secondary") finish(val);
        else finish("cancel");
      },
    });
    if (!dlg) {
      finish("cancel");
      return;
    }
    $("#confirmCloseTop", dlg)?.addEventListener("click", () => closeDialog("cancel"));
    $("#confirmCancel", dlg)?.addEventListener("click", () => closeDialog("cancel"));
    $("#confirmSecondary", dlg)?.addEventListener("click", () => closeDialog("secondary"));
    $("#confirmPrimary", dlg)?.addEventListener("click", () => closeDialog("confirm"));
  });
}

export function confirmAction(message, opts = {}) {
  return confirmDialog({ ...opts, message }).then((res) => res === "confirm");
}

function fallbackCopyText(text) {
  const activeEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0;pointer-events:none;";
  document.body.appendChild(ta);
  let ok = false;
  try {
    ta.select();
    ta.setSelectionRange(0, text.length);
    ok = Boolean(document.execCommand?.("copy"));
  } catch {
    ok = false;
  } finally {
    ta.remove();
    if (activeEl?.isConnected) activeEl.focus({ preventScroll: true });
  }
  return ok;
}

export async function copyText(text, copyLabel = "Copied") {
  const value = String(text ?? "");
  let ok = false;
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      ok = true;
    } catch {
      ok = fallbackCopyText(value);
    }
  } else {
    ok = fallbackCopyText(value);
  }
  toast(ok ? `${copyLabel} copied to clipboard.` : "Could not copy to clipboard.");
  return ok;
}

export const copyBtn = (
  text,
  copyLabel = "Copy",
  titleText = "Copy to clipboard",
) =>
  `<button type="button" class="copyBtn" data-copy="${esc(text)}" data-copy-label="${esc(copyLabel)}" title="${esc(titleText)}" aria-label="${esc(titleText)}">${icon("copy")}<span>${esc(copyLabel)}</span></button>`;

let copyDelegationInstalled = false;
export function initCopyDelegation() {
  if (copyDelegationInstalled) return;
  copyDelegationInstalled = true;
  document.addEventListener("click", (e) => {
    const btnEl = e.target?.closest?.("[data-copy]");
    if (!btnEl) return;
    e.stopPropagation();
    const text = btnEl.getAttribute("data-copy") ?? "";
    const rawLabel = btnEl.getAttribute("data-copy-label") || "Copy";
    copyText(text, rawLabel === "Copy" ? "Text" : rawLabel);
  });
}

export function setupToolbarRoving(bar) {
  if (!bar) return;
  if ("focusGroup" in HTMLElement.prototype) return;
  const items = [...bar.querySelectorAll("button:not([hidden])")];
  if (!items.length) return;
  items.forEach((b, i) => {
    b.tabIndex = i === 0 ? 0 : -1;
  });
  bar.addEventListener("focusin", ({ target }) => {
    if (items.includes(target)) {
      items.forEach((b) => {
        b.tabIndex = b === target ? 0 : -1;
      });
    }
  });
  bar.addEventListener("keydown", (e) => {
    const vertical = bar.getAttribute("aria-orientation") === "vertical";
    const rtl = getComputedStyle(bar).direction === "rtl";
    const steps = vertical
      ? { ArrowDown: 1, ArrowUp: -1 }
      : { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 };
    const idx = items.indexOf(document.activeElement);
    if (idx === -1) return;
    let next = null;
    if (Object.hasOwn(steps, e.key)) {
      next = (idx + steps[e.key] + items.length) % items.length;
    } else if (e.key === "Home") {
      next = 0;
    } else if (e.key === "End") {
      next = items.length - 1;
    }
    if (next !== null) {
      e.preventDefault();
      items[next].focus();
    }
  });
}
