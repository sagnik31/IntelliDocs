// src/pages/TracePage.jsx
//
// One trace as a waterfall: a row per span under the one that started it,
// its bar on a time axis they share, and the chosen span's details, with
// links to its run and, for someone who may read it, its document.
// See docs/adr/0006-durable-traceable-runs.md.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { fetchTraceSpans } from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { formatMs } from "../record/metrics.js";
import { formatTime } from "../record/trace.js";
import { attributeRows, orphanLine, spanStatus, ticks, waterfall } from "../record/traces.js";
import { Badge } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, Notice, PageHeader, Skeleton } from "../ui/Card.jsx";
import Icon from "../ui/Icon.jsx";

const SERVICE = { api: "API", ai: "AI service" };
const BAR = { danger: "bg-danger", warning: "bg-warning", info: "bg-info", success: "bg-primary" };
const INK = { danger: "text-danger", warning: "text-warning", info: "text-info" };
const GRID = "grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_5rem] items-center gap-3 px-4";
const MAX_INDENT = 6;

function SpanRow({ row, chosen, onChoose }) {
  const look = spanStatus(row);
  const { span } = row;
  return (
    <li>
      <button
        type="button"
        aria-pressed={chosen}
        onClick={onChoose}
        title={`${span.name}: ${formatMs(row.duration)}, ${look.word}`}
        className={`${GRID} w-full py-1.5 text-left text-sm ${chosen ? "bg-info-soft" : "hover:bg-subtle"}`}
      >
        <span className="flex min-w-0 items-center gap-1.5" style={{ paddingLeft: `${Math.min(row.depth, MAX_INDENT) * 0.75}rem` }}>
          <span className="truncate text-fg">{span.name}</span>
          {look.tone !== "success" && (
            <span className={`inline-flex shrink-0 items-center gap-1 text-xs ${INK[look.tone]}`}>
              <Icon name={look.icon} className="h-3.5 w-3.5" />
              {look.word}
            </span>
          )}
        </span>
        <span className="relative block h-2.5 rounded bg-sunken" aria-hidden="true">
          <span
            className={`absolute inset-y-0 rounded ${BAR[look.tone]}`}
            style={{ left: `min(${row.left}%, calc(100% - 3px))`, width: `max(3px, ${row.width}%)` }}
          />
        </span>
        <span className="text-right tabular-nums text-muted">{formatMs(row.duration)}</span>
      </button>
    </li>
  );
}

function Details({ row }) {
  const { user } = useAuth();
  const { span } = row;
  const look = spanStatus(row);
  const run = span.attributes?.["intellidocs.run_id"];
  const doc = span.attributes?.["intellidocs.document_id"];
  return (
    <Card aria-label="The chosen span">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="min-w-0 break-words font-semibold text-fg">{span.name}</h2>
        <Badge tone={look.tone} icon={look.icon}>
          {look.word}
        </Badge>
      </div>
      <p className="mt-1 text-sm text-muted">
        {SERVICE[span.service]} · {span.kind} · began {formatMs(row.offset)} in · took {formatMs(row.duration)}
      </p>
      <dl className="mt-3 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
        {attributeRows(span).map((a) => (
          <React.Fragment key={a.key}>
            <dt className="text-muted" title={a.key}>
              {a.label}
            </dt>
            <dd className="break-all text-fg">{a.value}</dd>
          </React.Fragment>
        ))}
        <dt className="text-muted">span id</dt>
        <dd className="break-all text-fg">{span.span_id}</dd>
      </dl>
      <div className="mt-3 flex flex-wrap gap-4 text-sm">
        {run && (
          <Link to={`/admin/runs/${run}`} className="text-link hover:underline">
            The run and its steps
          </Link>
        )}
        {doc && can(user, PERM.documentRead) && (
          <Link to={`/documents/${doc}`} className="text-link hover:underline">
            The document
          </Link>
        )}
      </div>
    </Card>
  );
}

export default function TracePage() {
  const { id } = useParams();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [chosen, setChosen] = useState(null);
  const latest = useRef(0);

  const load = useCallback(async () => {
    const asked = ++latest.current;
    setLoading(true);
    try {
      const found = await fetchTraceSpans(id);
      if (asked !== latest.current) return;
      setData(found);
      setError(null);
    } catch (err) {
      if (asked === latest.current) setError(err);
    } finally {
      if (asked === latest.current) setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    setData(null);
    setChosen(null);
    load();
  }, [load]);

  const view = useMemo(() => data && waterfall(data.spans, data.at), [data]);
  const row = view && (view.rows.find((r) => r.span.span_id === chosen) || view.rows[0]);
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Trace"
        subtitle={view ? `${formatTime(view.rows[0].span.started_at)} · ${view.rows.length} spans over ${formatMs(view.total)}` : "One request and everything it set off."}
        actions={
          <Button loading={loading} onClick={load}>
            Refresh
          </Button>
        }
      >
        <p className="mt-1 break-all text-xs text-faint">{id}</p>
      </PageHeader>
      <ApiErrorNotice error={error} backTo="/admin/traces" backLabel="Back to traces" />
      {!data && !error && (
        <Card>
          <Skeleton className="h-5 w-1/3" />
          <Skeleton className="mt-3 h-4 w-2/3" />
        </Card>
      )}
      {view && (
        <>
          {view.orphans > 0 && <Notice tone="warning">{orphanLine(view.orphans)}</Notice>}
          {data.more && <Notice tone="warning">This trace has more spans than are shown: these are the first {data.spans.length}.</Notice>}
          <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            <Card padded={false} className="min-w-0">
              <div className={`${GRID} border-b border-line py-2 text-xs text-faint`}>
                <span>Span</span>
                <span className="flex justify-between gap-1 tabular-nums">
                  {ticks(view.total).map((t, i) => (
                    <span key={i} className={i === 1 ? "hidden sm:inline" : ""}>
                      {t}
                    </span>
                  ))}
                </span>
                <span className="text-right">Took</span>
              </div>
              <ul className="py-1">
                {view.rows.map((r) => (
                  <SpanRow key={r.span.span_id} row={r} chosen={r === row} onChoose={() => setChosen(r.span.span_id)} />
                ))}
              </ul>
            </Card>
            <Details row={row} />
          </div>
        </>
      )}
      <Link to="/admin/traces" className="text-sm font-medium text-link hover:underline">
        All traces
      </Link>
    </div>
  );
}
