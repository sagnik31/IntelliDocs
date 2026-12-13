import { test } from "node:test";
import assert from "node:assert/strict";
import {
  HIGH_FALLBACK_RATE,
  OLD_QUEUE_S,
  exporterLine,
  fallbackRate,
  filingNote,
  filingRows,
  formatMs,
  formatShare,
  queueLine,
  routingNote,
  routingRows,
  stepRows,
  tiles,
  windowOf,
  workerLine,
} from "./metrics.js";

const live = (breakers = []) => ({ breakers, worker: { state: "idle", job: null }, exporter: { queued: 0, dropped: 0, failed: 0 } });
const base = { queue: [], models: [], review: [], steps: [], live: live() };
const tile = (m, id) => tiles({ ...base, ...m }).find((t) => t.id === id);
const calls = (role, n, source = "run") => ({ role, calls: n, source });

test("the window comes from the address, a day otherwise", () => {
  assert.equal(windowOf("?window=hour"), "hour");
  assert.equal(windowOf("?window=year"), "day");
  assert.equal(windowOf(""), "day");
});

test("durations read in their own unit", () => {
  assert.equal(formatMs(null), "–");
  assert.equal(formatMs(0), "0 ms");
  assert.equal(formatMs(999.7), "1.0 s");
  assert.equal(formatMs(12345), "12.3 s");
  assert.equal(formatMs(59990), "1 min");
  assert.equal(formatMs(250000), "4 min 10 s");
  assert.equal(formatMs(7500000), "2 h 5 min");
});

test("a share never rounds to none or all when it isn't", () => {
  assert.equal(formatShare(0, 0), "–");
  assert.equal(formatShare(0, 5), "0%");
  assert.equal(formatShare(1, 4), "25%");
  assert.equal(formatShare(1, 1000), "<1%");
  assert.equal(formatShare(999, 1000), ">99%");
  assert.equal(formatShare(5, 5), "100%");
});

test("an old queue warns, a short wait doesn't", () => {
  const queue = (s) => ({ queue: [{ queued: 2, running: 0, oldest_queued_s: s }, { queued: 0, running: 1, oldest_queued_s: null }] });
  assert.equal(tile(queue(OLD_QUEUE_S), "queue").warn, false);
  const old = tile(queue(OLD_QUEUE_S + 1), "queue");
  assert.equal(old.warn, true);
  assert.equal(old.value, "2");
  assert.equal(tile({}, "queue").note, "Nothing waits");
});

test("an open breaker warns and names the model; so does a silent AI service", () => {
  const open = tile({ live: live([{ model: "a", state: "closed" }, { model: "b", state: "open", retry_in_s: 40 }]) }, "breakers");
  assert.deepEqual([open.value, open.note, open.warn], ["1 skipped", "b, retried in 40.0 s", true]);
  assert.equal(tile({ live: live([{ model: "a", state: "closed" }]) }, "breakers").warn, false);
  assert.equal(tile({ live: null }, "breakers").warn, true);
  assert.equal(tile({}, "breakers").value, "Not used yet");
});

test("the fallback rate is of the runs' reading calls, and warns only on enough of them", () => {
  const models = [calls("primary", 7), calls("fallback", 3), calls("router", 50), calls("fallback", 9, "chat")];
  assert.deepEqual(fallbackRate(models), { fallback: 3, total: 10, rate: 0.3 });
  assert.ok(0.3 > HIGH_FALLBACK_RATE);
  assert.equal(tile({ models }, "fallback").warn, true);
  assert.equal(tile({ models: [calls("fallback", 2)] }, "fallback").warn, false);
  assert.equal(tile({ models: [] }, "fallback").value, "–");
});

test("the review rate is over every domain", () => {
  const review = [{ documents: 3, needs_review: 1 }, { documents: 5, needs_review: 1 }];
  assert.deepEqual([tile({ review }, "review").value, tile({ review }, "review").note], ["25%", "2 of 8 documents"]);
});

test("steps are in the pipeline's order with their bars", () => {
  const rows = stepRows([
    { node: "finish", p50_ms: 1, p95_ms: 2 },
    { node: "new_node", p50_ms: 1, p95_ms: 1 },
    { node: "transcribe", p50_ms: 50, p95_ms: 100 },
    { node: "route", p50_ms: 5, p95_ms: 10 },
  ]);
  assert.deepEqual(rows.map((r) => r.node), ["transcribe", "route", "finish", "new_node"]);
  assert.deepEqual([rows[0].label, rows[0].p50Width, rows[0].p95Width], ["transcribe (per page)", 50, 100]);
});

test("routing and filing are shares with a note", () => {
  const r = { rule: 3, model: 1, user: 0, waiting: 0, model_routes: 2, model_confirmed: 1, model_changed: 1 };
  assert.deepEqual(routingRows(r).map((x) => x.share), ["75%", "25%", "0%", "0%"]);
  assert.match(routingNote(r), /2 choices .* 1 confirmed and 1 changed/);
  assert.match(routingNote({ model_routes: 0 }), /no domain/);
  const f = { folder: 1, new_folder: 1, unassigned: 0, other: 0, moved: 1 };
  assert.equal(filingRows(f)[0].share, "50%");
  assert.equal(filingNote(f), "1 document moved by a person after filing.");
});

test("the queue, the worker and lost spans in words", () => {
  assert.equal(queueLine({ done: 12, failed: 1, parked: 0, takeovers: 2 }), "12 done, 1 failed, 2 picked up again");
  assert.equal(queueLine({ done: 1, stopped: 2 }), "1 done, 2 stopped by a person");
  assert.equal(workerLine(null), "The AI service did not answer");
  assert.equal(workerLine({ worker: { state: "running", job: "process" } }), "Worker reading a document");
  assert.equal(exporterLine(base), "");
  assert.match(exporterLine({ ...base, api_exporter: { dropped: 1, failed: 2 } }), /1 span dropped and 2 exports failed/);
});
