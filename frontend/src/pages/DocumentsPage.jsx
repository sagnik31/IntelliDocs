// src/pages/DocumentsPage.jsx
//
// Every document the person may see, across patients and folders, newest
// first, with its patient or folder, status and date. It filters by kind
// (medical records or invoices), by patient or folder, by status, by what
// needs attention (flagged documents to review and sign off, and failed
// ones to try again) and by the optional audit samples. The filter lives in
// the address, so a link (a notification's, say) opens it filtered. It
// shows a page at a time, with older documents on request. See
// docs/adr/0015-patient-records-on-the-desktop.md,
// docs/adr/0011-clinician-review.md and docs/adr/0018-domain-packs.md.
import React, { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { fetchCases, fetchDocuments, fetchPatients } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { FINANCE, MEDICAL } from "../record/cases.js";
import {
  DOCUMENT_STATUSES,
  DOMAIN_LABELS,
  PATIENT_LIST_LIMIT,
  entryLabel,
  entryLink,
  entryOwner,
  entryType,
  folderOptions,
  filterSearch,
  listCapped,
  nextPageSearch,
  patientOptions,
  readFilter,
  uploadDay,
} from "../record/documents.js";
import { statusLabel } from "../record/review.js";

const LABEL_COLOURS = {
  needs_review: "text-amber-800",
  failed: "text-red-700",
  checks_passed: "text-sky-800",
  verified: "text-emerald-800",
};

function chip(on) {
  return `px-3 py-1 rounded border ${on ? "border-blue-600 bg-blue-50" : "border-slate-300"}`;
}

function DocumentsPage() {
  const [params, setParams] = useSearchParams();
  const filter = readFilter(params);
  const search = filterSearch(filter);
  const [entries, setEntries] = useState(null);
  const [next, setNext] = useState(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [patients, setPatients] = useState([]);
  const [folders, setFolders] = useState([]);
  const [error, setError] = useState(null);
  const shown = useRef(search);
  shown.current = search;

  useEffect(() => {
    let cancelled = false;
    setEntries(null);
    setNext(null);
    setError(null);
    fetchDocuments(search)
      .then((data) => {
        if (cancelled) return;
        setEntries(data.documents);
        setNext(nextPageSearch(search, data));
      })
      .catch((err) => !cancelled && setError(err));
    return () => {
      cancelled = true;
    };
  }, [search]);

  // The next page, for the filter now shown: a page that arrives after the
  // filter changed is dropped.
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

  function update(change) {
    setParams(new URLSearchParams(filterSearch({ ...filter, ...change })), { replace: true });
  }

  const all = !filter.attention && !filter.audit;

  return (
    <div className="bg-white rounded-xl shadow p-6">
      <h1 className="text-xl font-semibold mb-3">Documents</h1>
      <div className="flex flex-wrap items-center gap-2 text-sm mb-3">
        <button type="button" className={chip(all)} aria-pressed={all} onClick={() => update({ attention: false, audit: false })}>
          All
        </button>
        <button
          type="button"
          className={chip(filter.attention)}
          aria-pressed={filter.attention}
          onClick={() => update({ attention: true, audit: false })}
        >
          Needs attention
        </button>
        <button
          type="button"
          className={chip(filter.audit)}
          aria-pressed={filter.audit}
          onClick={() => update({ attention: false, audit: true })}
        >
          Audit samples (optional)
        </button>
        <label className="ml-2">
          <span className="sr-only">Kind</span>
          <select
            value={filter.domain}
            onChange={(e) => update({ domain: e.target.value, patient: "", folder: "" })}
            className="border rounded px-2 py-1"
          >
            <option value="">Every kind</option>
            {Object.entries(DOMAIN_LABELS).map(([d, label]) => (
              <option key={d} value={d}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {filter.domain !== FINANCE && (
          <label>
            <span className="sr-only">Patient</span>
            <select
              value={filter.patient}
              onChange={(e) => update({ patient: e.target.value, folder: "" })}
              className="border rounded px-2 py-1"
            >
              <option value="">Every patient</option>
              {patientOptions(patients, filter.patient, entries).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.label}
                </option>
              ))}
            </select>
            {listCapped(patients, PATIENT_LIST_LIMIT) && (
              <span className="ml-1 text-xs text-slate-500">First {PATIENT_LIST_LIMIT} patients only</span>
            )}
          </label>
        )}
        {filter.domain !== MEDICAL && (folders.length > 0 || filter.folder) && (
          <label>
            <span className="sr-only">Folder</span>
            <select
              value={filter.folder}
              onChange={(e) => update({ folder: e.target.value, patient: "" })}
              className="border rounded px-2 py-1"
            >
              <option value="">Every folder</option>
              {folderOptions(folders, filter.folder, entries).map((f) => (
                <option key={f.id} value={f.id}>
                  {f.label}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          <span className="sr-only">Status</span>
          <select
            value={filter.status}
            onChange={(e) => update({ status: e.target.value })}
            className="border rounded px-2 py-1"
          >
            <option value="">Any status</option>
            {DOCUMENT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {statusLabel(s)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="text-sm text-slate-600 mb-4">
        {filter.audit
          ? "Documents that passed every check, drawn at random for a person to read in full. Checking them is optional; it measures how often a wrong value passes the checks."
          : filter.attention
            ? "Documents with values the checks could not confirm, to review and sign off, and runs that failed, to try again. A document that passed every check needs no sign-off and is not listed here."
            : "Every document, newest first. A document that passed every check has not been read by a person."}
      </p>
      <ApiErrorNotice error={error} />
      {!entries && !error && <p className="text-sm text-slate-600">Loading…</p>}
      {entries && entries.length === 0 && (
        <p className="text-sm text-slate-600">
          {filter.attention ? "Nothing needs attention." : filter.audit ? "No audit sample is open." : "No documents match."}
        </p>
      )}
      {entries && entries.length > 0 && (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-slate-500 border-b">
              <th className="py-1 pr-2">Uploaded</th>
              <th className="py-1 pr-2">Patient or folder</th>
              <th className="py-1 pr-2">Document</th>
              <th className="py-1">Status</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((e) => {
              const owner = entryOwner(e);
              return (
                <tr key={e.document_id} className="border-b border-slate-100 align-top">
                  <td className="py-2 pr-2 whitespace-nowrap">{uploadDay(e.uploaded_at)}</td>
                  <td className="py-2 pr-2">
                    <Link to={owner.to} className="text-blue-600 hover:underline">
                      {owner.name}
                    </Link>
                    {owner.detail && (
                      <div className={`text-xs text-slate-500${e.case_id ? "" : " font-mono"}`}>{owner.detail}</div>
                    )}
                  </td>
                  <td className="py-2 pr-2">
                    <Link to={entryLink(e)} className="text-blue-600 hover:underline">
                      {e.original_name}
                    </Link>
                    <div className="text-xs text-slate-500">
                      {entryType(e)}
                      {e.document_date ? ` · ${e.document_date}` : " · undated"}
                    </div>
                  </td>
                  <td className={`py-2 ${LABEL_COLOURS[e.status] || "text-slate-700"}`}>{entryLabel(e)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {entries && next && (
        <button
          type="button"
          onClick={loadOlder}
          disabled={loadingMore}
          className="mt-3 text-sm text-blue-600 hover:underline disabled:text-slate-400"
        >
          {loadingMore ? "Loading…" : "Older documents"}
        </button>
      )}
    </div>
  );
}

export default DocumentsPage;
