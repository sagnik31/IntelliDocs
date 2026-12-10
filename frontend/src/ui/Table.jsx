// src/ui/Table.jsx
//
// A table of rows with sortable headers, optional row selection, and its
// empty and loading rows. Columns: { key, header, render(row), sortValue?,
// sortable?, className? }. Sorting and selection decisions are in
// logic.js.
import React, { useMemo, useState } from "react";
import Icon from "./Icon.jsx";
import { Skeleton } from "./Card.jsx";
import { ariaSort, nextSort, selectionState, sortRows, toggleAll, toggleOne } from "./logic.js";

export default function Table({
  columns,
  rows,
  rowKey = (row) => row.id,
  loading = false,
  empty = "Nothing here yet.",
  selected,
  onSelect,
  initialSort = null,
  caption,
}) {
  const [sort, setSort] = useState(initialSort);
  const sorted = useMemo(() => {
    const col = columns.find((c) => c.key === sort?.key);
    const value = (row, key) => (col?.sortValue ? col.sortValue(row) : row[key]);
    return sortRows(rows || [], sort, value);
  }, [rows, sort, columns]);
  const ids = sorted.map(rowKey);
  const selecting = Boolean(selected && onSelect);
  const state = selecting ? selectionState(selected, ids) : "none";
  const span = columns.length + (selecting ? 1 : 0);

  return (
    // relative: a hidden (absolute) label in the table stays in this box,
    // or it would widen the page on a narrow screen.
    <div className="relative overflow-x-auto">
      <table className="w-full text-sm">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-faint">
            {selecting && (
              <th scope="col" className="w-8 py-2 pl-3">
                <input
                  type="checkbox"
                  aria-label="Select every row"
                  className="h-4 w-4 accent-primary"
                  checked={state === "all"}
                  ref={(el) => el && (el.indeterminate = state === "some")}
                  onChange={() => onSelect(toggleAll(selected, ids))}
                />
              </th>
            )}
            {columns.map((c) => (
              <th key={c.key} scope="col" aria-sort={c.sortable ? ariaSort(sort, c.key) : undefined} className={`py-2 pl-3 pr-3 font-medium ${c.className || ""}`}>
                {c.sortable ? (
                  <button type="button" className="inline-flex items-center gap-1 uppercase hover:text-fg" onClick={() => setSort(nextSort(sort, c.key))}>
                    {c.header}
                    {sort?.key === c.key && <Icon name="chevronDown" className={`h-3 w-3 ${sort.dir === "asc" ? "rotate-180" : ""}`} />}
                  </button>
                ) : (
                  c.header
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {loading &&
            [0, 1, 2].map((i) => (
              <tr key={`loading-${i}`} className="border-b border-line">
                <td colSpan={span} className="px-3 py-3">
                  <Skeleton />
                </td>
              </tr>
            ))}
          {!loading && sorted.length === 0 && (
            <tr>
              <td colSpan={span} className="px-3 py-8 text-center text-muted">
                {empty}
              </td>
            </tr>
          )}
          {!loading &&
            sorted.map((row) => {
              const id = rowKey(row);
              const on = selecting && selected.has(id);
              return (
                <tr key={id} className={`border-b border-line align-top ${on ? "bg-info-soft" : "hover:bg-subtle"}`}>
                  {selecting && (
                    <td className="py-2 pl-3">
                      <input
                        type="checkbox"
                        aria-label="Select row"
                        className="h-4 w-4 accent-primary"
                        checked={on}
                        onChange={() => onSelect(toggleOne(selected, id))}
                      />
                    </td>
                  )}
                  {columns.map((c) => (
                    <td key={c.key} className={`py-2 pl-3 pr-3 ${c.className || ""}`}>
                      {c.render ? c.render(row) : row[c.key]}
                    </td>
                  ))}
                </tr>
              );
            })}
        </tbody>
      </table>
    </div>
  );
}
