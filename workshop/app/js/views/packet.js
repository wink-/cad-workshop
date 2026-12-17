// Shop Packet tab view: inline review.svg, sortable/filterable/unit-aware
// Cut List, Panels, Hardware/Bores, and Keep-outs tables, parameter chips,
// persistent per-revision shop checklist, print, and CSP-safe HTML exports.

import { api, isAbortError } from "../api.js";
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
  download,
  entries,
  esc,
  fmtLen,
  getUnits,
  icon,
  label,
  note,
  setUnits,
  svgURL,
  tag,
  title,
  toast,
  warnings,
} from "../ui.js";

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

function safeInlineSvg(svgText) {
  if (!svgText || typeof svgText !== "string") return "";
  const cleaned = svgText
    .replace(/^\s*(?:<\?[^?]*\?>\s*|<!DOCTYPE[^>]*>\s*)+/gi, "")
    .trim();
  if (!cleaned.toLowerCase().includes("<svg")) return "";
  if (/<script\b/i.test(cleaned) || /\bon\w+\s*=/i.test(cleaned)) return "";
  return cleaned;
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

export async function renderPacket(p, ticket, ctx) {
  const { screen, getGeneration, refresh, go } = ctx;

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
      `<section class="panel pad">${note(e.message)}<div class="actions">${btn("packetBuildRetry", "Build design", "design", "primary")}</div></section>`;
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
      <div class="row"><h2>${esc(titleText)} (${tbl.rows.length})</h2><div class="grow"></div></div>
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

  const checklistHtml = checklistItems.length
    ? `<section class="panel pad packetSection">
        <div class="row"><h2>Shop &amp; Assembly Checklist</h2><div class="grow"></div><span id="packetChkCounter" class="tag good"></span></div>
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
      `${tag(p)} <span class="minor">${label(projMeta.kind || p.kind)} · Rev ${esc(rev.slice(0, 8))}</span>`,
      headerActions,
    ) +
    `<div class="packetLayout" id="packetRoot">
      ${
        availableViews.length
          ? `<div class="packetExportBar noPrint">${viewButtons}</div>`
          : ""
      }
      ${
        inlineSvg
          ? `<section class="panel pad packetSection">
              <div class="row"><h2>Orthographic Review</h2><div class="grow"></div>${btn("packetSvgDl", "Download SVG", "download")}</div>
              <div class="packetSvgWrap"><img class="packetSvgImg" src="${svgURL(inlineSvg)}" alt="Orthographic review drawing"></div>
            </section>`
          : ""
      }
      ${renderParamsSection(data.params, currentUnits)}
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
  bindSmartTable(rootEl);

  const updateChecklistCounter = () => {
    const boxes = all(".shop-chk", rootEl);
    const done = boxes.filter((b) => b.checked).length;
    const counter = $("#packetChkCounter");
    if (counter) counter.textContent = `${done} / ${boxes.length} checked`;
  };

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

  click("#packetUnitsBtn", () => {
    currentUnits = setUnits(currentUnits === "in" ? "mm" : "in");
    const btnEl = $("#packetUnitsBtn");
    if (btnEl) {
      btnEl.setAttribute("aria-pressed", String(currentUnits === "in"));
      btnEl.textContent =
        currentUnits === "in"
          ? 'Units: Imperial (1/16")'
          : "Units: Metric (mm)";
    }
    updateSmartTableUnits(rootEl, currentUnits);
    const paramsHost = $("#packetParamsSection", rootEl);
    if (paramsHost && data.params) {
      paramsHost.outerHTML = renderParamsSection(data.params, currentUnits);
    }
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
