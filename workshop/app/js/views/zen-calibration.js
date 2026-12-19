// Two-point image scale calibration dialog for Zen Visual Intake.

import { $, btn, closeDialog, esc, fmtLen, openDialog, tiny, toast } from "../ui.js";
import { formatDimInputVal, parseDimInputToMm, safeImageUrl } from "./zen-state.js";

export function openCalibrationDialog(att, { units, onSaved }) {
  if (!att || att.isPdf || !safeImageUrl(att.dataUrl)) return;
  let calibUnits = units === "in" ? "in" : "mm";
  let p1Norm = null;
  let p2Norm = null;
  let natW = 0;
  let natH = 0;
  let drawRect = { x: 0, y: 0, w: 1, h: 1 };

  const initDistVal = att.calibration?.span_mm
    ? formatDimInputVal(att.calibration.span_mm, calibUnits)
    : "";

  const html = `<div class="row">
    <h1 class="dialogTitle" id="zenCalibTitle">Calibrate scale</h1>
    <div class="grow"></div>
    ${tiny("zenCalibClose", "Close", "close")}
  </div>
  <p class="zenCalibLead">Click two points on the image that span a known real-world distance, then enter the distance.</p>
  <div class="zenCalibStage">
    <canvas id="zenCalibCanvas" class="zenCalibCanvas" aria-label="Image calibration canvas. Click two points to measure a known distance."></canvas>
  </div>
  <div class="zenCalibStatus" id="zenCalibStatus" role="status">Click Point 1 on the image.</div>
  <div class="zenCalibFormRow">
    <label class="zenCalibDistField">
      <span>Known distance</span>
      <input type="number" id="zenCalibDistance" min="0.001" step="any" value="${esc(initDistVal)}" placeholder="${calibUnits === "in" ? "e.g. 24" : "e.g. 610"}">
    </label>
    <label class="zenCalibUnitField">
      <span>Units</span>
      <select id="zenCalibUnits" aria-label="Calibration units">
        <option value="in" ${calibUnits === "in" ? "selected" : ""}>in</option>
        <option value="mm" ${calibUnits === "mm" ? "selected" : ""}>mm</option>
      </select>
    </label>
    <button type="button" id="zenCalibResetBtn" class="zenSecondaryBtn">Reset points</button>
  </div>
  <div class="row dialogActions">
    <span class="grow"></span>
    ${btn("zenCalibCancelBtn", "Cancel")}
    ${btn("zenCalibSaveBtn", "Save calibration", "check", "primary")}
  </div>`;

  const dlg = openDialog(html, {
    closedBy: "any",
    labelledBy: "zenCalibTitle",
    className: "zenCalibDialog",
    focusSelector: "#zenCalibDistance",
  });
  if (!dlg) return;

  const canvas = $("#zenCalibCanvas", dlg);
  const statusEl = $("#zenCalibStatus", dlg);
  const distInput = $("#zenCalibDistance", dlg);
  const unitSel = $("#zenCalibUnits", dlg);
  const img = new Image();

  const updateStatus = () => {
    if (!statusEl) return;
    if (!p1Norm) {
      statusEl.textContent = "Click Point 1 on the image.";
    } else if (!p2Norm) {
      statusEl.textContent = "Point 1 set. Click Point 2 to finish the segment.";
    } else {
      const dx = (p2Norm[0] - p1Norm[0]) * natW;
      const dy = (p2Norm[1] - p1Norm[1]) * natH;
      const pxSpan = Math.round(Math.hypot(dx, dy));
      statusEl.textContent = `2 points placed (${pxSpan} px span). Enter the known distance and save.`;
    }
  };

  const drawCalib = () => {
    if (!canvas || !img.complete || !natW || !natH) return;
    const stage = canvas.parentElement;
    const maxW = Math.max(280, Math.min(680, (stage?.clientWidth || 640) - 4));
    const maxH = 380;
    const scale = Math.min(maxW / natW, maxH / natH, 1);
    const cssW = Math.max(200, Math.round(natW * scale));
    const cssH = Math.max(150, Math.round(natH * scale));
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);
    const ctx2d = canvas.getContext("2d");
    if (!ctx2d) return;
    ctx2d.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx2d.clearRect(0, 0, cssW, cssH);
    ctx2d.drawImage(img, 0, 0, cssW, cssH);
    drawRect = { x: 0, y: 0, w: cssW, h: cssH };

    const drawDot = (pt, tag) => {
      const cx = pt[0] * cssW;
      const cy = pt[1] * cssH;
      ctx2d.save();
      ctx2d.beginPath();
      ctx2d.arc(cx, cy, 7, 0, Math.PI * 2);
      ctx2d.fillStyle = "#1e5f56";
      ctx2d.fill();
      ctx2d.lineWidth = 2.5;
      ctx2d.strokeStyle = "#ffffff";
      ctx2d.stroke();
      ctx2d.font = "600 11px system-ui, sans-serif";
      ctx2d.fillStyle = "#ffffff";
      ctx2d.strokeStyle = "#1d2421";
      ctx2d.lineWidth = 3;
      ctx2d.strokeText(tag, cx + 10, cy - 8);
      ctx2d.fillText(tag, cx + 10, cy - 8);
      ctx2d.restore();
    };

    if (p1Norm && p2Norm) {
      const x1 = p1Norm[0] * cssW;
      const y1 = p1Norm[1] * cssH;
      const x2 = p2Norm[0] * cssW;
      const y2 = p2Norm[1] * cssH;
      ctx2d.save();
      ctx2d.beginPath();
      ctx2d.moveTo(x1, y1);
      ctx2d.lineTo(x2, y2);
      ctx2d.lineWidth = 4;
      ctx2d.strokeStyle = "#ffffff";
      ctx2d.stroke();
      ctx2d.lineWidth = 2;
      ctx2d.strokeStyle = "#1e5f56";
      ctx2d.stroke();
      ctx2d.restore();
    }
    if (p1Norm) drawDot(p1Norm, "P1");
    if (p2Norm) drawDot(p2Norm, "P2");
  };

  img.onload = () => {
    natW = img.naturalWidth || img.width || 1;
    natH = img.naturalHeight || img.height || 1;
    if (att.calibration && Array.isArray(att.calibration.p1) && Array.isArray(att.calibration.p2)) {
      p1Norm = [
        Math.max(0, Math.min(1, att.calibration.p1[0] / natW)),
        Math.max(0, Math.min(1, att.calibration.p1[1] / natH)),
      ];
      p2Norm = [
        Math.max(0, Math.min(1, att.calibration.p2[0] / natW)),
        Math.max(0, Math.min(1, att.calibration.p2[1] / natH)),
      ];
    }
    drawCalib();
    updateStatus();
  };
  img.src = att.dataUrl;

  canvas?.addEventListener("pointerdown", (e) => {
    if (!natW || !natH) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const nx = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const ny = Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height));
    if (!p1Norm || (p1Norm && p2Norm)) {
      p1Norm = [nx, ny];
      p2Norm = null;
    } else {
      p2Norm = [nx, ny];
      distInput?.focus();
    }
    drawCalib();
    updateStatus();
  });

  unitSel?.addEventListener("change", () => {
    const prevUnits = calibUnits;
    calibUnits = unitSel.value === "in" ? "in" : "mm";
    const raw = Number(distInput?.value);
    if (distInput && Number.isFinite(raw) && raw > 0 && prevUnits !== calibUnits) {
      const mmVal = prevUnits === "in" ? raw * 25.4 : raw;
      distInput.value = formatDimInputVal(mmVal, calibUnits);
    }
    if (distInput) {
      distInput.placeholder = calibUnits === "in" ? "e.g. 24" : "e.g. 610";
    }
  });

  $("#zenCalibResetBtn", dlg)?.addEventListener("click", () => {
    p1Norm = null;
    p2Norm = null;
    drawCalib();
    updateStatus();
  });
  $("#zenCalibClose", dlg)?.addEventListener("click", () => closeDialog("cancel"));
  $("#zenCalibCancelBtn", dlg)?.addEventListener("click", () => closeDialog("cancel"));
  $("#zenCalibSaveBtn", dlg)?.addEventListener("click", () => {
    if (!p1Norm || !p2Norm || !natW || !natH) {
      toast("Click two points on the image first.");
      return;
    }
    const p1 = [Math.round(p1Norm[0] * natW), Math.round(p1Norm[1] * natH)];
    const p2 = [Math.round(p2Norm[0] * natW), Math.round(p2Norm[1] * natH)];
    if (Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) < 3) {
      toast("Pick two distinct points further apart.");
      return;
    }
    const spanMm = parseDimInputToMm(distInput?.value, calibUnits);
    if (!spanMm) {
      toast("Enter a positive distance value.");
      distInput?.focus();
      return;
    }
    att.calibration = {
      p1,
      p2,
      span_mm: Number(spanMm.toFixed(3)),
    };
    closeDialog("save");
    onSaved?.();
    toast(`Scale calibrated (${fmtLen(att.calibration.span_mm, units)}).`);
  });
};
