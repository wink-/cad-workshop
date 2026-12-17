// Reusable sortable, filterable, unit-aware responsive table component.
// Uses native Invoker Commands (command="--sort") with feature-detected fallback,
// in-place <tr> DOM reordering (moveBefore/appendChild), and @container card layout.

import { esc, fmtDims, fmtLen, getUnits, icon } from "./ui.js";

const collator = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "base",
});

function normalizeCol(col, index) {
  if (typeof col === "string") {
    return { key: index, label: col, type: "text", sortable: true };
  }
  return {
    key: col.key ?? index,
    label: col.label ?? String(col.key ?? index),
    type: col.type || "text",
    sortable: col.sortable !== false,
    align: col.align || (col.type === "number" || col.type === "length_mm" ? "right" : "left"),
    format: col.format || null,
    cellClass: col.cellClass || "",
    isRowHeader: Boolean(col.isRowHeader),
  };
}

function formatCell(col, rawVal, row, units) {
  if (typeof col.format === "function") {
    return col.format(rawVal, row, units);
  }
  if (col.type === "dims_mm") {
    if (!Array.isArray(rawVal) || !rawVal.length) return "—";
    return esc(fmtDims(rawVal, units));
  }
  if (col.type === "length_mm") {
    if (rawVal === null || rawVal === undefined || rawVal === "") return "—";
    const num = Number(rawVal);
    return Number.isFinite(num) ? esc(fmtLen(num, units)) : esc(rawVal);
  }
  if (rawVal === null || rawVal === undefined || rawVal === "") return "—";
  if (Array.isArray(rawVal)) return esc(rawVal.join(" × "));
  if (typeof rawVal === "number") return esc(+rawVal.toFixed(4));
  if (typeof rawVal === "object") return esc(JSON.stringify(rawVal));
  return esc(rawVal);
}

function rawSortValue(col, rawVal) {
  if (rawVal === null || rawVal === undefined || rawVal === "") return "";
  if (col.type === "dims_mm" && Array.isArray(rawVal)) {
    return rawVal.map((v) => Number(v) || 0).join(" × ");
  }
  if (col.type === "number" || col.type === "length_mm") {
    const n = Number(rawVal);
    return Number.isFinite(n) ? String(n) : "";
  }
  if (Array.isArray(rawVal)) return rawVal.join(" ");
  if (typeof rawVal === "object") return JSON.stringify(rawVal);
  return String(rawVal);
}

