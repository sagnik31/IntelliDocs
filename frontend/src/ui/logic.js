// src/ui/logic.js
//
// The components' plain decisions, kept out of React so Node's test runner
// covers them: table sorting and selection, menu keys, and a form control's
// classes.

// The next sort after a click on a column: a new column sorts ascending,
// the same one flips.
export function nextSort(sort, key) {
  if (!sort || sort.key !== key) return { key, dir: "asc" };
  return { key, dir: sort.dir === "asc" ? "desc" : "asc" };
}

// Rows sorted by a column; `value(row, key)` gives what is compared.
// Missing values go last whichever way; ties keep their order.
export function sortRows(rows, sort, value = (row, key) => row[key]) {
  if (!sort) return rows;
  const sign = sort.dir === "desc" ? -1 : 1;
  return rows
    .map((row, i) => ({ row, i, v: value(row, sort.key) }))
    .sort((a, b) => {
      const am = a.v === null || a.v === undefined || a.v === "";
      const bm = b.v === null || b.v === undefined || b.v === "";
      if (am || bm) return am === bm ? a.i - b.i : am ? 1 : -1;
      const c =
        typeof a.v === "number" && typeof b.v === "number"
          ? a.v - b.v
          : String(a.v).localeCompare(String(b.v), undefined, { numeric: true, sensitivity: "base" });
      return c === 0 ? a.i - b.i : c * sign;
    })
    .map((x) => x.row);
}

// aria-sort for a header.
export function ariaSort(sort, key) {
  if (!sort || sort.key !== key) return "none";
  return sort.dir === "asc" ? "ascending" : "descending";
}

// Selection as a Set of ids: one toggled, or all toggled (all selected
// clears, else every id is selected).
export function toggleOne(selected, id) {
  const next = new Set(selected);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}

export function toggleAll(selected, ids) {
  const all = ids.length > 0 && ids.every((id) => selected.has(id));
  return all ? new Set() : new Set(ids);
}

// The selection's header checkbox: "all", "some" or "none".
export function selectionState(selected, ids) {
  const n = ids.filter((id) => selected.has(id)).length;
  if (n === 0) return "none";
  return n === ids.length ? "all" : "some";
}

// The item a key moves a menu's focus to, or null when the key isn't one
// the menu handles. Disabled items are skipped.
export function menuKey(key, index, items) {
  const enabled = items.map((it, i) => (it.disabled ? -1 : i)).filter((i) => i >= 0);
  if (enabled.length === 0) return null;
  const pos = enabled.indexOf(index);
  const n = enabled.length;
  switch (key) {
    case "ArrowDown":
      return pos < 0 ? enabled[0] : enabled[(pos + 1) % n];
    case "ArrowUp":
      return pos < 0 ? enabled[n - 1] : enabled[(pos - 1 + n) % n];
    case "Home":
      return enabled[0];
    case "End":
      return enabled[enabled.length - 1];
    default:
      return null;
  }
}

// Where an open menu goes on the screen: under its button, above it when
// there is no room below but there is above, and never off either side.
// `button` is its box on the screen; `menu` and `screen` are sizes.
export function menuPlace(button, menu, screen, align = "right", gap = 4) {
  const wanted = align === "right" ? button.right - menu.width : button.left;
  const left = Math.max(gap, Math.min(wanted, screen.width - menu.width - gap));
  const below = button.bottom + gap;
  const above = button.top - gap - menu.height;
  const top = below + menu.height > screen.height && above >= 0 ? above : below;
  return { left, top };
}

const CONTROL =
  "max-w-full rounded-md border border-line-strong bg-surface px-2.5 py-1.5 text-sm text-fg placeholder:text-faint disabled:opacity-60";

// A form control's classes: as wide as its container, unless the caller
// gives a width (w-*). Both can't be listed: the stylesheet's order, not the
// list's, decides between two widths, and w-full comes last there. A width
// for one screen size only (sm:w-64) adds to the full width.
export function controlClass(className = "") {
  const own = className.split(/\s+/).some((c) => c.startsWith("w-"));
  return [own ? "" : "w-full", CONTROL, className].filter(Boolean).join(" ");
}
