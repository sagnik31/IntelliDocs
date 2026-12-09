// src/pages/SpendPage.jsx
//
// The organisation's spend: every finance document totalled by month,
// vendor or tax head, between two invoice dates. The finance pack builds
// the figures by code; each row lists the documents it adds, each with a
// link to its cited total. A currency is never added to another, a
// document still in review is counted and marked, and the later of a
// flagged duplicate pair is left out and listed. See docs/finance.md#spend.
import React, { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { fetchSpend } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { SPEND_GROUPS, amountLink, countsSentence, currencyTables, formatAmount, leftOutNotes, spendParams } from "../record/spend.js";
import { Badge } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, EmptyState, PageHeader, Skeleton } from "../ui/Card.jsx";
import { Field, Input } from "../ui/Field.jsx";
import Tabs from "../ui/Tabs.jsx";

const NOT_FILED = "Not filed";

function DocumentLines({ row }) {
  return (
    <ul className="mt-2 flex flex-col gap-1 border-l border-line pl-3">
      {row.documents.map((d) => (
        <li key={d.document_id} className="flex flex-wrap items-center gap-2 text-sm">
          <Link to={`/documents/${encodeURIComponent(d.document_id)}`} className="min-w-0 truncate text-link hover:underline">
            {d.name}
          </Link>
          {d.needs_review && (
            <Badge tone="warning" icon="flag" title="Counted, but a person has not finished its review">
              In review
            </Badge>
          )}
          <Link
            to={amountLink(d)}
            className="ml-auto font-mono tabular-nums text-muted hover:text-fg hover:underline"
            title={d.page ? `Page ${d.page}, line ${d.first_line}${d.last_line !== d.first_line ? `–${d.last_line}` : ""}` : "No cited total"}
          >
            {formatAmount(d.amount, row.currency)}
          </Link>
        </li>
      ))}
    </ul>
  );
}

function SpendRow({ row }) {
  const [open, setOpen] = useState(false);
  const label = row.label || NOT_FILED;
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
          className="w-64 max-w-full shrink-0 truncate text-left font-medium text-fg hover:underline"
          title={`${label}: show the documents it adds`}
        >
          {label}
        </button>
        <div className="h-2.5 min-w-24 flex-1 rounded-full bg-sunken" aria-hidden="true">
          <div className="h-2.5 rounded-full bg-primary" style={{ width: `${row.width}%` }} />
        </div>
        <span className="w-36 text-right font-mono tabular-nums text-fg">{formatAmount(row.sum, row.currency)}</span>
        <span className="text-sm text-muted sm:w-28 sm:text-right">
          {row.count} {row.count === 1 ? "invoice" : "invoices"}
          {row.needs_review > 0 && <span className="block text-xs text-warning">{row.needs_review} in review</span>}
        </span>
      </div>
      {open && <DocumentLines row={row} />}
    </li>
  );
}

function CurrencyTable({ table, group }) {
  return (
    <Card padded={false}>
      <div className="flex items-baseline justify-between border-b border-line px-4 py-3">
        <h2 className="font-semibold text-fg">
          {SPEND_GROUPS.find((g) => g.id === group)?.label} <span className="ml-1 text-sm font-normal text-muted">{table.currency}</span>
        </h2>
        <span className="text-sm text-muted">
          {group === "tax" ? "Total tax" : "Total"} <span className="ml-1 font-mono font-semibold tabular-nums text-fg">{formatAmount(table.total, table.currency)}</span>
        </span>
      </div>
      <ul className="divide-y divide-line">
        {table.rows.map((r) => (
          <SpendRow key={`${r.key}-${r.currency}`} row={r} />
        ))}
      </ul>
    </Card>
  );
}

export default function SpendPage() {
  const [search, setSearch] = useSearchParams();
  const { group, from, to } = spendParams(search.toString());
  const [view, setView] = useState(null);
  const [error, setError] = useState(null);
  const [range, setRange] = useState({ from, to });

  useEffect(() => {
    let cancelled = false;
    setView(null);
    fetchSpend({ group, from, to })
      .then((v) => {
        if (cancelled) return;
        setView(v);
        setError(null);
      })
      .catch((err) => !cancelled && setError(err));
    return () => {
      cancelled = true;
    };
  }, [group, from, to]);

  function go(next) {
    const p = { group, from, to, ...next };
    const q = { group: p.group };
    if (p.from) q.from = p.from;
    if (p.to) q.to = p.to;
    setSearch(q, { replace: true });
  }

  const tables = currencyTables(view);
  const notes = leftOutNotes(view);
  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Spend"
        subtitle="Every invoice of the organisation, totalled by code from the values read off each page. Open a row to see the invoices it adds."
      />
      <Tabs label="Group the spend" tabs={SPEND_GROUPS} value={group} onChange={(id) => go({ group: id })} />
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          go(range);
        }}
      >
        <Field label="Invoice date from">
          <Input type="date" value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} />
        </Field>
        <Field label="to">
          <Input type="date" value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} />
        </Field>
        <Button type="submit">Show</Button>
        {(from || to) && (
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              setRange({ from: "", to: "" });
              go({ from: "", to: "" });
            }}
          >
            All dates
          </Button>
        )}
      </form>
      <ApiErrorNotice error={error} />
      {!view && !error && (
        <Card>
          <Skeleton className="h-5 w-1/3" />
          <Skeleton className="mt-3 h-4 w-2/3" />
        </Card>
      )}
      {view && tables.length === 0 && (
        <Card>
          <EmptyState icon="receipt" title={from || to ? "No invoice is dated in this range." : "No invoices counted yet"}>
            Invoices are counted once they are read; failed ones and documents that are not invoices never are.
          </EmptyState>
        </Card>
      )}
      {tables.map((t) => (
        <CurrencyTable key={t.currency} table={t} group={group} />
      ))}
      {view && <p className="text-sm text-muted">{countsSentence(view, group)}</p>}
      {notes.length > 0 && (
        <Card>
          <h2 className="text-sm font-semibold text-fg">Left out of the totals</h2>
          <ul className="mt-2 flex flex-col gap-1 text-sm">
            {notes.map((n) => (
              <li key={n.document_id}>
                <Link to={`/documents/${encodeURIComponent(n.document_id)}`} className="text-link hover:underline">
                  {n.name}
                </Link>{" "}
                <span className="text-muted">{n.text}</span>
                {n.duplicate_of && (
                  <>
                    {" "}
                    (
                    <Link to={`/documents/${encodeURIComponent(n.duplicate_of)}`} className="text-link hover:underline">
                      the one counted
                    </Link>
                    )
                  </>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
