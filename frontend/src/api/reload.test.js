// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { RELOAD_GAP_MS, shouldReload } from "./reload.js";

const base = { visible: true, busy: false, lastLoad: 0, now: RELOAD_GAP_MS };

test("a page coming back into view reads again", () => {
  assert.equal(shouldReload(base), true);
  assert.equal(shouldReload({ ...base, lastLoad: null, now: 1 }), true);
});

test("a hidden page never reads again", () => {
  assert.equal(shouldReload({ ...base, visible: false }), false);
});

test("a busy page (loading, polling, printing) doesn't read again", () => {
  assert.equal(shouldReload({ ...base, busy: true }), false);
});

test("reads at most once every few seconds", () => {
  assert.equal(shouldReload({ ...base, now: RELOAD_GAP_MS - 1 }), false);
  assert.equal(shouldReload({ ...base, lastLoad: 1000, now: 1000 + RELOAD_GAP_MS }), true);
  assert.equal(shouldReload({ ...base, gap: 100, now: 99 }), false);
});
