// src/record/metrics.js
//
// The metrics page: the windows it offers, how a figure reads, the shares
// it draws, and which tiles warn. The API counts everything; nothing here
// knows a document. See docs/adr/0006-durable-traceable-runs.md.

export const WINDOWS = [
  { id: "hour", label: "Last hour" },
  { id: "day", label: "Last day" },
  { id: "month", label: "Last 30 days" },
];
export const DEFAULT_WINDOW = "day";

export function windowOf(search) {
  const w = new URLSearchParams(search).get("window");
  return WINDOWS.some((x) => x.id === w) ? w : DEFAULT_WINDOW;
}

// A tile warns above these.
export const OLD_QUEUE_S = 10 * 60;
export const HIGH_FALLBACK_RATE = 0.2;
// Below this many calls a rate says little, so it never warns.
export const MIN_CALLS_FOR_RATE = 10;

// "850 ms", "12.3 s", "4 min 10 s", "2 h 5 min"; "–" when unknown.
export function formatMs(ms) {
  if (ms === null || ms === undefined) return "–";
  if (ms < 999.5) return `${Math.round(ms)} ms`;
  if (ms < 59950) return `${(ms / 1000).toFixed(1)} s`;
  const s = Math.round(ms / 1000);
  if (s < 3600) return s % 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s / 60} min`;
  const min = Math.round(s / 60);
  return min % 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${min / 60} h`;
}

// part of whole as "25%", "<1%" for a share that would round to nothing;
// "–" of nothing.
export function formatShare(part, whole) {
  if (!whole) return "–";
  const pct = (100 * part) / whole;
  if (part > 0 && pct < 1) return "<1%";
  if (part < whole && pct > 99) return ">99%";
  return `${Math.round(pct)}%`;
}

export function formatCount(n) {
  return Number(n || 0).toLocaleString("en");
}

const sum = (rows, key) => (rows || []).reduce((n, r) => n + (r[key] || 0), 0);

// The fallback model's share of the reading and parsing calls: the runs'
// own, without the router's embeddings and the chats'.
export function fallbackRate(models) {
  const calls = (models || []).filter((m) => m.source === "run" && (m.role === "primary" || m.role === "fallback"));
  const total = sum(calls, "calls");
  const fallback = sum(
    calls.filter((m) => m.role === "fallback"),
    "calls"
  );
  return { fallback, total, rate: total ? fallback / total : null };
}

const plural = (n, one, many = `${one}s`) => `${formatCount(n)} ${n === 1 ? one : many}`;

const BREAKER_WORDS = { closed: "In use", half_open: "Being tried again", open: "Skipped after failures" };
export const breakerWord = (state) => BREAKER_WORDS[state] || state;

const JOB_WORDS = {
  process: "reading a document",
  recheck: "re-checking documents",
  replay: "replaying a step",
  idle_work: "background upkeep",
};

// What the job worker is doing.
export function workerLine(live) {
  if (!live) return "The AI service did not answer";
  if (live.worker.state === "off") return "No worker in the AI service";
  if (live.worker.state === "idle") return "Worker idle";
  return `Worker ${JOB_WORDS[live.worker.job] || "running"}`;
}

function queueTile(m) {
  const queued = sum(m.queue, "queued");
  const running = sum(m.queue, "running");
  const oldest = Math.max(0, ...(m.queue || []).map((q) => q.oldest_queued_s || 0));
  return {
    id: "queue",
    label: "Jobs waiting",
    value: formatCount(queued),
    note: queued ? `Oldest has waited ${formatMs(oldest * 1000)}` : running ? `${running} running` : "Nothing waits",
    warn: oldest > OLD_QUEUE_S,
  };
}

function breakerTile(m) {
  const tile = { id: "breakers", label: "Models" };
  if (!m.live) return { ...tile, value: "Unknown", note: "The AI service did not answer", warn: true };
  const all = m.live.breakers || [];
  const open = all.filter((b) => b.state === "open");
  if (open.length) {
    const b = open[0];
    const retry = b.retry_in_s === null || b.retry_in_s === undefined ? "" : `, retried in ${formatMs(b.retry_in_s * 1000)}`;
    return { ...tile, value: `${open.length} skipped`, note: `${b.model}${retry}`, warn: true };
  }
  if (!all.length) return { ...tile, value: "Not used yet", note: "No model called since the AI service started", warn: false };
  const trying = all.filter((b) => b.state === "half_open").length;
  return { ...tile, value: trying ? `${trying} being tried` : "Working", note: plural(all.length, "model") + " called", warn: false };
}

