// src/pages/MetricsPage.jsx
//
// Admins see how the organisation's processing is going over a window: the
// queue, each step's latency beside its baseline, the model calls, how many
// documents go to review and why, routing, filing and re-checks, with the
// AI service's state now. Counts and timings only, no document or content.
// Each load is audited, so it refreshes on request, not by itself.
// See docs/adr/0006-durable-traceable-runs.md.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { fetchMetrics } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import {
  WINDOWS,
  breakerWord,
  exporterLine,
  filingNote,
  filingRows,
  formatCount,
  formatMs,
  formatShare,
  queueLine,
  recheckReason,
  routingNote,
  routingRows,
  stepRows,
  tiles,
  windowOf,
  workerLine,
} from "../record/metrics.js";
import { formatTime } from "../record/trace.js";
import { Badge, DomainBadge } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, PageHeader, Skeleton } from "../ui/Card.jsx";
import Table from "../ui/Table.jsx";
import Tabs from "../ui/Tabs.jsx";

const NUM = "text-right tabular-nums whitespace-nowrap";
const NONE = "Nothing in this window.";

function Tile({ tile }) {
  return (
    <Card className={tile.warn ? "border-warning-line" : ""}>
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm text-muted">{tile.label}</h2>
        {tile.warn && (
          <Badge tone="warning" icon="alert">
            Check
          </Badge>
        )}
      </div>
      <p className="mt-1 text-2xl font-semibold text-fg">{tile.value}</p>
      <p className="mt-1 break-words text-sm text-muted">{tile.note}</p>
    </Card>
  );
}

function Section({ title, note, children }) {
  return (
    <Card padded={false} className="min-w-0">
      <div className="border-b border-line px-4 py-3">
        <h2 className="font-semibold text-fg">{title}</h2>
        {note && <p className="mt-0.5 text-sm text-muted">{note}</p>}
      </div>
      {children}
    </Card>
  );
}

// A step's p95 as a pale bar with its p50 solid inside it, on the scale of
// the slowest step.
function LatencyBar({ row }) {
  return (
    <div
      className="relative mt-1.5 h-2.5 w-full min-w-24 rounded-r bg-sunken"
      role="img"
      aria-label={`p50 ${formatMs(row.p50_ms)}, p95 ${formatMs(row.p95_ms)}`}
      title={`${row.label}: p50 ${formatMs(row.p50_ms)}, p95 ${formatMs(row.p95_ms)}`}
    >
      <div className="absolute inset-y-0 left-0 rounded-r bg-primary/40" style={{ width: `${row.p95Width}%` }} />
      <div className="absolute inset-y-0 left-0 rounded-r bg-primary" style={{ width: `${row.p50Width}%` }} />
    </div>
  );
}

const beside = (now, baseline) => (
  <>
    {formatMs(now)}
    <span className="block text-xs text-muted">{formatMs(baseline)}</span>
  </>
);

const STEP_COLUMNS = [
  { key: "label", header: "Step" },
  { key: "bar", header: "p50 in p95", className: "w-1/3", render: (r) => <LatencyBar row={r} /> },
  { key: "p50_ms", header: "p50", className: NUM, render: (r) => beside(r.p50_ms, r.baseline_p50_ms) },
  { key: "p95_ms", header: "p95", className: NUM, render: (r) => beside(r.p95_ms, r.baseline_p95_ms) },
  { key: "steps", header: "Steps", className: NUM, render: (r) => formatCount(r.steps) },
  { key: "failed", header: "Failed", className: NUM, render: (r) => formatCount(r.failed) },
];

const MODEL_COLUMNS = [
  { key: "model", header: "Model", className: "whitespace-nowrap" },
  { key: "role", header: "Role", className: "whitespace-nowrap", render: (r) => (r.source === "chat" ? `chat, ${r.role}` : r.role) },
  { key: "calls", header: "Calls", className: NUM, render: (r) => formatCount(r.calls) },
  { key: "failed", header: "Failed", className: NUM, render: (r) => formatCount(r.failed) },
  { key: "capped", header: "Cut short", className: NUM, render: (r) => formatCount(r.capped) },
  { key: "input_tokens", header: "Tokens in", className: NUM, render: (r) => formatCount(r.input_tokens) },
  { key: "output_tokens", header: "Tokens out", className: NUM, render: (r) => formatCount(r.output_tokens) },
  { key: "p95_ms", header: "p95", className: NUM, render: (r) => formatMs(r.p95_ms) },
];

const REVIEW_COLUMNS = [
  { key: "domain", header: "Domain", render: (r) => <DomainBadge domain={r.domain} /> },
  { key: "documents", header: "Documents", className: NUM, render: (r) => formatCount(r.documents) },
  { key: "needs_review", header: "To review", className: NUM, render: (r) => `${formatCount(r.needs_review)} (${formatShare(r.needs_review, r.documents)})` },
  { key: "failed", header: "Failed", className: NUM, render: (r) => formatCount(r.failed) },
  { key: "stopped", header: "Stopped", className: NUM, render: (r) => formatCount(r.stopped) },
];

const QUEUE_COLUMNS = [
  { key: "kind", header: "Jobs", render: (r) => (r.kind === "process" ? "Documents" : "Re-checks") },
  { key: "queued", header: "Waiting", className: NUM, render: (r) => formatCount(r.queued) },
  { key: "running", header: "Running", className: NUM, render: (r) => formatCount(r.running) },
  { key: "line", header: "In this window", render: queueLine },
];

