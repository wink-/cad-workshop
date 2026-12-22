// Zen Designer Stages 3 & 4: Step-by-step Instructions & Build shop packet views.

import { api, isAbortError } from "../api.js";
import { $, btn, click, download, esc, formatReviewSvgUnits, getUnits, icon, label, safeInlineSvg, shortRev, svgURL, toast } from "../ui.js";
import { renderPacket } from "./packet.js";
import { formatFffValue } from "./zen-fff.js";
import { DOMAIN_LABELS, renderMissingProjectCard } from "./zen-state.js";

function formatPrepList(items) {
  if (!items || (Array.isArray(items) && !items.length)) {
    return `<p class="zenPrepEmpty">None required</p>`;
  }
  const list = Array.isArray(items) ? items : [items];
  return `<ul>${list
    .map((item) => {
      if (typeof item === "string") return `<li>${esc(item)}</li>`;
      if (item && typeof item === "object") {
        const name = item.label || item.name || item.title || item.item || "";
        const qty = item.qty ?? item.quantity ?? "";
        const detail = item.detail || item.size || item.notes || "";
        const head = [qty ? `${qty} ×` : "", name].filter(Boolean).join(" ");
        return `<li><strong>${esc(head || detail)}</strong>${head && detail ? `<small>${esc(detail)}</small>` : ""}</li>`;
      }
      return `<li>${esc(String(item))}</li>`;
    })
    .join("")}</ul>`;
}

