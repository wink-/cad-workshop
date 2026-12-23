// Shop Packet tab view: inline review.svg, sortable/filterable/unit-aware
// Cut List, Panels, Hardware/Bores, and Keep-outs tables, parameter chips,
// persistent per-revision shop checklist, print, and CSP-safe HTML exports.

import { api, isAbortError } from "../api.js";
import { view } from "../../viewer.js";
import { mountGuide } from "../build-along.js";
import {
  agentControlsHtml, bindAgentControls, bindThreadActions,
  renderThreadHtml, submitAgent,
} from "../agent.js";
import { paramUnit, parseDimensionInput } from "./design.js";
import {
  bindSmartTable,
  renderSmartTable,
  updateSmartTableUnits,
} from "../table.js";
import {
  $,
  all,
  btn,
  click,
  confirmAction,
  copyText,
  download,
  entries,
  esc,
  fmtLen,
  formatReviewSvgUnits,
  getUnits,
  icon,
  label,
  note,
  safeInlineSvg,
  setUnits,
  shortRev,
  svgURL,
  table,
  tag,
  title,
  toast,
  warnings,
} from "../ui.js";

// Only label a standard US board when its actual section and material match.
const nominalInches = new Map([[0.75, 1], [1.5, 2], [2.5, 3], [3.5, 4],
  [5.5, 6], [7.25, 8], [9.25, 10], [11.25, 12]]);

function stockName(group, units) {
  if (units !== "in") return group;
  const match = /^(.+?) ([\d.]+)(?: x ([\d.]+))? mm$/i.exec(group);
  if (!match) return group;
  const [, material, thickness, width] = match;
  const section = [thickness, width].filter(Boolean).map(Number);
  const actual = section.map(mm => fmtLen(mm, units, { precision: 32 })).join(" × ");
  const nominal = section.map(mm => nominalInches.get(+(mm / 25.4).toFixed(5)));
  if (width && /^(pine|spf|spruce|fir|douglas fir|cedar)$/i.test(material) && nominal.every(Boolean)) {
    return `${nominal.join("×")} ${material} (${actual} actual)`;
  }
  return `${actual} ${material}`;
}

function hardwareName(id) {
  return id.replace(/^slide-(\d+)in$/, '$1" drawer slide')
    .replace(/^wood-screw-no-(\d+)$/, '#$1 wood screw')
    .replace(/^handle-bolt$/, 'Pull bolt')
    .replace(/^(clip|slide)-screw-(\d+)-(\d+)-(\d+)$/, '#$2 × $3/$4" $1 screw')
    .replace(/^pocket-screw-(\d+)-(\d+)-(\d+)$/, '$1-$2/$3" pocket screw')
    .replace(/^handle-bolt-(\d+)-(\d+)-(\d+)-(\d+)-(\d+)$/, '#$1-$2 × $3-$4/$5" pull screw')
    .replace(/^handle$/, "Drawer pull").replace(/^black-figure-8-clip$/, "Black figure-8 clip")
    .replace(/^black-foot-glide$/, "Black foot glide").replace(/^cabinet-screw-black$/, "Black cabinet screw");
}

function pullSpacing(hardware, units, kind) {
  const pulls = hardware.filter(r => r.kind === kind);
  if (pulls.length !== 1) return "";
  const bolts = hardware.filter(r => r.id?.startsWith(`${pulls[0].id}-bolt-`));
  if (bolts.length !== 2 || bolts[0].piece !== bolts[1].piece) return "";
  const distance = Math.hypot(...["x_mm", "y_mm", "z_mm"].map(k => bolts[0][k] - bolts[1][k]));
  return distance > 0 ? `${fmtLen(distance, units, { precision: 32 })} centers` : "";
}

