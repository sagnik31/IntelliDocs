// src/pages/DocumentsPage.jsx
//
// Every document the person may see, newest first: patients', cases' and
// those uploaded to the organisation, which the app routes and files
// itself. Each row shows the document's type and domain, where it is
// filed, its status and its upload day. Tabs: all of them, "Needs you"
// (a domain to confirm or choose, values to review; with counts), what
// needs attention (to review or try again) and the optional audit
// samples. Filters: kind, the folder it is in, status, and part of the file
// name. A row whose domain waits for a person offers Confirm or Choose
// there; rows can be picked, or all the rows shown with Select all, to ask
// about together ("Ask about 3 documents"), export, delete or stop
// processing. The filter
// lives in the address; the list polls while a document
// is read and refreshes when an upload finishes. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md,
// docs/adr/0015-patient-records-on-the-desktop.md and
// docs/adr/0011-clinician-review.md.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { deleteDocuments, fetchDocuments, fetchFolders, stopDocuments } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import ChatPanel from "../components/ChatPanel.jsx";
import DocumentsTable from "../components/DocumentsTable.jsx";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import { MAX_SELECTION, askAboutLabel, togglePick } from "../record/chat.js";
import {
  DOCUMENT_STATUSES,
  DOMAIN_LABELS,
  anyProcessing,
  filterSearch,
  needsTabs,
  nextPageSearch,
  readFilter,
  tabChange,
  tabOf,
} from "../record/documents.js";
import { filterGroups } from "../record/folders.js";
import { deleteOutcome, deleteQuestion, processingPicked, selectAll, selectAllState, stopOutcome, stopQuestion } from "../record/picks.js";
import { statusLabel } from "../record/review.js";
import { UPLOADED_EVENT } from "../shell/UploadDialog.jsx";
import Button from "../ui/Button.jsx";
import ExportButton from "../components/ExportButton.jsx";
import { Card, PageHeader } from "../ui/Card.jsx";
import { Input, Select } from "../ui/Field.jsx";
import Tabs from "../ui/Tabs.jsx";
import { useToast } from "../ui/toastContext.js";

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