function reviewTile(m) {
  const documents = sum(m.review, "documents");
  const review = sum(m.review, "needs_review");
  return {
    id: "review",
    label: "Sent to review",
    value: formatShare(review, documents),
    note: documents ? `${formatCount(review)} of ${plural(documents, "document")}` : "No document finished",
    warn: false,
  };
}

function fallbackTile(m) {
  const { fallback, total, rate } = fallbackRate(m.models);
  return {
    id: "fallback",
    label: "Fallback model",
    value: formatShare(fallback, total),
    note: total ? `${formatCount(fallback)} of ${plural(total, "reading call")}` : "No model call",
    warn: total >= MIN_CALLS_FOR_RATE && rate > HIGH_FALLBACK_RATE,
  };
}

// The stat tiles: { id, label, value, note, warn }.
export function tiles(m) {
  return [queueTile(m), breakerTile(m), reviewTile(m), fallbackTile(m)];
}

// The nodes in the order a run takes them; any other after them.
const NODE_ORDER = ["open", "transcribe", "route", "classify", "parse", "validate", "repair", "fallback", "render", "finish"];

// Each node's latency, in the pipeline's order, with its bar: the widths
// of p50 and p95 against the slowest p95.
export function stepRows(steps) {
  const at = (n) => (NODE_ORDER.includes(n) ? NODE_ORDER.indexOf(n) : NODE_ORDER.length);
  const rows = [...(steps || [])].sort((a, b) => at(a.node) - at(b.node) || a.node.localeCompare(b.node));
  const max = Math.max(1, ...rows.map((r) => r.p95_ms || 0));
  return rows.map((r) => ({
    ...r,
    label: r.node === "transcribe" ? "transcribe (per page)" : r.node.replaceAll("_", " "),
    p50Width: (100 * (r.p50_ms || 0)) / max,
    p95Width: (100 * (r.p95_ms || 0)) / max,
  }));
}

const share = (rows) => {
  const total = rows.reduce((n, r) => n + r.count, 0);
  return rows.map((r) => ({ ...r, share: formatShare(r.count, total), width: total ? (100 * r.count) / total : 0 }));
};

// Who chose each document's domain.
export function routingRows(r) {
  if (!r) return [];
  return share([
    { id: "rule", label: "By rule", count: r.rule },
    { id: "model", label: "By the embedding model", count: r.model },
    { id: "user", label: "By a person", count: r.user },
    { id: "waiting", label: "Waiting for a person", count: r.waiting },
  ]);
}

// How the embedding model's choices fared with the people who saw them.
export function routingNote(r) {
  if (!r || !r.model_routes) return "The embedding model chose no domain in this window.";
  return `Of ${plural(r.model_routes, "choice")} by the embedding model, ${r.model_confirmed} confirmed and ${r.model_changed} changed by a person.`;
}

// Where automatic filing put documents.
export function filingRows(f) {
  if (!f) return [];
  return share([
    { id: "folder", label: "An existing folder", count: f.folder },
    { id: "new_folder", label: "A new folder", count: f.new_folder },
    { id: "unassigned", label: "Unassigned", count: f.unassigned },
    { id: "other", label: "Other documents", count: f.other },
  ]);
}

export function filingNote(f) {
  return f?.moved ? `${plural(f.moved, "document")} moved by a person after filing.` : "None moved by a person after filing.";
}

const REASONS = {
  corrected: "A value was corrected",
  filed: "A document was filed or moved",
  deleted: "A document was deleted",
  details: "A folder's details changed",
};
export const recheckReason = (reason) => REASONS[reason] || reason;

// The queue's window counts as a sentence: "12 done, 1 failed, 1 parked,
// 2 picked up again".
export function queueLine(q) {
  const parts = [`${formatCount(q.done)} done`];
  if (q.failed) parts.push(`${formatCount(q.failed)} failed`);
  if (q.parked) parts.push(`${formatCount(q.parked)} parked`);
  if (q.stopped) parts.push(`${formatCount(q.stopped)} stopped by a person`);
  if (q.takeovers) parts.push(`${formatCount(q.takeovers)} picked up again`);
  return parts.join(", ");
}

// Spans lost by either exporter, or "" when none were.
export function exporterLine(m) {
  const all = [m.api_exporter, m.live?.exporter].filter(Boolean);
  const dropped = sum(all, "dropped");
  const failed = sum(all, "failed");
  if (!dropped && !failed) return "";
  return `Since the services started, ${plural(dropped, "span")} dropped and ${plural(failed, "export")} failed.`;
}