export function renderSmartTable({
  id,
  caption = "",
  columns = [],
  rows = [],
  filterPlaceholder = "",
  emptyText = "No matching rows.",
  units = getUnits(),
  checklistPrefix = "",
  checkedIds = null,
}) {
  const cols = columns.map(normalizeCol);
  const capId = `${id}-cap`;
  const hasChecklist = Boolean(checklistPrefix);

  const thCells = [
    hasChecklist ? '<th scope="col" class="chk-col" aria-label="Done">✓</th>' : "",
    ...cols.map((col, idx) => {
      const cls = col.align === "right" ? ' class="numCol"' : "";
      if (!col.sortable) {
        return `<th scope="col"${cls}>${esc(col.label)}</th>`;
      }
      return `<th scope="col" data-type="${esc(col.type)}" data-col="${idx}"${cls}><button type="button" class="sortBtn" aria-description="Sortable" commandfor="${esc(id)}" command="--sort"><span>${esc(col.label)}</span><span class="sortMark" aria-hidden="true"></span></button></th>`;
    }),
  ].join("");

  const bodyRows = rows
    .map((row, rowIdx) => {
      const rowKey = Array.isArray(row)
        ? String(row[0] ?? rowIdx + 1)
        : String(row.id ?? row.name ?? row.part ?? row.label ?? rowIdx + 1);
      const chkId = hasChecklist
        ? `${checklistPrefix}:${rowIdx + 1}:${rowKey}`
        : "";
      const isChecked = Boolean(chkId && checkedIds?.has(chkId));

      const cells = [
        hasChecklist
          ? `<td class="chk-cell" data-label="Done"><input type="checkbox" class="shop-chk" data-chk-id="${esc(chkId)}" ${isChecked ? "checked" : ""} aria-label="Check ${esc(rowKey)}"></td>`
          : "",
        ...cols.map((col, colIdx) => {
          const rawVal = Array.isArray(row) ? row[colIdx] : row?.[col.key];
          const valStr = rawSortValue(col, rawVal);
          const display = formatCell(col, rawVal, row, units);
          const mmAttr =
            col.type === "length_mm" && Number.isFinite(Number(rawVal))
              ? ` data-mm-val="${esc(Number(rawVal))}"`
              : col.type === "dims_mm" && Array.isArray(rawVal) && rawVal.length
                ? ` data-mm-dims="${esc(rawVal.map((v) => Number(v) || 0).join(","))}"`
                : "";
          const clsList = [
            col.align === "right" ? "numCell" : "",
            col.cellClass,
          ]
            .filter(Boolean)
            .join(" ");
          const clsAttr = clsList ? ` class="${esc(clsList)}"` : "";
          const tagName = col.isRowHeader ? "th" : "td";
          const scopeAttr = col.isRowHeader ? ' scope="row"' : "";
          return `<${tagName}${scopeAttr}${clsAttr} data-label="${esc(col.label)}" data-value="${esc(valStr)}"${mmAttr}>${display}</${tagName}>`;
        }),
      ].join("");

      const searchText = cols
        .map((col, colIdx) => {
          const v = Array.isArray(row) ? row[colIdx] : row?.[col.key];
          return rawSortValue(col, v);
        })
        .join(" ")
        .toLowerCase();

      return `<tr${isChecked ? ' class="row-done"' : ""} data-search="${esc(searchText)}">${cells}</tr>`;
    })
    .join("");

  const filterHtml = filterPlaceholder
    ? `<div class="smartTableBar"><label class="search">${icon("search")}<input type="search" data-table-filter="${esc(id)}" aria-label="${esc(filterPlaceholder)}" placeholder="${esc(filterPlaceholder)}"></label><span class="minor smartTableCount" data-table-count="${esc(id)}">${rows.length} row${rows.length === 1 ? "" : "s"}</span></div>`
    : "";

  return `<div class="smartTableBlock" data-smart-table="${esc(id)}">
    ${filterHtml}
    <div tabindex="0" role="region" aria-labelledby="${esc(capId)}" class="table-wrapper">
      <table id="${esc(id)}" class="smartTable">
        <caption id="${esc(capId)}" class="${caption ? "tableCaption" : "srOnly"}">${esc(caption || "Data table")}</caption>
        <thead><tr>${thCells}</tr></thead>
        <tbody>${bodyRows}</tbody>
      </table>
    </div>
    <p class="emptyNotice minor" data-table-empty="${esc(id)}" ${rows.length ? "hidden" : ""}>${esc(emptyText)}</p>
    <p class="srOnly" role="status" data-table-status="${esc(id)}"></p>
  </div>`;
}

export function updateSmartTableUnits(rootEl, units) {
  if (!rootEl) return;
  rootEl.querySelectorAll("[data-mm-val]").forEach((cell) => {
    const num = Number(cell.dataset.mmVal);
    if (!Number.isFinite(num)) return;
    cell.textContent = fmtLen(num, units);
    cell.title = units === "in" ? `${+num.toFixed(2)} mm` : "";
  });
  rootEl.querySelectorAll("[data-mm-dims]").forEach((cell) => {
    const nums = cell.dataset.mmDims.split(",").map(Number);
    if (!nums.length || nums.some((n) => !Number.isFinite(n))) return;
    cell.textContent = fmtDims(nums, units);
    cell.title = units === "in" ? `${nums.map((v) => +v.toFixed(2)).join(" × ")} mm` : "";
  });
}

