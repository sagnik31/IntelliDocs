// src/record/documents.js
//
// The documents list's filters: read from the page's address, written back
// to it, and turned into the API's query. One list of every document,
// patients' and folders' alike, with a filter for what needs attention and
// one for the optional audit samples. See
// docs/adr/0015-patient-records-on-the-desktop.md,
// docs/adr/0011-clinician-review.md and docs/adr/0018-domain-packs.md.
import { FINANCE, MEDICAL, domainOf, valueListShown } from "./cases.js";
import { STATUS_LABELS, statusLabel } from "./review.js";

export const DOCUMENT_STATUSES = Object.keys(STATUS_LABELS);

// The kinds of document the list filters by: a pack, in plain words, and
// documents no pack reads.
export const DOMAIN_LABELS = {
  [MEDICAL]: "Medical records",
  [FINANCE]: "Invoices and receipts",
  other: "Other documents",
};

// What a document may wait for from a person, as the "Needs you" tab's
// parts name it (the API's needs filter;
// docs/adr/0019-intellidocs-routing-filing-and-folders.md).
export const NEEDS_LABELS = { confirm: "Confirm the domain", choose: "Choose the domain", review: "Review" };

// The longest file-name search the API takes.
export const MAX_QUERY = 200;

const ID = /^[0-9a-fA-F-]{36}$/;

// The filter in a page address's search part (a URLSearchParams); anything
// unknown is dropped, so a bad link shows every document. A document is a
// patient's or a case's (an invoice folder of the old kind), so a patient
// chosen drops the case. `inFolder` is an app-made folder (the documents
// it files), `needs` what a person must do, `q` part of the file name.
export function readFilter(params) {
  const patient = ID.test(params.get("patient") || "") ? params.get("patient") : "";
  const folder = ID.test(params.get("case") || "") ? params.get("case") : "";
  const inFolder = ID.test(params.get("folder") || "") ? params.get("folder") : "";
  const needs = params.get("needs") || "";
  const q = (params.get("q") || "").trim().slice(0, MAX_QUERY);
  const domain = params.get("domain") || "";
  const status = params.get("status") || "";
  const attention = params.get("attention") === "1";
  const audit = !attention && params.get("audit") === "1";
  return {
    patient,
    folder: patient ? "" : folder,
    domain: domain in DOMAIN_LABELS ? domain : "",
    status: DOCUMENT_STATUSES.includes(status) ? status : "",
    attention,
    audit,
    inFolder,
    needs: needs in NEEDS_LABELS ? needs : "",
    q,
  };
}

// The filter as a search string ("" or "?status=failed&attention=1"), for
// the page's address and the API's.
export function filterSearch(filter) {
  const q = new URLSearchParams();
  if (filter.patient) q.set("patient", filter.patient);
  else if (filter.folder) q.set("case", filter.folder);
  if (filter.inFolder) q.set("folder", filter.inFolder);
  if (filter.needs) q.set("needs", filter.needs);
  if (filter.q) q.set("q", filter.q);
  if (filter.domain) q.set("domain", filter.domain);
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
  if (!entry.domain && !entry.patient_id && !entry.case_id && entry.route_outcome) {
    return "Waiting for a person to choose its domain";
  }
  if (entry.status === "needs_review") {
    const n = entry.flagged;
    if (n === 0) return "Reviewed, waiting for a sign-off";
    return n === 1 ? "Needs review: 1 value" : `Needs review: ${n} values`;
  }
  return statusLabel(entry.status);
}

// Where an entry opens: in review mode when it has values to review or an
// open audit, else its page (a failed one offers Try again there). A pack
// with no list of values to review opens on its page.
export function entryLink(entry) {
  const page = `/documents/${encodeURIComponent(entry.document_id)}`;
  const review = entry.status === "needs_review" || (entry.status === "checks_passed" && entry.audit_open);
  return review && valueListShown(entry) ? `${page}?review=1` : page;
}

// The "Needs you" tab's parts ({ id, label, count }) from the list's needs
// counts, and how many in all.
export function needsTabs(counts) {
  const c = counts || {};
  const parts = Object.entries(NEEDS_LABELS).map(([id, label]) => ({ id, label, count: Number(c[id]) || 0 }));
  return { parts, total: parts.reduce((n, p) => n + p.count, 0) };
}

// Who or what a document belongs to, as the list shows it: its patient
// (with the MRN), its case, or the app-made folder it is filed in, and
// where that opens (null where there is no page for it). A document not
// filed yet says why.
export function entryOwner(entry) {
  if (!entry.patient_id && !entry.case_id) {
    if (entry.folder_id) return { to: `/folders/${encodeURIComponent(entry.folder_id)}`, name: entry.folder_name || "Folder", detail: "" };
    const waiting = entry.route_outcome === "undecided" || entry.route_outcome === "mixed";
    return { to: null, name: waiting ? "Not filed: choose its domain" : "Not filed yet", detail: "" };
  }
  if (entry.case_id) {
    return { to: `/folders/${encodeURIComponent(entry.case_id)}`, name: entry.case_name || "Folder", detail: "Folder" };
  }
  return {
    to: `/patients/${encodeURIComponent(entry.patient_id)}`,
    name: entry.patient_name || "Patient",
    detail: entry.patient_mrn || "",
  };
}

const TYPE_LABELS = {
  [MEDICAL]: { lab_report: "Lab report", prescription: "Prescription", other: "Other" },
  [FINANCE]: { tax_invoice: "Tax invoice", receipt: "Receipt", other: "Other" },
};

// A document's type in plain words, by its pack; "Not yet read" before a
// record says. A type its pack doesn't read yet (LC-14) says so, and a
// document of no pack, or whose domain isn't chosen, says that.
export function entryType(entry) {
  if (entry.domain === "other") return "Other document";
  if (entry.domain === "" && !entry.patient_id && !entry.case_id) {
    return entry.route_outcome ? "Kind not chosen" : "Not yet read";
  }
  if (entry.document_type === "other") return "Type not supported yet";
  return TYPE_LABELS[domainOf(entry)]?.[entry.document_type] || "Not yet read";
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

// The folder filter's options ({ id, label }), as patientOptions: a folder
// chosen in the address but not loaded still gets an option, named from
// the list's entries.
export function folderOptions(folders, selected, entries) {
  const options = folders.map((f) => ({ id: f.id, label: f.name }));
  if (!selected || options.some((o) => o.id === selected)) return options;
  const named = (entries || []).find((e) => e.case_id === selected)?.case_name;
  return [{ id: selected, label: named || "Selected folder" }, ...options];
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

// Which of the list's tabs a filter shows: "needs" (a part of Needs you),
// "attention", "audit" or "all".
export function tabOf(filter) {
  if (filter.needs) return "needs";
  if (filter.attention) return "attention";
  if (filter.audit) return "audit";
  return "all";
}

// The filter change a tab makes. Needs you opens on its first part that
// has documents waiting, else on Review.
export function tabChange(tab, counts) {
  const none = { needs: "", attention: false, audit: false };
  if (tab === "needs") {
    const first = needsTabs(counts).parts.find((p) => p.count > 0);
    return { ...none, needs: first ? first.id : "review" };
  }
  if (tab === "attention") return { ...none, attention: true };
  if (tab === "audit") return { ...none, audit: true };
  return none;
}

// Whether the list shows a document still being read, so the page polls.
export function anyProcessing(entries) {
  return (entries || []).some((e) => e.status === "processing" || e.status === "not_started");
}