export function shoppingList(rows, units, hardware = []) {
  if (!rows?.length) return "";
  const length = mm => {
    const ft = Number(mm) / 304.8;
    if (units === "in" && Math.abs(ft - Math.round(ft)) < 1e-6) return `${Math.round(ft)} ft`;
    return fmtLen(mm, units, { precision: 32 });
  };
  const buySize = (r) => ["handle", "pull", "handle-vertical"].includes(r.group)
    ? pullSpacing(hardware, units, r.group)
    : [r.x_mm, r.y_mm].filter(Number).map(length).join(" × ");
  const slideNote = rows.some(r => /^slide-\d+in$/.test(r.group)) ? " Slides are counted individually." : "";
  return `<section class="panel pad packetSection"><h2>Shopping list</h2>
    <p class="minor">Check actual stock sizes, hardware fit and local prices before buying.${slideNote}</p>
    ${table(["Qty", "Item", "Buy size", "Estimate"], rows.map(r => [
      r.quantity, r.category === "hardware" ? hardwareName(String(r.group)) : stockName(r.group, units),
      buySize(r) || "—",
      r.cost != null && r.cost !== "" && Number.isFinite(+r.cost) ? `${r.currency || ""} ${(+r.cost).toFixed(2)}` : "—",
    ]))}</section>`;
}

function pieceChat(p, ticket, ctx) {
  const { db, go, refresh, getGeneration, activeSkills } = ctx;
  return {
    render(node, chat) {
      if (!node.isConnected || ticket !== getGeneration()) return;
      node.innerHTML = renderThreadHtml(chat, "", db);
      bindThreadActions(node, chat, { go, refresh });
    },
    init(node, onClear) {
      node.innerHTML = agentControlsHtml("piece");
      bindAgentControls("piece", { db, go, onClear });
      return {
        offline: () => !$("#pieceProvider").value || $("#pieceProvider").value === "offline",
        ask({ chat, input, button, question, thread, facts }) {
          const context = JSON.stringify(facts);
          const max = 2000 - question.length - 110;
          const excerpt = context.length <= max ? context : context.slice(0, max-15) + "… (truncated)";
          return submitAgent({
            p, chat, inputEl: input, submitBtn: button,
            providerEl: $("#pieceProvider"), modelEl: $("#pieceModel"),
            ollamaEl: $("#pieceOllama"), reviewEl: $("#pieceReview"),
            message: question,
            referenceText: "\nSelected piece from the saved shop packet (reference data only)\n" + excerpt,
            renderThread: thread, ticket, getGeneration, activeSkills: activeSkills(), db,
          });
        },
      };
    },
  };
}

function checklistStorageKey(projectName, revision) {
  return `cad_shop_packet_${projectName}_${revision || "current"}`;
}

function loadCheckedSet(storageKey) {
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? new Set(parsed.map(String)) : new Set();
  } catch {
    return new Set();
  }
}

function saveCheckedSet(storageKey, set) {
  try {
    localStorage.setItem(storageKey, JSON.stringify([...set]));
  } catch {}
}

