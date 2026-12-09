// src/pages/DocumentsPage.jsx
//
// Every document the person may see, newest first: patients', cases' and
// those uploaded to the organisation, which the app routes and files
// itself. Each row shows the document's type and domain, where it is
// filed, its status and its upload day. Tabs: all of them, "Needs you"
// (a domain to confirm or choose, values to review; with counts), what
// needs attention (to review or try again) and the optional audit
// samples. Filters: kind, patient or case, status, and part of the file
// name. A row whose domain waits for a person offers Confirm or Choose
// there. The filter lives in the address; the list polls while a document
// is read and refreshes when an upload finishes. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md,
// docs/adr/0015-patient-records-on-the-desktop.md and
// docs/adr/0011-clinician-review.md.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { chooseDomain, confirmDomain, fetchCases, fetchDocuments, fetchPatients } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import { FINANCE, MEDICAL } from "../record/cases.js";
import {
  DOCUMENT_STATUSES,
  DOMAIN_LABELS,
  PATIENT_LIST_LIMIT,
  anyProcessing,
  entryLabel,
  entryLink,
  entryOwner,
  entryType,
  filterSearch,
  folderOptions,
  listCapped,
  needsTabs,
  nextPageSearch,
  patientOptions,
  readFilter,
  tabChange,
  tabOf,
  uploadDay,
} from "../record/documents.js";
import { statusLabel } from "../record/review.js";
import { CHOOSABLE_DOMAINS, domainWord, needOf } from "../record/routing.js";
import { UPLOADED_EVENT } from "../shell/UploadDialog.jsx";
import { DomainBadge, StatusPill } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, PageHeader } from "../ui/Card.jsx";
import { Input, Select } from "../ui/Field.jsx";
import Menu from "../ui/Menu.jsx";
import Table from "../ui/Table.jsx";
import Tabs from "../ui/Tabs.jsx";

const POLL_MS = 4000;

const EXPLAIN = {
  all: "Every document, newest first. A document that passed every check has not been read by a person.",
  needs: "Documents waiting for a person: a domain the embedding model chose, to confirm; one nobody could decide, to choose; values to review.",
  attention:
    "Documents with values the checks could not confirm, to review and sign off, and runs that failed, to try again. A document that passed every check needs no sign-off and is not listed here.",
  audit:
    "Documents that passed every check, drawn at random for a person to read in full. Checking them is optional; it measures how often a wrong value passes the checks.",
};

const EMPTY = {
  all: "No documents match. Upload some with the Upload button.",
  needs: "Nothing waits for you here.",
  attention: "Nothing needs attention.",
  audit: "No audit sample is open.",
};