export function bindSmartTable(rootEl, opts = {}) {
  if (!rootEl) return;
  const blocks = rootEl.matches("[data-smart-table]")
    ? [rootEl]
    : [...rootEl.querySelectorAll("[data-smart-table]")];

  for (const block of blocks) {
    const id = block.dataset.smartTable;
    const tableEl = block.querySelector("table");
    const tbody = tableEl?.tBodies?.[0];
    const statusEl = block.querySelector(`[data-table-status="${id}"]`);
    const countEl = block.querySelector(`[data-table-count="${id}"]`);
    const emptyEl = block.querySelector(`[data-table-empty="${id}"]`);
    const filterEl = block.querySelector(`[data-table-filter="${id}"]`);
    if (!tableEl || !tbody) continue;

    function sortBy(button) {
      const th = button.closest("th");
      if (!th) return;
      const direction =
        th.getAttribute("aria-sort") === "ascending"
          ? "descending"
          : "ascending";
      const headerRow = tableEl.tHead?.rows?.[0];
      if (headerRow) {
        for (const header of headerRow.cells) {
          header.removeAttribute("aria-sort");
        }
      }
      th.setAttribute("aria-sort", direction);

      const cellIndex = th.cellIndex;
      const type = th.dataset.type || "text";
      const factor = direction === "ascending" ? 1 : -1;
      const rows = [...tbody.rows];
      const keyed = rows.map((row, idx) => {
        const cell = row.cells[cellIndex];
        const raw = cell?.dataset?.value ?? cell?.textContent?.trim() ?? "";
        const num =
          type === "number" || type === "length_mm" ? Number(raw) : NaN;
        return { row, idx, raw, num };
      });

      keyed.sort((a, b) => {
        if (type === "number" || type === "length_mm") {
          const aOk = Number.isFinite(a.num) && a.raw !== "";
          const bOk = Number.isFinite(b.num) && b.raw !== "";
          if (aOk && bOk) return factor * (a.num - b.num) || a.idx - b.idx;
          if (aOk !== bOk) return aOk ? -1 : 1;
        }
        return factor * collator.compare(a.raw, b.raw) || a.idx - b.idx;
      });

      const reorder = () => {
        for (const { row } of keyed) {
          if (typeof tbody.moveBefore === "function") {
            tbody.moveBefore(row, null);
          } else {
            tbody.appendChild(row);
          }
        }
      };
      if (
        typeof tableEl.startViewTransition === "function" &&
        !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches &&
        keyed.length <= 120
      ) {
        try {
          tableEl.startViewTransition(reorder);
        } catch {
          reorder();
        }
      } else {
        reorder();
      }

      if (statusEl) {
        statusEl.textContent = `Sorted by ${button.textContent.trim()}, ${direction}, ${rows.length} rows`;
      }
    }

    tableEl.addEventListener("command", (event) => {
      if (event.command === "--sort" && event.source) {
        sortBy(event.source);
      }
    });

    if (!("commandForElement" in HTMLButtonElement.prototype)) {
      tableEl.tHead
        ?.querySelectorAll('button[command="--sort"]')
        .forEach((button) => {
          button.addEventListener("click", () => sortBy(button));
        });
    }

    if (filterEl) {
      filterEl.addEventListener("input", () => {
        const q = filterEl.value.trim().toLowerCase();
        let visible = 0;
        for (const row of tbody.rows) {
          const match = !q || (row.dataset.search || row.textContent.toLowerCase()).includes(q);
          row.hidden = !match;
          if (match) visible++;
        }
        if (countEl) {
          countEl.textContent = `${visible} row${visible === 1 ? "" : "s"}`;
        }
        if (emptyEl) {
          emptyEl.hidden = visible > 0;
        }
        if (statusEl) {
          statusEl.textContent = `${visible} matching row${visible === 1 ? "" : "s"}`;
        }
        if (opts.onFilter) opts.onFilter(q, visible);
      });
    }
  }
}
