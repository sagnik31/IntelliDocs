// src/record/documents.js
//
// The documents list's filters: read from the page's address, written back
// to it, and turned into the API's query. One list of every document, with
// a filter for what needs attention and one for the optional audit samples.
// See docs/adr/0015-patient-records-on-the-desktop.md and
// docs/adr/0011-clinician-review.md.
import { STATUS_LABELS, statusLabel } from "./review.js";

export const DOCUMENT_STATUSES = Object.keys(STATUS_LABELS);

const ID = /^[0-9a-fA-F-]{36}$/;

// The filter in a page address's search part (a URLSearchParams); anything
// unknown is dropped, so a bad link shows every document.
export function readFilter(params) {
  const patient = params.get("patient") || "";
  const status = params.get("status") || "";
  const attention = params.get("attention") === "1";
  const audit = !attention && params.get("audit") === "1";
  return {
    patient: ID.test(patient) ? patient : "",
    status: DOCUMENT_STATUSES.includes(status) ? status : "",
    attention,
    audit,
  };
}

// The filter as a search string ("" or "?status=failed&attention=1"), for
// the page's address and the API's.
export function filterSearch(filter) {
  const q = new URLSearchParams();
  if (filter.patient) q.set("patient", filter.patient);
  if (filter.status) q.set("status", filter.status);
  if (filter.attention) q.set("attention", "1");
  else if (filter.audit) q.set("audit", "1");
  const s = q.toString();
  return s ? `?${s}` : "";
}

// Where a document stands, in plain words, as the list shows it. An open
// audit sample keeps the label of a document that passed every check, so
// the list never leaves out that no person has read it.
export function entryLabel(entry) {
  if (entry.status === "checks_passed" && entry.audit_open) {
    return `${statusLabel("checks_passed")} · Audit sample (optional): check every value`;
  }
  if (entry.status === "failed") return "Failed: try again";
  if (entry.status === "needs_review") {
    const n = entry.flagged;
    if (n === 0) return "Reviewed, waiting for a sign-off";
    return n === 1 ? "Needs review: 1 value" : `Needs review: ${n} values`;
  }
  return statusLabel(entry.status);
}

// Where an entry opens: in review mode when it has values to review or an
// open audit, else its page (a failed one offers Try again there).
export function entryLink(entry) {
  const page = `/insights/${encodeURIComponent(entry.document_id)}`;
  const review = entry.status === "needs_review" || (entry.status === "checks_passed" && entry.audit_open);
  return review ? `${page}?review=1` : page;
}

// The day a document was uploaded, as YYYY-MM-DD in timeZone (the
// browser's own when undefined), so the list shows the same day as the
// patient page; "" for a missing or unreadable timestamp.
export function uploadDay(iso, timeZone) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}

// The most patients the API lists unsearched: the first 200
// (backend/internal/db: maxPatientList; see docs/api.md). A list this long
// may have been cut off, so the page says so instead of presenting it as
// complete. The documents list pages instead (nextPageSearch).
export const PATIENT_LIST_LIMIT = 200;

export function listCapped(list, limit) {
  return Array.isArray(list) && list.length >= limit;
}

// The address of the documents list's next page: the filter's search with
// the cursor the last page ended on (the last document's upload time and
// id, so documents uploaded at the same moment are not skipped), or null
// on the last page.
export function nextPageSearch(search, page) {
  if (!page?.next_before || !page?.next_before_id) return null;
  const q = new URLSearchParams(search);
  q.set("before", page.next_before);
  q.set("before_id", page.next_before_id);
  return `?${q.toString()}`;
}

// The patient filter's options ({ id, label }). A patient chosen in the
// address but not among the loaded patients (past the cap) still gets an
// option, first, so the filter never silently reads "Every patient"; it is
// named from the list's entries when they are loaded.
export function patientOptions(patients, selected, entries) {
  const options = patients.map((p) => ({ id: p.id, label: p.mrn ? `${p.full_name} (${p.mrn})` : p.full_name }));
  if (!selected || options.some((o) => o.id === selected)) return options;
  const named = (entries || []).find((e) => e.patient_id === selected)?.patient_name;
  return [{ id: selected, label: named || "Selected patient" }, ...options];
}