export async function renderInstructionsStage(p, ticket, ctx) {
  const { screen, getGeneration, setZenStage, refresh } = ctx;

  if (!p?.name) {
    screen.innerHTML = renderMissingProjectCard(
      "instructions",
      "Instructions",
      "Create and verify a design first to generate step-by-step workshop instructions.",
      btn("zenBackToDesign", "Back to Design", "zen", "primary"),
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  if (!p.digest) {
    screen.innerHTML = renderMissingProjectCard(
      "instructions",
      label(p.name),
      "Build this project first to generate its assembly manual.",
      btn("zenBuildProject", "Build & verify", "check", "primary") +
        btn("zenBackToDesign", "Back to Design", "zen"),
    );
    click(
      "#zenBuildProject",
      async () => {
        await api("build", {}, p);
        await refresh(p.name, "zen", true);
      },
      screen,
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-instructions">
    <div class="zenLoadingPanel"><p role="status">Preparing step-by-step build instructions…</p></div>
  </div>`;

  let data;
  try {
    data = await api("designer", { action: "instructions", name: p.name }, null, {
      abortKey: "zen:instructions",
    });
  } catch (err) {
    if (isAbortError(err) || ticket !== getGeneration()) return;
    screen.innerHTML = renderMissingProjectCard(
      "instructions",
      "Instructions unavailable",
      err.message || "Could not load instructions.",
      btn("zenRetryInstr", "Retry", "refresh", "primary") +
        btn("zenBackToFff", "Back to Form · Fit · Function", "arrow"),
    );
    click("#zenRetryInstr", () => renderInstructionsStage(p, ticket, ctx), screen);
    click("#zenBackToFff", () => setZenStage("fff"), screen);
    return;
  }

  if (ticket !== getGeneration()) return;

  const prep = data.prep || {};
  const steps = Array.isArray(data.steps) ? data.steps : [];
  const inlineSvg = safeInlineSvg(data.review_svg);
  const domainKind = p.kind || data.domain || "wood";
  const isWood = domainKind === "wood";
  const instrUnits = getUnits(p.units || ctx.db?.units);
  const extraDims = Array.isArray(data.dimensions) ? data.dimensions : [];
  const extraChecks = Array.isArray(data.checks) ? data.checks : [];

  screen.innerHTML = `<div class="zenWorkspace" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-instructions">
    <article class="zenManual">
      <header class="zenManualHeader">
        <div>
          <span class="zenManualEyebrow">${esc(isWood ? "Assembly & Fabrication Manual" : `${DOMAIN_LABELS[domainKind] || label(domainKind)} Fabrication Guide`)} · Rev ${esc(shortRev(data.revision || p.revision))}</span>
          <h1>${esc(data.title || p.title || label(p.name))}</h1>
          ${data.summary ? `<p class="zenManualSummary">${esc(data.summary)}</p>` : ""}
        </div>
        <div class="zenManualActions noPrint">
          ${
            data.has_assembly_html
              ? `<button type="button" id="zenInstrHtmlBtn">${icon("download")}<span>Assembly HTML</span></button>`
              : ""
          }
          ${
            data.has_assembly_pdf
              ? `<button type="button" id="zenInstrPdfBtn">${icon("download")}<span>Assembly PDF</span></button>`
              : ""
          }
          <button type="button" id="zenPrintManualBtn">${icon("print")}<span>Print Manual</span></button>
        </div>
      </header>

      <section class="zenManualSection" aria-labelledby="zenPrepHeading">
        <h2 id="zenPrepHeading">What You Need</h2>
        <div class="zenPrepGrid">
          <div class="zenPrepCard"><h3>Stock</h3>${formatPrepList(prep.stock)}</div>
          <div class="zenPrepCard"><h3>${isWood ? "Finish &amp; Paint" : "Material &amp; Notes"}</h3>${formatPrepList(prep.finish)}</div>
          <div class="zenPrepCard"><h3>Hardware</h3>${formatPrepList(prep.hardware)}</div>
          <div class="zenPrepCard"><h3>Tools</h3>${formatPrepList(prep.tools)}</div>
        </div>
      </section>

      ${
        extraDims.length || extraChecks.length
          ? `<section class="zenManualSection" aria-labelledby="zenInstrChecksHeading">
              <h2 id="zenInstrChecksHeading">Dimensions &amp; Checks</h2>
              ${
                extraDims.length
                  ? `<ul class="zenVerifyList">${extraDims
                      .map((it) => {
                        const row = formatFffValue(it, instrUnits);
                        if (row.text) return `<li><span>${esc(row.text)}</span></li>`;
                        return `<li><span class="zenVerifyItemLabel">${esc(row.label)}</span><span class="zenVerifyItemVal">${esc(row.value)}</span></li>`;
                      })
                      .join("")}</ul>`
                  : ""
              }
              ${
                extraChecks.length
                  ? `<ul class="zenVerifyList">${extraChecks
                      .map((it) => {
                        const row = formatFffValue(it, instrUnits);
                        if (row.text) return `<li><span>${esc(row.text)}</span></li>`;
                        return `<li${row.ok === false ? ' class="isItemWarn"' : ""}><span class="zenVerifyItemLabel">${esc(row.label)}</span><span class="zenVerifyItemVal">${esc(row.value || (row.ok === false ? "Check" : "Pass"))}</span></li>`;
                      })
                      .join("")}</ul>`
                  : ""
              }
            </section>`
          : ""
      }

      ${
        inlineSvg
          ? `<section class="zenManualSection" aria-labelledby="zenOverviewHeading">
              <div class="zenSectionRow">
                <h2 id="zenOverviewHeading">Orthographic Overview</h2>
                <button type="button" id="zenManualSvgDl" class="noPrint">${icon("download")}<span>Download SVG</span></button>
              </div>
              <div class="zenManualSvgWrap"><img class="zenManualSvgImg" src="${svgURL(formatReviewSvgUnits(inlineSvg, instrUnits))}" alt="Orthographic overview drawing"></div>
            </section>`
          : ""
      }

      <section class="zenManualSection" aria-labelledby="zenStepsHeading">
        <h2 id="zenStepsHeading">Step-by-Step Build</h2>
        <ol class="zenStepList">
          ${steps
            .map((s, idx) => {
              const num = String(s.step ?? idx + 1).padStart(2, "0");
              const parts = Array.isArray(s.parts) ? s.parts : [];
              const hw = Array.isArray(s.hardware) ? s.hardware : [];
              return `<li class="zenStepCard">
                <div class="zenStepNum" aria-hidden="true">${esc(num)}</div>
                <div class="zenStepBody">
                  <h3>${esc(s.title || `Step ${num}`)}</h3>
                  ${
                    parts.length || hw.length
                      ? `<div class="zenStepPills">
                          ${parts.map((pt) => `<span class="zenPartPill">${esc(typeof pt === "string" ? pt : pt.label || pt.name || JSON.stringify(pt))}</span>`).join("")}
                          ${hw.map((h) => `<span class="zenHardwarePill">${esc(typeof h === "string" ? h : h.label || h.name || JSON.stringify(h))}</span>`).join("")}
                        </div>`
                      : ""
                  }
                  ${s.action ? `<p class="zenStepAction">${esc(s.action)}</p>` : ""}
                  ${
                    s.check
                      ? `<div class="zenVerifyBox"><strong>Verify check:</strong> <span>${esc(s.check)}</span></div>`
                      : ""
                  }
                </div>
              </li>`;
            })
            .join("")}
        </ol>
      </section>

      <footer class="zenStageFooter noPrint">
        <button type="button" id="zenBackFffBtn" class="zenSecondaryBtn">← Back to Form · Fit · Function</button>
        <button type="button" id="zenStartBuildBtn" class="zenPrimaryCta">Start Build (Shop Floor) →</button>
      </footer>
    </article>
  </div>`;

  click("#zenPrintManualBtn", () => window.print(), screen);
  click("#zenBackFffBtn", () => setZenStage("fff"), screen);
  click("#zenStartBuildBtn", () => setZenStage("build"), screen);

  if (inlineSvg) {
    click(
      "#zenManualSvgDl",
      () => {
        download(
          `${p.name}-review.svg`,
          new Blob([data.review_svg], { type: "image/svg+xml;charset=utf-8" }),
        );
      },
      screen,
    );
  }

  if (data.has_assembly_html) {
    click(
      "#zenInstrHtmlBtn",
      async () => {
        const res = await api("packet-html", { file: "assembly.html" }, p);
        const blob =
          res instanceof Blob
            ? res
            : new Blob([res?.html ?? ""], { type: "text/html;charset=utf-8" });
        download(`${p.name}-assembly.html`, blob);
      },
      screen,
    );
  }

  if (data.has_assembly_pdf) {
    click(
      "#zenInstrPdfBtn",
      async () => {
        const res = await api("file", { file: "assembly.pdf" }, p);
        const blob =
          res instanceof Blob
            ? res
            : new Blob([res], { type: "application/pdf" });
        download(`${p.name}-assembly.pdf`, blob);
      },
      screen,
    );
  }
}

// ---------- Stage 4: Build ----------

export async function renderBuildStage(p, ticket, ctx) {
  const { screen, views, getGeneration, setZenStage, refresh, go } = ctx;

  if (!p?.name) {
    screen.innerHTML = renderMissingProjectCard(
      "build",
      "Build",
      "Create and verify a design first to open its shop-floor build packet.",
      btn("zenBackToDesign", "Back to Design", "zen", "primary"),
    );
    click("#zenBackToDesign", () => setZenStage("design"), screen);
    return;
  }

  screen.innerHTML = `<div class="zenWorkspace zenBuildStage" id="zenStagePanel" role="tabpanel" aria-labelledby="zenTab-build">
    <div class="zenBuildTopBar noPrint">
      <button type="button" id="zenBackInstrBtn" class="zenSecondaryBtn">← Back to Instructions</button>
      <span class="zenBuildNote">Shop floor checklists, cut list, hardware schedule, and printable shop packet</span>
      <div class="zenBuildActions">
        <button type="button" id="zenBuildCutPlanBtn" class="zenSecondaryBtn">Cut plan &amp; nesting</button>
        <button type="button" id="zenBuildEditDimsBtn" class="zenSecondaryBtn">Edit dimensions</button>
      </div>
    </div>
    <div class="zenPacketHost" id="zenPacketHost"></div>
  </div>`;

  click("#zenBackInstrBtn", () => setZenStage("instructions"), screen);
  click("#zenBuildCutPlanBtn", () => go?.("materials", p.name), screen);
  click("#zenBuildEditDimsBtn", () => setZenStage("design"), screen);

  const packetHost = $("#zenPacketHost", screen);
  const zenHostCtx = {
    ...ctx,
    screen: packetHost,
    refresh: async (projName = p.name, dest = "zen", force = false) =>
      refresh(projName, dest === "packet" ? "zen" : dest, force),
  };

  const hidePacketUnitBtn = () => {
    const pBtn = $("#packetUnitsBtn", packetHost);
    if (pBtn) pBtn.hidden = true;
  };

  await renderPacket(p, ticket, zenHostCtx);
  hidePacketUnitBtn();

  const onUnitsChange = () => {
    if (ticket !== getGeneration() || !packetHost.isConnected) return;
    if ($("#packetGuide", packetHost)) return; // The guide updates the packet in place.
    renderPacket(p, ticket, zenHostCtx)
      .then(hidePacketUnitBtn)
      .catch((err) => {
        if (!isAbortError(err)) toast(err.message);
      });
  };
  window.addEventListener("cad-units-change", onUnitsChange);
  views.push({
    dispose() {
      window.removeEventListener("cad-units-change", onUnitsChange);
    },
  });
}
