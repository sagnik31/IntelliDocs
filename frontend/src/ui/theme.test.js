import { test } from "node:test";
import assert from "node:assert/strict";
import { THEME_KEY, applyTheme, readTheme, saveTheme } from "./theme.js";

function memory() {
  const m = new Map();
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k), m };
}

test("an unknown or missing choice is the system's", () => {
  const s = memory();
  assert.equal(readTheme(s), "system");
  s.setItem(THEME_KEY, "purple");
  assert.equal(readTheme(s), "system");
  assert.equal(readTheme(null), "system");
});

test("a choice is kept, and system clears it", () => {
  const s = memory();
  assert.equal(saveTheme(s, "dark"), "dark");
  assert.equal(readTheme(s), "dark");
  saveTheme(s, "system");
  assert.equal(s.m.has(THEME_KEY), false);
});

test("blocked storage never throws", () => {
  const blocked = {
    getItem() {
      throw new Error("blocked");
    },
    setItem() {
      throw new Error("blocked");
    },
    removeItem() {
      throw new Error("blocked");
    },
  };
  assert.equal(readTheme(blocked), "system");
  assert.equal(saveTheme(blocked, "light"), "light");
});

test("the root carries a chosen theme only", () => {
  const attrs = {};
  const root = { setAttribute: (k, v) => (attrs[k] = v), removeAttribute: (k) => delete attrs[k] };
  applyTheme(root, "dark");
  assert.equal(attrs["data-theme"], "dark");
  applyTheme(root, "system");
  assert.equal(attrs["data-theme"], undefined);
});