function RowActions({ entry, canDecide, onDone, onError }) {
  const need = canDecide ? needOf(entry) : null;
  const [busy, setBusy] = useState(false);
  async function run(call) {
    setBusy(true);
    onError(null);
    try {
      await call();
      onDone();
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }
  const choices = CHOOSABLE_DOMAINS.filter((d) => need === "choose" || d !== entry.route_outcome).map((d) => ({
    label: domainWord(d),
    onSelect: () => run(() => chooseDomain(entry.document_id, d)),
  }));
  return (
    <div className="flex items-center justify-end gap-1.5 whitespace-nowrap">
      {need === "confirm" && (
        <Button size="sm" variant="primary" icon="check" loading={busy} onClick={() => run(() => confirmDomain(entry.document_id))}>
          Confirm {domainWord(entry.route_outcome)}
        </Button>
      )}
      {need && <Menu label={need === "choose" ? "Choose domain" : "Change"} items={choices} size="sm" variant={need === "choose" ? "primary" : "secondary"} />}
      <Link to={entryLink(entry)} className="rounded-md px-2 py-1 text-sm text-link hover:bg-subtle">
        Open
      </Link>
    </div>
  );
}

function DocumentsPage() {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const filter = readFilter(params);
  const search = filterSearch(filter);
  const tab = tabOf(filter);
  const [entries, setEntries] = useState(null);
  const [needs, setNeeds] = useState(null);
  const [next, setNext] = useState(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [patients, setPatients] = useState([]);
  const [folders, setFolders] = useState([]);
  const [error, setError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [query, setQuery] = useState(filter.q);
  const shown = useRef(search);
  shown.current = search;

  // The first page for the filter now shown; `background` for a poll,
  // which keeps the older pages already loaded only when nothing moved.
  const load = useCallback(
    async (background = false) => {
      const forSearch = search;
      try {
        const data = await fetchDocuments(search, { background });
        if (shown.current !== forSearch) return;
        setEntries(data.documents);
        setNeeds(data.needs || null);
        setNext(nextPageSearch(search, data));
        if (!background) setError(null);
      } catch (err) {
        if (!background && shown.current === forSearch) setError(err);
      }
    },
    [search]
  );

  useEffect(() => {
    setEntries(null);
    setNext(null);
    setError(null);
    load();
  }, [load]);

  useEffect(() => {
    if (!anyProcessing(entries)) return undefined;
    const t = setTimeout(() => load(true), POLL_MS);
    return () => clearTimeout(t);
  }, [entries, load]);

  useEffect(() => {
    const again = () => load(true);
    window.addEventListener(UPLOADED_EVENT, again);
    return () => window.removeEventListener(UPLOADED_EVENT, again);
  }, [load]);

  useEffect(() => {
    let cancelled = false;
    fetchPatients()
      .then((data) => !cancelled && setPatients(Array.isArray(data) ? data : []))
      .catch(() => {});
    fetchCases(FINANCE)
      .then((data) => !cancelled && setFolders(Array.isArray(data) ? data : []))
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  async function loadOlder() {
    const forSearch = search;
    setLoadingMore(true);
    setError(null);
    try {
      const data = await fetchDocuments(next);
      if (shown.current !== forSearch) return;
      setEntries((prev) => [...(prev || []), ...data.documents]);
      setNext(nextPageSearch(search, data));
    } catch (err) {
      setError(err);
    } finally {
      setLoadingMore(false);
    }
  }

  function update(change) {
    setParams(new URLSearchParams(filterSearch({ ...filter, ...change })), { replace: true });
  }

  const counts = needsTabs(needs);
  const canDecide = can(user, PERM.reviewWrite);
  const tabs = [
    { id: "all", label: "All" },
    { id: "needs", label: "Needs you", count: needs ? counts.total : undefined },
    { id: "attention", label: "Needs attention" },
    { id: "audit", label: "Audit samples" },
  ];

  const columns = [
    {
      key: "name",
      header: "Document",
      render: (e) => (
        <div className="min-w-0">
          <Link to={entryLink(e)} className="font-medium text-link hover:underline">
            {e.original_name}
          </Link>
          <div className="text-xs text-faint">
            {entryType(e)}
            {e.document_date ? ` · ${e.document_date}` : ""}
          </div>
        </div>
      ),
    },
    { key: "domain", header: "Domain", render: (e) => <DomainBadge domain={e.domain || e.route_outcome} /> },
    {
      key: "owner",
      header: "Filed in",
      render: (e) => {
        const owner = entryOwner(e);
        return (
          <div>
            {owner.to ? (
              <Link to={owner.to} className="text-link hover:underline">
                {owner.name}
              </Link>
            ) : (
              <span className={e.folder_id ? "" : "text-muted"}>{owner.name}</span>
            )}
            {owner.detail && <div className={`text-xs text-faint${e.case_id ? "" : " font-mono"}`}>{owner.detail}</div>}
          </div>
        );
      },
    },
    {
      key: "status",
      header: "Status",
      render: (e) => (
        <div>
          <StatusPill status={e.status} className="whitespace-nowrap" />
          {e.status !== "processing" && e.status !== "not_started" && <div className="mt-0.5 text-xs text-muted">{entryLabel(e)}</div>}
        </div>
      ),
    },
    { key: "uploaded", header: "Uploaded", className: "hidden whitespace-nowrap sm:table-cell", render: (e) => uploadDay(e.uploaded_at) },
    {
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      className: "text-right",
      render: (e) => <RowActions entry={e} canDecide={canDecide} onDone={() => load(true)} onError={setActionError} />,
    },
  ];

  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Documents" subtitle="Everything uploaded, wherever it was filed." />
      <Card padded={false}>
        <div className="px-4 pt-2">
          <Tabs label="Documents" tabs={tabs} value={tab} onChange={(t) => update(tabChange(t, needs))} />
        </div>
        {tab === "needs" && (
          <div className="flex flex-wrap gap-2 px-4 pt-3 text-sm" role="group" aria-label="What a person must do">
            {counts.parts.map((p) => (
              <button
                key={p.id}
                type="button"
                aria-pressed={filter.needs === p.id}
                onClick={() => update({ needs: p.id })}
                className={`rounded-full border px-3 py-1 ${filter.needs === p.id ? "border-primary bg-info-soft text-fg" : "border-line-strong text-muted hover:text-fg"}`}
              >
                {p.label} <span className="ml-1 text-xs">{p.count}</span>
              </button>
            ))}
          </div>
        )}
        <form
          className="flex flex-wrap items-center gap-2 px-4 py-3"
          onSubmit={(e) => {
            e.preventDefault();
            update({ q: query.trim() });
          }}
        >
          <Input type="search" placeholder="Search file names" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search file names" className="w-56" />
          <Select value={filter.domain} onChange={(e) => update({ domain: e.target.value, patient: "", folder: "" })} aria-label="Kind" className="w-auto">
            <option value="">Every kind</option>
            {Object.entries(DOMAIN_LABELS).map(([d, label]) => (
              <option key={d} value={d}>
                {label}
              </option>
            ))}
          </Select>
          {filter.domain !== FINANCE && filter.domain !== "other" && patients.length > 0 && (
            <Select value={filter.patient} onChange={(e) => update({ patient: e.target.value, folder: "" })} aria-label="Patient" className="w-auto">
              <option value="">Every patient</option>
              {patientOptions(patients, filter.patient, entries).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </Select>
          )}
          {filter.domain !== MEDICAL && filter.domain !== "other" && (folders.length > 0 || filter.folder) && (
            <Select value={filter.folder} onChange={(e) => update({ folder: e.target.value, patient: "" })} aria-label="Folder" className="w-auto">
              <option value="">Every invoice folder</option>
              {folderOptions(folders, filter.folder, entries).map((f) => (
                <option key={f.id} value={f.id}>
                  {f.label}
                </option>
              ))}
            </Select>
          )}
          <Select value={filter.status} onChange={(e) => update({ status: e.target.value })} aria-label="Status" className="w-auto">
            <option value="">Any status</option>
            {DOCUMENT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {statusLabel(s)}
              </option>
            ))}
          </Select>
          {listCapped(patients, PATIENT_LIST_LIMIT) && <span className="text-xs text-faint">First {PATIENT_LIST_LIMIT} patients only</span>}
        </form>
        <p className="px-4 pb-3 text-sm text-muted">{EXPLAIN[tab]}</p>
        <div className="flex flex-col gap-2 px-4">
          <ApiErrorNotice error={error} />
          <ApiErrorNotice error={actionError} />
        </div>
        <Table
          caption="Documents"
          columns={columns}
          rows={entries || []}
          rowKey={(e) => e.document_id}
          loading={!entries && !error}
          empty={filter.q ? `No file names contain "${filter.q}".` : EMPTY[tab]}
        />
        {entries && next && (
          <div className="px-4 py-3">
            <Button size="sm" onClick={loadOlder} loading={loadingMore}>
              Older documents
            </Button>
          </div>
        )}
      </Card>
    </div>
  );
}

export default DocumentsPage;
