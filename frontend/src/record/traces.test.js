import { test } from "node:test";
import assert from "node:assert/strict";
import { SLOW_MS, attributeRows, filtersOf, isSlow, orphanLine, spanStatus, spanType, ticks, traceDuration, waterfall } from "./traces.js";

const T0 = Date.parse("2026-12-10T09:00:00Z");
const iso = (s) => new Date(T0 + s * 1000).toISOString();
const span = (id, parent, from, to, more = {}) => ({
  span_id: id,
  parent_span_id: parent,
  name: id,
  kind: "internal",
  status: "ok",
  started_at: iso(from),
  ended_at: to === null ? null : iso(to),
  attributes: {},
  ...more,
});

test("each span stands under its parent, siblings in the order they began", () => {
  const { rows, total, orphans } = waterfall(
    [span("call", "step2", 6, 8), span("step2", "run", 5, 10), span("step1", "run", 2, 5), span("run", "req", 2, 10), span("req", null, 0, 1)],
    iso(20)
  );
  assert.deepEqual(
    rows.map((r) => [r.span.span_id, r.depth]),
    [["req", 0], ["run", 1], ["step1", 2], ["step2", 2], ["call", 3]]
  );
  assert.equal(total, 10000);
  assert.equal(orphans, 0);
  const call = rows[4];
  assert.deepEqual([call.left, call.width, call.duration, call.offset], [60, 20, 2000, 6000]);
});

test("a span with a missing parent stands at the root and is counted", () => {
  const { rows, orphans } = waterfall([span("run", "gone", 2, 4), span("step", "run", 2, 3)], iso(9));
  assert.deepEqual(rows.map((r) => [r.span.span_id, r.depth, r.orphan]), [["run", 0, true], ["step", 1, false]]);
  assert.equal(orphans, 1);
  assert.equal(orphanLine(0), "");
  assert.match(orphanLine(1), /^1 span has/);
  assert.match(orphanLine(3), /^3 spans have/);
});

test("spans that name each other as parent are still shown once", () => {
  const { rows } = waterfall([span("a", "b", 0, 1), span("b", "a", 0, 1)], iso(2));
  assert.deepEqual(rows.map((r) => r.span.span_id).sort(), ["a", "b"]);
});

test("a running span lasts until the trace was read", () => {
  const { rows, total } = waterfall([span("run", null, 0, null, { status: "running" })], iso(30));
  assert.equal(rows[0].duration, 30000);
  assert.equal(total, 30000);
  assert.equal(spanStatus(rows[0]).word, "Running");
});

test("slow is by what the span is; a failure is said first", () => {
  const request = (d) => span("r", null, 0, d, { kind: "server" });
  const limit = SLOW_MS.request / 1000;
  assert.equal(isSlow(request(limit), T0), true);
  assert.equal(isSlow(request(limit - 0.1), T0), false);
  assert.equal(isSlow(span("run", null, 0, 99999), T0), false);
  assert.equal(spanType(span("queue wait", null, 0, 1)), "wait");
  assert.equal(spanType(span("x", null, 0, 1, { attributes: { "intellidocs.node": "parse" } })), "step");
  assert.equal(spanType(span("x", null, 0, 1, { attributes: { "gen_ai.operation.name": "chat" } })), "model");
  assert.equal(spanStatus({ span: request(9), slow: true }).word, "Slow");
  assert.equal(spanStatus({ span: { ...request(9), status: "failed" }, slow: true }).word, "Failed");
  assert.equal(spanStatus({ span: request(1), slow: false }).word, "OK");
});

test("the list's filters come from the address, work of any status otherwise", () => {
  assert.deepEqual(filtersOf("?kind=question&status=failed"), { kind: "question", status: "failed" });
  assert.deepEqual(filtersOf("?kind=x&status=x"), { kind: "work", status: "" });
});

test("attributes, ticks and durations read plainly", () => {
  assert.deepEqual(attributeRows({ attributes: { "intellidocs.run_id": "9", "gen_ai.usage.input_tokens": 12 } }), [
    { key: "gen_ai.usage.input_tokens", label: "usage input tokens", value: "12" },
    { key: "intellidocs.run_id", label: "run id", value: "9" },
  ]);
  assert.deepEqual(ticks(10000), ["0 ms", "5.0 s", "10.0 s"]);
  assert.equal(traceDuration({ started_at: iso(0), ended_at: iso(3) }), "3.0 s");
  assert.equal(traceDuration({ started_at: iso(0), ended_at: null }), "Running");
});
