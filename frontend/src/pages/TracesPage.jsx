// src/pages/TracesPage.jsx
//
// Admins find a slow or failed trace: the organisation's traces over a
// window, newest first, by the work they did and how it went. No document
// or content. Each load is audited, so it refreshes on request.
// See docs/adr/0006-durable-traceable-runs.md.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { fetchTraces } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { WINDOWS, formatCount, windowOf } from "../record/metrics.js";
import { formatTime } from "../record/trace.js";
import { KINDS, STATUSES, filtersOf, kindWord, traceDuration } from "../record/traces.js";
import { Badge } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, PageHeader } from "../ui/Card.jsx";
import Table from "../ui/Table.jsx";
import Tabs from "../ui/Tabs.jsx";

const NUM = "text-right tabular-nums whitespace-nowrap";
const LOOK = {
  ok: { tone: "success", icon: "check", word: "Finished" },
  failed: { tone: "danger", icon: "alert", word: "Failed" },
  running: { tone: "info", icon: "clock", word: "Running" },
};

const COLUMNS = [
  {
    key: "started_at",
    header: "Started",
    sortable: true,
    className: "whitespace-nowrap",
    render: (t) => (
      <Link to={`/admin/traces/${t.trace_id}`} className="text-link hover:underline">
        {formatTime(t.started_at)}
      </Link>
    ),
  },
  { key: "kind", header: "Work", render: (t) => kindWord(t.kind) },
  { key: "root", header: "Began with" },
  {
    key: "status",
    header: "Status",
    render: (t) => (
      <Badge tone={LOOK[t.status].tone} icon={LOOK[t.status].icon}>
        {LOOK[t.status].word}
      </Badge>
    ),
  },
  {
    key: "duration",
    header: "Took",
    sortable: true,
    sortValue: (t) => (t.ended_at ? new Date(t.ended_at) - new Date(t.started_at) : Infinity),
    className: NUM,
    render: traceDuration,
  },
  {
    key: "spans",
    header: "Spans",
    className: NUM,
    render: (t) => (t.failed_spans ? `${formatCount(t.spans)} (${formatCount(t.failed_spans)} failed)` : formatCount(t.spans)),
  },
];

function Choice({ label, options, value, onChange }) {
  return (
    <label className="flex items-center gap-2 text-sm text-muted">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)} className="rounded-md border border-line-strong bg-surface px-2 py-1 text-fg">
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

export default function TracesPage() {
  const [search, setSearch] = useSearchParams();
  const window = windowOf(search.toString());
  const { kind, status } = filtersOf(search.toString());
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const latest = useRef(0);

  const load = useCallback(async () => {
    const asked = ++latest.current;
    setLoading(true);
    try {
      const found = await fetchTraces({ window, kind, status });
      if (asked !== latest.current) return;
      setData(found);
      setError(null);
    } catch (err) {
      if (asked === latest.current) setError(err);
    } finally {
      if (asked === latest.current) setLoading(false);
    }
  }, [window, kind, status]);

  useEffect(() => {
    setData(null);
    load();
  }, [load]);

  const choose = (change) => setSearch({ window, kind, status, ...change }, { replace: true });
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Traces"
        subtitle="What each request set off, from the API to the model calls. Names and timings only: nothing read from a document."
        actions={
          <Button loading={loading} onClick={load}>
            Refresh
          </Button>
        }
      />
      <Tabs label="Window" tabs={WINDOWS} value={window} onChange={(id) => choose({ window: id })} />
      <div className="flex flex-wrap gap-4">
        <Choice label="Work" options={KINDS} value={kind} onChange={(id) => choose({ kind: id })} />
        <Choice label="Status" options={STATUSES} value={status} onChange={(id) => choose({ status: id })} />
      </div>
      <ApiErrorNotice error={error} />
      {!error && (
        <Card padded={false}>
          <Table caption="Traces" columns={COLUMNS} rows={data?.traces} rowKey={(t) => t.trace_id} loading={!data} empty="No trace like this in this window." />
        </Card>
      )}
      {data?.more && <p className="text-sm text-muted">Only the newest {data.traces.length} are shown. Choose a shorter window or a filter to see others.</p>}
    </div>
  );
}
