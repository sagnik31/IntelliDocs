// src/record/traces.js
//
// The trace screens: a trace's spans as a waterfall (the tree, its order,
// each bar's place on the shared time axis), which spans are failed or
// slow, and the list's filters. The spans hold ids, names, counts and
// timings, never content. See docs/adr/0006-durable-traceable-runs.md.
import { formatMs } from "./metrics.js";

// A span is slow from these on, by what it is; one not named here is never
// marked.
export const SLOW_MS = {
  request: 2 * 1000,
  wait: 10 * 60 * 1000,
  step: 5 * 60 * 1000,
  model: 2 * 60 * 1000,
};

export const KINDS = [
  { id: "work", label: "All work" },
  { id: "document", label: "Documents" },
  { id: "question", label: "Questions" },
  { id: "summary", label: "Summaries" },
  { id: "recheck", label: "Re-checks" },
  { id: "request", label: "Other requests" },
];
export const STATUSES = [
  { id: "", label: "Any status" },
  { id: "failed", label: "Failed" },
  { id: "running", label: "Running" },
  { id: "ok", label: "Finished" },
];

const KIND_WORDS = { document: "Document", question: "Question", summary: "Summary", recheck: "Re-check", request: "Request" };
export const kindWord = (kind) => KIND_WORDS[kind] || kind;

const oneOf = (list, id, fallback) => (list.some((x) => x.id === id) ? id : fallback);

// The list's kind and status from the address.
export function filtersOf(search) {
  const q = new URLSearchParams(search);
  return { kind: oneOf(KINDS, q.get("kind"), "work"), status: oneOf(STATUSES, q.get("status"), "") };
}

// What a span is, for its slow threshold: request, wait, step, model, or
// "" for the spans that only hold others.
export function spanType(s) {
  const a = s.attributes || {};
  if (s.kind === "server") return "request";
  if (s.name === "queue wait") return "wait";
  if (a["gen_ai.operation.name"]) return "model";
  if (a["intellidocs.node"]) return "step";
  return "";
}

const ms = (iso) => new Date(iso).getTime();

// How long the span took; a running one, until `now`.
export function durationMs(s, now) {
  return Math.max(0, (s.ended_at ? ms(s.ended_at) : now) - ms(s.started_at));
}

export function isSlow(s, now) {
  const limit = SLOW_MS[spanType(s)];
  return limit !== undefined && durationMs(s, now) >= limit;
}

// The waterfall: a row per span, each under its parent, siblings in the
// order they began. A span whose parent isn't in the trace (dropped, or
// past its retention) stands at the root with `orphan` set. left and width
// are percentages of the trace's whole time; `at` is when it was read, the
// end of what still runs.
export function waterfall(spans, at) {
  const now = ms(at);
  const ids = new Set(spans.map((s) => s.span_id));
  const children = new Map();
  const roots = [];
  const ordered = [...spans].sort((a, b) => ms(a.started_at) - ms(b.started_at) || a.span_id.localeCompare(b.span_id));
  for (const s of ordered) {
    if (!s.parent_span_id || !ids.has(s.parent_span_id)) {
      roots.push(s);
    } else {
      if (!children.has(s.parent_span_id)) children.set(s.parent_span_id, []);
      children.get(s.parent_span_id).push(s);
    }
  }
  const start = Math.min(...spans.map((s) => ms(s.started_at)));
  const total = Math.max(1, ...spans.map((s) => ms(s.started_at) + durationMs(s, now) - start));
  const rows = [];
  const seen = new Set();
  const add = (s, depth) => {
    if (seen.has(s.span_id)) return;
    seen.add(s.span_id);
    const duration = durationMs(s, now);
    const offset = ms(s.started_at) - start;
    rows.push({
      span: s,
      depth,
      orphan: Boolean(s.parent_span_id) && !ids.has(s.parent_span_id),
      duration,
      slow: isSlow(s, now),
      offset,
      left: (100 * offset) / total,
      width: (100 * duration) / total,
    });
    (children.get(s.span_id) || []).forEach((c) => add(c, depth + 1));
  };
  roots.forEach((s) => add(s, 0));
  ordered.forEach((s) => add(s, 0)); // spans that name each other as parent
  return { rows, total, orphans: rows.filter((r) => r.orphan).length };
}

// The axis: its start, middle and end.
export function ticks(total) {
  return [0, total / 2, total].map(formatMs);
}

export function orphanLine(n) {
  if (!n) return "";
  return n === 1
    ? "1 span has no parent in this trace: the span above it was not kept."
    : `${n} spans have no parent in this trace: the spans above them were not kept.`;
}

// The status in words, with what is wrong with it first.
export function spanStatus(row) {
  if (row.span.status === "failed") return { word: "Failed", tone: "danger", icon: "alert" };
  if (row.span.status === "running") return { word: "Running", tone: "info", icon: "clock" };
  if (row.slow) return { word: "Slow", tone: "warning", icon: "clock" };
  return { word: "OK", tone: "success", icon: "check" };
}

// The attributes as rows, named without their namespace.
export function attributeRows(span) {
  return Object.entries(span.attributes || {})
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([key, value]) => ({ key, label: key.replace(/^(intellidocs|gen_ai)\./, "").replace(/[._]/g, " "), value: String(value) }));
}

// How long a listed trace took, or "Running".
export function traceDuration(t) {
  return t.ended_at ? formatMs(ms(t.ended_at) - ms(t.started_at)) : "Running";
}