function DocumentsPage() {
  const [params, setParams] = useSearchParams();
  const filter = readFilter(params);
  const search = filterSearch(filter);
  const tab = tabOf(filter);
  const [entries, setEntries] = useState(null);
  const [needs, setNeeds] = useState(null);
  const [next, setNext] = useState(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [folders, setFolders] = useState([]);
  const [error, setError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [query, setQuery] = useState(filter.q);
  // Documents picked to act on together, and the ones being asked about.
  const [picked, setPicked] = useState([]);
  const [asking, setAsking] = useState(null);
  const [acting, setActing] = useState("");
  const { user } = useAuth();
  const toast = useToast();
  const canAsk = can(user, PERM.documentRead);
  const canDelete = can(user, PERM.documentDelete);
  const canStop = can(user, PERM.documentReprocess);
  const canPick = canAsk || canDelete || canStop;
  const toStop = canStop ? processingPicked(picked, entries) : [];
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
    fetchFolders()
      .then((data) => !cancelled && setFolders(Array.isArray(data) ? data.filter((f) => f.kind !== "custom" || f.documents > 0) : []))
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

  async function deletePicked() {
    const ids = [...picked];
    if (!window.confirm(deleteQuestion(ids.length))) return;
    setActing("delete");
    setActionError(null);
    try {
      const data = await deleteDocuments(ids);
      const outcome = deleteOutcome(data?.counts);
      toast.show(outcome.text, outcome.tone);
      setPicked([]);
      setAsking((a) => (a && a.some((id) => ids.includes(id)) ? null : a));
      load(true);
    } catch (err) {
      setActionError(err);
    } finally {
      setActing("");
    }
  }

  async function stopPicked() {
    const ids = [...toStop];
    if (!window.confirm(stopQuestion(ids.length, picked.length))) return;
    setActing("stop");
    setActionError(null);
    try {
      const data = await stopDocuments(ids);
      const outcome = stopOutcome(data?.counts);
      toast.show(outcome.text, outcome.tone);
      setPicked([]);
      load(true);
    } catch (err) {
      setActionError(err);
    } finally {
      setActing("");
    }
  }

  function update(change) {
    setParams(new URLSearchParams(filterSearch({ ...filter, ...change })), { replace: true });
  }

  const counts = needsTabs(needs);
  const tabs = [
    { id: "all", label: "All" },
    { id: "needs", label: "Needs you", count: needs ? counts.total : undefined },
    { id: "attention", label: "Needs attention" },
    { id: "audit", label: "Audit samples" },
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
          <Select value={filter.domain} onChange={(e) => update({ domain: e.target.value })} aria-label="Kind" className="w-auto">
            <option value="">Every kind</option>
            {Object.entries(DOMAIN_LABELS).map(([d, label]) => (
              <option key={d} value={d}>
                {label}
              </option>
            ))}
          </Select>
          {folders.length > 0 && (
            <Select value={filter.inFolder} onChange={(e) => update({ inFolder: e.target.value })} aria-label="Folder" className="w-auto">
              <option value="">Every folder</option>
              {filterGroups(folders, filter.inFolder).map((g) => (
                <optgroup key={g.id} label={g.label}>
                  {g.folders.map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
                </optgroup>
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
        </form>
        <p className="px-4 pb-3 text-sm text-muted">{EXPLAIN[tab]}</p>
        <div className="flex flex-col gap-2 px-4">
          <ApiErrorNotice error={error} />
          <ApiErrorNotice error={actionError} />
        </div>
        {picked.length > 0 && (
          <div className="mx-4 mt-3 flex flex-wrap items-center gap-2 rounded-md border border-info-line bg-info-soft px-3 py-2 text-sm" role="region" aria-label="Picked documents">
            <span className="text-fg">{picked.length === 1 ? "1 document picked" : `${picked.length} documents picked`}</span>
            {canAsk && (
              <>
                <Button size="sm" variant="primary" disabled={picked.length > MAX_SELECTION} onClick={() => setAsking([...picked])}>
                  {askAboutLabel(picked.length)}
                </Button>
                <ExportButton owner={{ documentIds: picked }} disabled={picked.length > MAX_SELECTION} />
              </>
            )}
            {toStop.length > 0 && (
              <Button size="sm" icon="stop" disabled={picked.length > MAX_SELECTION || acting !== ""} loading={acting === "stop"} onClick={stopPicked}>
                Stop processing
              </Button>
            )}
            {canDelete && (
              <Button size="sm" variant="danger" disabled={picked.length > MAX_SELECTION || acting !== ""} loading={acting === "delete"} onClick={deletePicked}>
                Delete
              </Button>
            )}
            <Button size="sm" onClick={() => setPicked([])}>
              Clear
            </Button>
          </div>
        )}
        {asking && (
          <div className="mx-4 mt-3 rounded-md border border-line p-4">
            <p className="mb-2 text-xs text-faint">{asking.length === 1 ? "Asking about 1 picked document." : `Asking about ${asking.length} picked documents.`}</p>
            <ChatPanel key={asking.join(",")} owner={{ documentIds: asking }} startOpen onClose={() => setAsking(null)} />
          </div>
        )}
        <DocumentsTable
          picked={canPick ? picked : null}
          onPick={(id, on) => setPicked((p) => togglePick(p, id, on))}
          selectAll={canPick ? selectAllState(picked, entries) : null}
          onSelectAll={() => setPicked((p) => selectAll(p, entries))}
          entries={entries}
          loading={!entries && !error}
          empty={filter.q ? `No file names contain "${filter.q}".` : EMPTY[tab]}
          onChanged={() => load(true)}
          onError={setActionError}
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
