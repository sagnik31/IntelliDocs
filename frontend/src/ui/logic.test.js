import { test } from "node:test";
import assert from "node:assert/strict";
import { ariaSort, controlClass, menuKey, menuPlace, nextSort, selectionState, sortRows, toggleAll, toggleOne } from "./logic.js";

test("a click sorts a new column ascending and flips the same one", () => {
  assert.deepEqual(nextSort(null, "name"), { key: "name", dir: "asc" });
  assert.deepEqual(nextSort({ key: "name", dir: "asc" }, "name"), { key: "name", dir: "desc" });
  assert.deepEqual(nextSort({ key: "name", dir: "desc" }, "date"), { key: "date", dir: "asc" });
  assert.equal(ariaSort({ key: "name", dir: "desc" }, "name"), "descending");
  assert.equal(ariaSort({ key: "name", dir: "desc" }, "date"), "none");
});

test("rows sort naturally, missing values last, ties stable", () => {
  const rows = [{ n: "file10" }, { n: "" }, { n: "file2" }, { n: "File2", id: 2 }];
  assert.deepEqual(
    sortRows(rows, { key: "n", dir: "asc" }).map((r) => r.n),
    ["file2", "File2", "file10", ""]
  );
  assert.deepEqual(
    sortRows(rows, { key: "n", dir: "desc" }).map((r) => r.n),
    ["file10", "file2", "File2", ""]
  );
  assert.deepEqual(sortRows([{ v: 3 }, { v: 20 }, { v: 1 }], { key: "v", dir: "asc" }).map((r) => r.v), [1, 3, 20]);
  assert.equal(sortRows(rows, null), rows);
});

test("selection toggles one and all", () => {
  let s = toggleOne(new Set(), "a");
  assert.deepEqual([...s], ["a"]);
  assert.equal(selectionState(s, ["a", "b"]), "some");
  s = toggleAll(s, ["a", "b"]);
  assert.equal(selectionState(s, ["a", "b"]), "all");
  s = toggleAll(s, ["a", "b"]);
  assert.equal(selectionState(s, ["a", "b"]), "none");
  assert.deepEqual([...toggleOne(new Set(["a"]), "a")], []);
});

test("menu keys wrap and skip disabled items", () => {
  const items = [{}, { disabled: true }, {}];
  assert.equal(menuKey("ArrowDown", 0, items), 2);
  assert.equal(menuKey("ArrowDown", 2, items), 0);
  assert.equal(menuKey("ArrowUp", 0, items), 2);
  assert.equal(menuKey("ArrowDown", -1, items), 0);
  assert.equal(menuKey("ArrowUp", -1, items), 2);
  assert.equal(menuKey("Home", 2, items), 0);
  assert.equal(menuKey("End", 0, items), 2);
  assert.equal(menuKey("x", 0, items), null);
  assert.equal(menuKey("ArrowDown", 0, [{ disabled: true }]), null);
});

test("a menu opens under its button, above it at the screen's foot, and never off a side", () => {
  const menu = { width: 200, height: 120 };
  const screen = { width: 600, height: 900 };
  const at = (left, top) => ({ left, right: left + 70, top, bottom: top + 30 });
  assert.deepEqual(menuPlace(at(480, 100), menu, screen), { left: 350, top: 134 });
  assert.deepEqual(menuPlace(at(100, 100), menu, screen, "left"), { left: 100, top: 134 });
  assert.deepEqual(menuPlace(at(480, 850), menu, screen), { left: 350, top: 726 });
  assert.equal(menuPlace(at(10, 100), menu, screen).left, 4);
  assert.equal(menuPlace(at(580, 100), menu, screen).left, 396);
  // No room above either: stay below, where the page can scroll to it.
  assert.equal(menuPlace(at(480, 50), menu, { width: 600, height: 150 }).top, 84);
});

test("a form control is full width unless it is given a width", () => {
  const widths = (c) => controlClass(c).split(" ").filter((x) => /(^|:)w-/.test(x));
  assert.deepEqual(widths(), ["w-full"]);
  assert.deepEqual(widths("mt-2 max-w-sm"), ["w-full"]);
  assert.deepEqual(widths("w-auto"), ["w-auto"]);
  assert.deepEqual(widths("mt-2 w-64"), ["w-64"]);
  assert.deepEqual(widths("sm:w-64"), ["w-full", "sm:w-64"]);
  assert.ok(controlClass("w-auto").includes("max-w-full"));
});