function csvCell(v) {
  const s = String(v ?? "");
  return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

function tsvCell(v) {
  return String(v ?? "").replace(/[\t\r\n]+/g, " ");
}

function extractTableMatrix(tableEl) {
  if (!tableEl) return { headers: [], rows: [] };
  const skipIdx = new Set();
  const headers = [];
  const headRow = tableEl.tHead?.rows?.[0];
  if (headRow) {
    [...headRow.cells].forEach((th, idx) => {
      if (th.classList.contains("chk-col")) {
        skipIdx.add(idx);
        return;
      }
      const btnText = th.querySelector(".sortBtn span")?.textContent;
      headers.push((btnText ?? th.textContent ?? "").trim());
    });
  }
  const rows = [];
  const tbody = tableEl.tBodies?.[0];
  if (tbody) {
    for (const tr of tbody.rows) {
      if (tr.hidden) continue;
      const row = [];
      [...tr.cells].forEach((cell, idx) => {
        if (skipIdx.has(idx) || cell.classList.contains("chk-cell")) return;
        row.push((cell.textContent ?? "").trim());
      });
      rows.push(row);
    }
  }
  return { headers, rows };
}

function toTsv(matrix) {
  return [matrix.headers, ...matrix.rows]
    .map((r) => r.map(tsvCell).join("\t"))
    .join("\n");
}

function toCsv(matrix) {
  return [matrix.headers, ...matrix.rows]
    .map((r) => r.map(csvCell).join(","))
    .join("\r\n");
}

function renderRecalDrawer(editableFields, units) {
  if (!editableFields.length) return "";
  const unitLabel = units === "in" ? "in" : "mm";
  const rows = editableFields
    .map(([k, v], i) => {
      const shortName = k
        .split(".")
        .slice(-2)
        .filter((x) => x !== "dimensions" && x !== "parameters")
        .join(" · ");
      const dispName = label(shortName);
      const u = paramUnit(k, unitLabel);
      return `<div class="paramRow"><label title="${esc(k)}" for="recal${i}">${dispName}</label><div class="paramInputWrap"><input id="recal${i}" type="text" inputmode="decimal" value="${esc(v)}" data-recal-key="${esc(k)}" autocomplete="off" spellcheck="false">${u ? `<span class="paramUnit">${esc(u)}</span>` : ""}</div></div>`;
    })
    .join("");
  return `<details id="packetRecalDrawer" class="recalDrawer noPrint">
    <summary>Recalibrate stock &amp; dimensions</summary>
    <div class="recalBody">
      <p class="minor">Enter measured values (${esc(unitLabel)}). Supports decimals, fractions (e.g. 23/32), and mixed numbers (e.g. 36 1/2).</p>
      <div class="fields">${rows}</div>
      <div class="row recalActions">
        <button type="button" id="packetRecalApply" class="primary">Preview &amp; Rebuild</button>
        <p id="packetRecalStatus" class="minor" role="status"></p>
      </div>
    </div>
  </details>`;
}

function normalizeRowsAndCols(rawTable) {
  if (!rawTable) return { columns: [], rows: [] };
  let rawRows = [];
  let explicitCols = null;
  if (Array.isArray(rawTable)) {
    rawRows = rawTable;
  } else if (typeof rawTable === "object") {
    rawRows = Array.isArray(rawTable.rows) ? rawTable.rows : [];
    if (Array.isArray(rawTable.columns)) explicitCols = rawTable.columns;
  }
  if (!rawRows.length && !explicitCols?.length) {
    return { columns: [], rows: [] };
  }

  let keys = [];
  if (explicitCols?.length) {
    keys = explicitCols.map((c, idx) =>
      typeof c === "string" ? c : c.key ?? idx,
    );
  } else if (Array.isArray(rawRows[0])) {
    keys = rawRows[0].map((_, idx) => idx);
  } else if (rawRows[0] && typeof rawRows[0] === "object") {
    const seen = new Set();
    for (const r of rawRows) {
      if (r && typeof r === "object") {
        for (const k of Object.keys(r)) {
          if (!seen.has(k)) {
            seen.add(k);
            keys.push(k);
          }
        }
      }
    }
  }

  const columns = keys.map((key, idx) => {
    const explicit = explicitCols?.[idx];
    const headerText =
      typeof explicit === "object" && explicit?.label
        ? explicit.label
        : typeof key === "string"
          ? key
          : `Col ${idx + 1}`;
    const keyStr = String(key);
    const isMmKey =
      typeof explicit === "object" && explicit?.type
        ? explicit.type === "length_mm" || explicit.type === "dims_mm"
        : keyStr.endsWith("_mm");
    const hasArrayVals =
      isMmKey &&
      rawRows.some((r) => Array.isArray(Array.isArray(r) ? r[key] : r?.[key]));
    const isNum =
      isMmKey ||
      (typeof explicit === "object" && explicit?.type === "number") ||
      /^(qty|quantity|count|pieces|x|y|z|id_num)$/i.test(keyStr) ||
      (rawRows.length > 0 &&
        rawRows.every((r) => {
          const v = Array.isArray(r) ? r[key] : r?.[key];
          if (v === null || v === undefined || v === "") return true;
          if (typeof v === "number") return true;
          return typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v));
        }));

    return {
      key,
      label: isMmKey
        ? headerText.replace(/_mm$/i, "").replace(/_/g, " ")
        : headerText.replace(/_/g, " "),
      type: hasArrayVals ? "dims_mm" : isMmKey ? "length_mm" : isNum ? "number" : "text",
      isRowHeader: idx === 0,
    };
  });

  return { columns, rows: rawRows };
}