const RECHECK_COLUMNS = [
  { key: "reason", header: "Because", render: (r) => recheckReason(r.reason) },
  { key: "rechecks", header: "Re-checks", className: NUM, render: (r) => formatCount(r.rechecks) },
  { key: "changed_status", header: "Changed a status", className: NUM, render: (r) => formatCount(r.changed_status) },
  { key: "failed", header: "Failed", className: NUM, render: (r) => formatCount(r.failed) },
];

const BREAKER_TONES = { closed: "success", half_open: "info", open: "warning" };
const BREAKER_ICONS = { closed: "check", half_open: "clock", open: "alert" };

function ShareList({ rows }) {
  return (
    <ul className="divide-y divide-line">
      {rows.map((r) => (
        <li key={r.id} className="flex items-center gap-3 px-4 py-2 text-sm" title={`${r.label}: ${formatCount(r.count)} (${r.share})`}>
          <span className="w-44 shrink-0 text-fg">{r.label}</span>
          <span className="h-2.5 min-w-8 flex-1 rounded-r bg-sunken" aria-hidden="true">
            <span className="block h-2.5 rounded-r bg-primary" style={{ width: `${r.width}%` }} />
          </span>
          <span className="w-20 shrink-0 text-right tabular-nums text-fg">
            {formatCount(r.count)} <span className="text-muted">({r.share})</span>
          </span>
        </li>
      ))}
    </ul>
  );
}

function Services({ m }) {
  const lost = exporterLine(m);
  return (
    <Section title="AI service now" note={workerLine(m.live)}>
      <ul className="divide-y divide-line">
        {(m.live?.breakers || []).map((b) => (
          <li key={b.model} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-sm">
            <span className="text-fg">{b.model}</span>
            <span className="flex items-center gap-2 text-muted">
              {b.consecutive_failures > 0 && `${b.consecutive_failures} failed in a row`}
              <Badge tone={BREAKER_TONES[b.state]} icon={BREAKER_ICONS[b.state]}>
                {breakerWord(b.state)}
              </Badge>
            </span>
          </li>
        ))}
        {m.live && m.live.breakers.length === 0 && <li className="px-4 py-3 text-sm text-muted">No model called since it started.</li>}
        {lost && <li className="px-4 py-3 text-sm text-warning">{lost}</li>}
      </ul>
    </Section>
  );
}

function Signals({ signals }) {
  if (!signals.length) return null;
  return (
    <p className="flex flex-wrap items-center gap-2 px-4 py-3 text-sm text-muted">
      Most often sent by
      {signals.map((s) => (
        <Badge key={s.signal} title={`${s.signal}: ${s.documents} documents`}>
          {s.signal} · {s.documents}
        </Badge>
      ))}
    </p>
  );
}

export default function MetricsPage() {
  const [search, setSearch] = useSearchParams();
  const window = windowOf(search.toString());
  const [m, setMetrics] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const latest = useRef(0);

  const load = useCallback(async (w) => {
    const asked = ++latest.current;
    setLoading(true);
    try {
      const found = await fetchMetrics(w);
      if (asked !== latest.current) return;
      setMetrics(found);
      setError(null);
    } catch (err) {
      if (asked === latest.current) setError(err);
    } finally {
      if (asked === latest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    setMetrics(null);
    load(window);
  }, [load, window]);

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Metrics"
        subtitle="How your organisation's processing is going. Counts and timings only: no document or anything read from one."
        actions={
          <Button loading={loading} onClick={() => load(window)}>
            Refresh
          </Button>
        }
      />
      <Tabs label="Window" tabs={WINDOWS} value={window} onChange={(id) => setSearch({ window: id }, { replace: true })} />
      <ApiErrorNotice error={error} />
      {!m && !error && (
        <Card>
          <Skeleton className="h-5 w-1/3" />
          <Skeleton className="mt-3 h-4 w-2/3" />
        </Card>
      )}
      {m && (
        <>
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            {tiles(m).map((t) => (
              <Tile key={t.id} tile={t} />
            ))}
          </div>
          <Section title="Step latency" note="Under each figure, the same one over all your organisation's runs.">
            <Table caption="Step latency" columns={STEP_COLUMNS} rows={stepRows(m.steps)} rowKey={(r) => r.node} empty={NONE} />
          </Section>
          <Section title="Model calls">
            <Table caption="Model calls" columns={MODEL_COLUMNS} rows={m.models} rowKey={(r) => `${r.source}-${r.model}-${r.role}`} empty={NONE} />
          </Section>
          <div className="grid items-start gap-4 lg:grid-cols-2">
            <Section title="Review" note="Each document once, by its last run in the window.">
              <Table caption="Review" columns={REVIEW_COLUMNS} rows={m.review} rowKey={(r) => r.domain} empty={NONE} />
              <Signals signals={m.signals} />
            </Section>
            <Section title="Queue">
              <Table caption="Queue" columns={QUEUE_COLUMNS} rows={m.queue} rowKey={(r) => r.kind} empty={NONE} />
            </Section>
            <Section title="Routing: who chose the domain" note={routingNote(m.routing)}>
              <ShareList rows={routingRows(m.routing)} />
            </Section>
            <Section title="Filing: where documents went" note={filingNote(m.filing)}>
              <ShareList rows={filingRows(m.filing)} />
            </Section>
            <Section title="Re-checks">
              <Table caption="Re-checks" columns={RECHECK_COLUMNS} rows={m.rechecks} rowKey={(r) => r.reason} empty={NONE} />
            </Section>
            <Services m={m} />
          </div>
          <p className="text-sm text-muted">Counted {formatTime(m.at)}.</p>
        </>
      )}
    </div>
  );
}