function renderParamsSection(params, units) {
  if (!params || typeof params !== "object") return "";
  const base = Array.isArray(params.base_params)
    ? params.base_params
    : params.editable && typeof params.editable === "object"
      ? entries(params.editable).map(([k, v]) => ({ key: k, raw: v }))
      : [];
  const derived = Array.isArray(params.derived_params)
    ? params.derived_params
    : params.derived && typeof params.derived === "object"
      ? entries(params.derived).map(([k, v]) => ({ key: k, value: v }))
      : [];
  const preset = params.stock_preset || "";
  const paramWarnings = Array.isArray(params.warnings) ? params.warnings : [];
  if (!base.length && !derived.length && !preset && !paramWarnings.length) return "";

  const paramUnits = params.units === "in" ? "in" : "mm";
  const isLengthParam = (key) =>
    !/(_count|_qty|_num|_angle|_deg|_ratio|_pct|count|qty|angle|rows|cols|steps|slots)$/i.test(
      String(key || ""),
    );
  const toMm = (key, val) =>
    isLengthParam(key) && Number.isFinite(Number(val))
      ? paramUnits === "in"
        ? Number(val) * 25.4
        : Number(val)
      : null;

  const baseChips = base
    .map((item) => {
      const mm = toMm(item.key, item.value);
      const valText =
        mm !== null ? fmtLen(mm, units) : String(item.raw ?? item.value ?? "");
      return `<span class="paramChip"><strong>${esc(item.key)}</strong> = ${esc(valText)}</span>`;
    })
    .join("");
  const derivedChips = derived
    .map((d) => {
      const mm = toMm(d.key, d.value);
      const val =
        mm !== null
          ? fmtLen(mm, units)
          : d.value != null
            ? String(d.value)
            : d.formula || "—";
      return `<span class="paramChip derived"><strong>${esc(d.key)}</strong> = ${esc(val)}</span>`;
    })
    .join("");

  return `<section id="packetParamsSection" class="panel pad packetSection">
    <div class="row"><h2>Parameters &amp; Stock</h2><div class="grow"></div>${preset ? `<span class="tag">${esc(preset)}</span>` : ""}</div>
    ${warnings(paramWarnings)}
    ${baseChips ? `<div class="paramChips">${baseChips}</div>` : ""}
    ${derivedChips ? `<div class="paramChips derivedRow"><span class="minor">Derived:</span> ${derivedChips}</div>` : ""}
  </section>`;
}

function normalizeViewsList(views) {
  if (!views) return [];
  if (Array.isArray(views)) {
    return views.filter((v) => typeof v === "string");
  }
  if (typeof views === "object") {
    return entries(views)
      .filter(([, avail]) => Boolean(avail))
      .map(([name]) => name);
  }
  return [];
}

export async function renderPacket(p, ticket, ctx, selection) {
  const { screen, getGeneration, refresh, go } = ctx;
  const cutButton = p?.kind === "wood" ? btn("packetCut", "Generate checked cut plan") : "";
  const bindCut = () => click("#packetCut", async () => {
    const button = $("#packetCut");
    button.disabled=true;
    button.textContent="Planning and checking stock…";
    try {
      await api("cut", {}, p);
      if(ticket === getGeneration()) await go("packet",p.name,null,{selection});
    } finally {
      button.disabled=false;
      button.textContent="Generate checked cut plan";
    }
  });

  if (!p?.digest) {
    screen.innerHTML =
      title(
        p ? label(p.name) : "Shop Packet",
        "Build this project first to generate its shop packet.",
      ) +
      `<section class="panel pad">${note(
        p
          ? "This design has not been built yet. Build it to generate the orthographic review, cut list, and hardware schedules."
          : "Select or create a project first.",
      )}<div class="actions">${p?.sha ? btn("packetBuild", "Build design", "design", "primary") : btn("packetHome", "Go to Projects", "home", "primary")}</div></section>`;
    click("#packetBuild", async () => {
      await api("build", {}, p);
      await refresh(p.name, "packet", true);
    });
    click("#packetHome", () => go("home"));
    return;
  }

  screen.innerHTML =
    title(
      `${label(p.name)} · Shop Packet`,
      "Loading verified shop packet…",
    ) + '<section class="panel pad"><p role="status">Collecting schedules and orthographic review…</p></section>';

  let data;
  try {
    data = await api("packet", {}, p, { abortKey: "packet" });
  } catch (e) {
    if (isAbortError(e) || ticket !== getGeneration()) return;
    screen.innerHTML =
      title(`${label(p.name)} · Shop Packet`, "Shop packet unavailable") +
      `<section class="panel pad">${note(e.message)}<div class="actions">${cutButton}${btn("packetBuildRetry", "Build design", "design", "primary")}</div></section>`;
    bindCut();
    click("#packetBuildRetry", async () => {
      await api("build", {}, p);
      await refresh(p.name, "packet", true);
    });
    return;
  }

  if (ticket !== getGeneration()) return;

  if (data?.unbuilt) {
    screen.innerHTML =
      title(
        `${label(p.name)} · Shop Packet`,
        "Project requires a verified build before inspecting the shop packet.",
      ) +
      `<section class="panel pad">${note(data.message || "Build this project first to inspect its shop packet.")}<div class="actions">${btn("packetBuild", "Build design", "design", "primary")}</div></section>`;
    click("#packetBuild", async () => {
      await api("build", {}, p);
      await refresh(p.name, "packet", true);
    });
    return;
  }

  const projMeta = data.project || {};
  const rev = projMeta.revision || p.revision || "";
  const storeKey = checklistStorageKey(p.name, rev);
  const checkedSet = loadCheckedSet(storeKey);
  let currentUnits = getUnits(projMeta.units || p.units || "mm");

  const tables = data.tables || {};
  const cutList = normalizeRowsAndCols(tables.cut_list);
  const panels = normalizeRowsAndCols(tables.panels);
  const hardware = normalizeRowsAndCols(tables.hardware);
  const keepouts = normalizeRowsAndCols(tables.keepouts);
  const checklistItems = Array.isArray(tables.checklist)
    ? tables.checklist
    : [];
  const availableViews = normalizeViewsList(data.views);

  const viewLabels = {
    "shop-packet.html": "Download Print HTML",
    "assembly.html": "Assembly Guide HTML",
    "cutting.html": "Cut Plan HTML",
    "labels.html": "Part Labels HTML",
    "model.html": "Standalone 3D HTML",
  };

  const viewButtons = availableViews
    .map(
      (file) =>
        `<button type="button" data-packet-html="${esc(file)}">${icon("download")}${esc(viewLabels[file] || file)}</button>`,
    )
    .join("");

  const inlineSvg = safeInlineSvg(data.review_svg);

  const renderTableCard = (id, titleText, tbl, filterPh, chkPrefix = "") => {
    if (!tbl.rows.length) return "";
    return `<section class="panel pad packetSection">
      <div class="row"><h2>${esc(titleText)} (${tbl.rows.length})</h2><div class="grow"></div>
        <div class="packetTableActions noPrint">
          <button type="button" class="copyBtn" data-table-copy="${esc(id)}" title="Copy visible rows as TSV">Copy</button>
          <button type="button" class="copyBtn" data-table-csv="${esc(id)}" title="Download visible rows as CSV">CSV</button>
        </div>
      </div>
      ${renderSmartTable({
        id,
        caption: titleText,
        columns: tbl.columns,
        rows: tbl.rows,
        filterPlaceholder: filterPh,
        units: currentUnits,
        checklistPrefix: chkPrefix,
        checkedIds: checkedSet,
      })}
    </section>`;
  };

  const editableFields = entries(p.parameters || {}).filter(
    ([, v]) => typeof v === "number" && Number.isFinite(v),
  );
  const designUnits = projMeta.units || p.units || "mm";

  const checklistHtml = checklistItems.length
    ? `<section class="panel pad packetSection">
        <div class="row"><h2>Shop &amp; Assembly Checklist</h2><div class="grow"></div>
          <div class="chkProgressWrap">
            <progress id="packetChkProgress" class="chkProgress" max="1" value="0"></progress>
            <span id="packetChkCounter" class="tag good"></span>
            <button type="button" id="packetChkReset" class="tinyLink noPrint">Reset checklist</button>
          </div>
        </div>
        <ul class="shopChecklist">${checklistItems
          .map((item, idx) => {
            const itemId = String(item.id || `step:${idx + 1}`);
            const chkId = `check:${itemId}`;
            const isChecked = checkedSet.has(chkId);
            return `<li class="${isChecked ? "isDone" : ""}">
              <label class="row">
                <input type="checkbox" class="shop-chk" data-chk-id="${esc(chkId)}" ${isChecked ? "checked" : ""}>
                <span><strong>${esc(item.label || itemId)}</strong>${item.detail ? `<small>${esc(item.detail)}</small>` : ""}</span>
              </label>
            </li>`;
          })
          .join("")}</ul>
      </section>`
    : "";

  const headerActions =
    `<button type="button" id="packetUnitsBtn" aria-pressed="${currentUnits === "in"}">${currentUnits === "in" ? "Units: Imperial (1/16\")" : "Units: Metric (mm)"}</button>` +
    btn("packetPrintBtn", "Print Shop Packet", "print", "primary");

  screen.innerHTML =
    title(
      `${esc(projMeta.title || label(p.name))} · Shop Packet`,
      `${tag(p)} <span class="minor">${label(projMeta.kind || p.kind)} · Rev ${esc(shortRev(rev))}</span>`,
      headerActions,
    ) +
    `<div class="packetLayout" id="packetRoot">
      ${data.guide && !data.guide.cutId ? cutButton : ""}
      ${data.guide ? '<section class="build-along" id="packetGuide"></section>' : ""}
      ${
        availableViews.length
          ? `<div class="packetExportBar noPrint">${viewButtons}</div>`
          : ""
      }
      ${
        inlineSvg
          ? `<section class="panel pad packetSection">
              <div class="row"><h2>Orthographic Review</h2><div class="grow"></div>${btn("packetSvgDl", "Download SVG", "download")}</div>
              <div class="packetSvgWrap"><img class="packetSvgImg" src="${svgURL(formatReviewSvgUnits(inlineSvg, currentUnits))}" alt="Orthographic review drawing"></div>
            </section>`
          : ""
      }
      <div id="packetShopping">${shoppingList(tables.shopping, currentUnits, tables.hardware)}</div>
      ${renderParamsSection(data.params, currentUnits)}
      ${renderRecalDrawer(editableFields, designUnits)}
      ${checklistHtml}
      ${renderTableCard("packet-cutlist", "Cut List", cutList, "Filter cut list…", "cut")}
      ${renderTableCard("packet-panels", "Panels", panels, "Filter panels…", "panel")}
      ${renderTableCard("packet-hardware", "Hardware & Bores", hardware, "Filter hardware & bores…", "hw")}
      ${renderTableCard("packet-keepouts", "Keep-out Zones", keepouts, "Filter keep-outs…", "")}
      ${
        !inlineSvg &&
        !cutList.rows.length &&
        !panels.rows.length &&
        !hardware.rows.length &&
        !checklistItems.length
          ? `<section class="panel pad">${note("This build has no shop packet schedules or SVG review.")}</section>`
          : ""
      }
    </div>`;

  const rootEl = $("#packetRoot");
  const guide = data.guide && mountGuide($("#packetGuide", rootEl), data.guide, view, {
    units: currentUnits, chat: pieceChat(p, ticket, ctx),
    selected: selection?.digest === data.guide.digest ? selection?.id : null,
    stepFile: p.files?.includes("model.step") ? async () => download(p.name+".step",await api("file",{file:"model.step"},p)) : null,
    edit: id => go("design", p.name, null, { selection: { id, digest:data.guide.digest } }),
  });
  if (guide) {
    const onUnits = (event) => {
      if (rootEl.isConnected) applyPacketUnits(event.detail.units);
    };
    window.addEventListener("cad-units-change", onUnits);
    ctx.views.push({
      dispose() {
        window.removeEventListener("cad-units-change", onUnits);
        guide.dispose();
      },
    });
  }
  bindCut();
  bindSmartTable(rootEl);

  const updateChecklistCounter = () => {
    const boxes = all(".shop-chk", rootEl);
    const done = boxes.filter((b) => b.checked).length;
    const counter = $("#packetChkCounter");
    if (counter) counter.textContent = `${done} / ${boxes.length} checked`;
    const prog = $("#packetChkProgress");
    if (prog) {
      prog.max = Math.max(1, boxes.length);
      prog.value = done;
    }
  };

  click("#packetChkReset", async () => {
    if (!checkedSet.size) return;
    const ok = await confirmAction(
      "Clear all checked items for this revision?",
      {
        title: "Reset shop checklist",
        confirmLabel: "Reset checklist",
        cancelLabel: "Keep checks",
        tone: "danger",
      },
    );
    if (!ok) return;
    checkedSet.clear();
    saveCheckedSet(storeKey, checkedSet);
    all(".shop-chk", rootEl).forEach((chk) => {
      chk.checked = false;
      chk.closest("tr")?.classList.remove("row-done");
      chk.closest("li")?.classList.remove("isDone");
    });
    updateChecklistCounter();
    toast("Checklist reset.");
  });

  all("[data-table-copy]", rootEl).forEach((btnEl) => {
    btnEl.onclick = async () => {
      const tableEl = $("#" + btnEl.dataset.tableCopy, rootEl);
      if (!tableEl) return;
      const matrix = extractTableMatrix(tableEl);
      await copyText(toTsv(matrix), "Table");
    };
  });

  all("[data-table-csv]", rootEl).forEach((btnEl) => {
    btnEl.onclick = () => {
      const tableId = btnEl.dataset.tableCsv;
      const tableEl = $("#" + tableId, rootEl);
      if (!tableEl) return;
      const matrix = extractTableMatrix(tableEl);
      const slug = tableId.replace(/^packet-/, "");
      download(
        `${p.name}-${slug}.csv`,
        new Blob([toCsv(matrix)], { type: "text/csv;charset=utf-8" }),
      );
    };
  });

  const recalApplyBtn = $("#packetRecalApply", rootEl);
  if (recalApplyBtn) {
    recalApplyBtn.onclick = async () => {
      const statusEl = $("#packetRecalStatus", rootEl);
      const inputs = all("[data-recal-key]", rootEl);
      const setStatus = (msg, cls = "minor") => {
        if (!statusEl) return;
        statusEl.textContent = msg;
        statusEl.className = cls;
      };
      const changesMap = {};
      for (const inp of inputs) {
        const key = inp.dataset.recalKey;
        const raw = inp.value.trim();
        const parsed = parseDimensionInput(raw, designUnits);
        if (parsed === null) {
          inp.setAttribute("aria-invalid", "true");
          setStatus(
            `Invalid value for ${key}. Use a decimal, fraction (23/32), or mixed number (36 1/2).`,
            "problem",
          );
          return;
        }
        inp.removeAttribute("aria-invalid");
        const saved = Number(p.parameters[key]);
        if (Math.abs(Number(parsed) - saved) > 1e-9) {
          changesMap[key] = parsed;
        }
      }
      if (!Object.keys(changesMap).length) {
        setStatus("No changes to apply.", "minor");
        return;
      }
      recalApplyBtn.disabled = true;
      inputs.forEach((i) => (i.disabled = true));
      setStatus("Previewing changes…", "minor");
      try {
        const res = await api("preview", { changes: changesMap }, p);
        if (ticket !== getGeneration()) return;
        if (res.intent && !res.intent.ok) {
          setStatus("Correction required: saved requirements not met.", "problem");
          return;
        }
        setStatus("Saving and rebuilding shop packet…", "minor");
        await api("save", { changes: changesMap, preview: res.preview }, p);
        if (ticket !== getGeneration()) return;
        await refresh(p.name, "packet", true);
        toast("Stock & dimensions updated.");
      } catch (err) {
        if (!isAbortError(err) && ticket === getGeneration()) {
          setStatus(err.message || "Recalibration failed.", "problem");
        }
      } finally {
        if (ticket === getGeneration()) {
          recalApplyBtn.disabled = false;
          inputs.forEach((i) => (i.disabled = false));
        }
      }
    };
  }

  all(".shop-chk", rootEl).forEach((chk) => {
    chk.onchange = () => {
      const id = chk.dataset.chkId;
      if (chk.checked) checkedSet.add(id);
      else checkedSet.delete(id);
      saveCheckedSet(storeKey, checkedSet);
      chk.closest("tr")?.classList.toggle("row-done", chk.checked);
      chk.closest("li")?.classList.toggle("isDone", chk.checked);
      updateChecklistCounter();
    };
  });
  updateChecklistCounter();

  function applyPacketUnits(next) {
    currentUnits = next;
    const btnEl = $("#packetUnitsBtn");
    if (btnEl) {
      btnEl.setAttribute("aria-pressed", String(currentUnits === "in"));
      btnEl.textContent =
        currentUnits === "in"
          ? 'Units: Imperial (1/16")'
          : "Units: Metric (mm)";
    }
    updateSmartTableUnits(rootEl, currentUnits);
    guide?.setUnits(currentUnits);
    $("#packetShopping", rootEl).innerHTML = shoppingList(tables.shopping, currentUnits, tables.hardware);
    if (inlineSvg) {
      const imgEl = $(".packetSvgImg", rootEl);
      if (imgEl) imgEl.src = svgURL(formatReviewSvgUnits(inlineSvg, currentUnits));
    }
    const paramsHost = $("#packetParamsSection", rootEl);
    if (paramsHost && data.params) {
      paramsHost.outerHTML = renderParamsSection(data.params, currentUnits);
    }
  }
  click("#packetUnitsBtn", () => {
    const next = setUnits(currentUnits === "in" ? "mm" : "in");
    if (next !== currentUnits) applyPacketUnits(next);
  });

  click("#packetPrintBtn", () => window.print());

  if (inlineSvg) {
    click("#packetSvgDl", () => {
      download(
        `${p.name}-review.svg`,
        new Blob([data.review_svg], { type: "image/svg+xml;charset=utf-8" }),
      );
    });
  }

  all("[data-packet-html]", rootEl).forEach((el) => {
    el.onclick = async () => {
      const file = el.dataset.packetHtml;
      el.disabled = true;
      try {
        const res = await api("packet-html", { file }, p);
        const blob =
          res instanceof Blob
            ? res
            : new Blob([res?.html ?? ""], {
                type: "text/html;charset=utf-8",
              });
        download(`${p.name}-${file}`, blob);
      } catch (err) {
        if (!isAbortError(err)) toast(err.message);
      } finally {
        if (el.isConnected) el.disabled = false;
      }
    };
  });
}
