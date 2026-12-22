// src/record/review.js
//
// What the review screen needs from a record: the fields of each item a
// reviewer can correct, and what has been reviewed so far. Plain
// functions, so `npm test` checks them.
//
// A correction never replaces what was read: the record keeps the model's
// reading in `printed` and each correction beside it, with who and when.
// See docs/adr/0011-clinician-review.md.

// The readings of each kind of item a reviewer can correct, in the order
// shown. Labels from fixed lists (a remark's kind, a condition's kind) and
// citations are not readings, so they aren't here.
const CORRECTABLE = {
  observations: [
    ["test_name", "Test"],
    ["value_text", "Result"],
    ["unit", "Unit"],
    ["flag_printed", "Flag"],
    ["panel", "Panel"],
  ],
  medications: [
    ["name", "Name"],
    ["form", "Form"],
    ["strength", "Strength"],
    ["dose", "Dose"],
    ["frequency", "Frequency"],
    ["route", "Route"],
    ["duration", "Duration"],
    ["instructions", "Instructions"],
  ],
  conditions: [["text", "Text"]],
  remarks: [
    ["text", "Text"],
    ["test_name", "Test"],
    ["panel", "Panel"],
  ],
  vitals: [
    ["name", "Name"],
    ["value_text", "Value"],
    ["unit", "Unit"],
  ],
  allergies: [
    ["text", "Text"],
    ["substance", "Substance"],
    ["reaction", "Reaction"],
  ],
  procedures: [["name", "Name"], ["date", "Date"]],
  encounters: [["kind", "Kind"], ["date", "Date"], ["facility", "Facility"]],
  imaging_findings: [
    ["finding", "Finding"],
    ["modality", "Modality"],
    ["body_site", "Body site"],
    ["impression", "Impression"],
  ],
};

const PRINTED_TEXT_FIELDS = new Set(["date", "facility"]);

function textOf(value) {
  if (value === null || value === undefined) return null;
  return typeof value === "object" ? value.text ?? null : String(value);
}

// The fields of one clinical item a reviewer can correct:
// [{ field, label, value }], value being what was read (null when the
// model read nothing for a plain text field). A printed-text field that
// was not read (a date nobody printed) can't be corrected and is left out.
export function correctableFields(groupKey, printed) {
  const out = [];
  for (const [field, label] of CORRECTABLE[groupKey] || []) {
    const value = printed[field];
    if ((value === null || value === undefined) && PRINTED_TEXT_FIELDS.has(field)) continue;
    out.push({ field, label, value: textOf(value) });
  }
  if (groupKey === "observations") {
    (printed.reference_ranges || []).forEach((r, i) =>
      out.push({ field: `reference_ranges[${i}]`, label: `Reference range ${i + 1}`, value: r })
    );
  }
  return out;
}

const DOCUMENT_DATES = [
  ["report_date", "Report date"],
  ["collection_date", "Collection date"],
  ["prescription_date", "Prescription date"],
];

// The dates a reviewer may add to the document: [{ field, label, value }],
// value null. An undated document goes to review so that it can be dated
// there (docs/adr/0003-printed-and-derived-values.md), so when no date was
// read each date nobody printed is offered; a date added earlier stays
// correctable.
export function addableDates(document) {
  if (!document) return [];
  const printed = document.printed || {};
  const added = new Set((document.corrections || []).map((c) => c.field));
  const undated = !DOCUMENT_DATES.some(([field]) => printed[field]);
  return DOCUMENT_DATES.filter(([field]) => !printed[field] && (undated || added.has(field))).map(
    ([field, label]) => ({ field, label: `${label} (not read; add it)`, value: null })
  );
}

// Document-level signals a review must acknowledge by name: a plain
// confirm doesn't clear them (docs/adr/0011-clinician-review.md). Each is
// the statement the reviewer ticks.
const ACKNOWLEDGED_BY_NAME = {
  "LC-13": "I have checked that this document belongs to this patient.",
  "LC-17": "I have checked the results table on the original: no result is missing from the list.",
};

// What a review of this holder must acknowledge, while it awaits review:
// [{ signal, text }], in the order of its reasons. `statements` are the
// pack's: an invoice's are in invoiceView.js.
export function acknowledgementsNeeded(holder, statements = ACKNOWLEDGED_BY_NAME) {
  const p = holder?.provenance;
  if (!p || p.status !== "low_confidence") return [];
  const out = [];
  for (const reason of p.low_confidence_reasons || []) {
    const signal = /^(LC-\d{2})\b/.exec(reason)?.[1];
    if (p.prior_review?.accepted.includes(signal)) continue;
    if (signal && statements[signal] && !out.some((a) => a.signal === signal)) {
      out.push({ signal, text: statements[signal] });
    }
  }
  return out;
}

// A header value's key ("patient.name", "document.clinicians[0]") as the
// review API names it: { itemId, field }.
export function headerTarget(key) {
  const dot = key.indexOf(".");
  return { itemId: key.slice(0, dot), field: key.slice(dot + 1) };
}

// The corrections of an item (or the patient, or the document), oldest
// first: [{ field, original, corrected, reviewer, date, note }].
export function correctionsOf(holder) {
  return (holder?.corrections || []).map((c) => ({
    field: c.field,
    original: c.original,
    corrected: c.corrected,
    clinician: c.clinician,
    date: (c.at || "").slice(0, 10),
    note: c.note ?? null,
  }));
}

// The value a field shows now: its latest correction, else what was read.
export function currentValue(holder, field, read) {
  const list = holder?.corrections || [];
  for (let i = list.length - 1; i >= 0; i -= 1) {
    if (list[i].field === field) return list[i].corrected;
  }
  return read;
}

// "Corrected by Dr X on 2025-03-05" or "Confirmed by Dr X on 2025-03-05",
// or null when nobody has reviewed it.
export function reviewNote(holder) {
  const p = holder?.provenance;
  if (!p || !p.reviewed_by) return null;
  const date = (p.reviewed_at || "").slice(0, 10);
  if (p.status === "clinician_corrected") {
    const last = (holder.corrections || []).at(-1);
    return `Corrected by ${last?.clinician ?? p.reviewed_by} on ${(last?.at || p.reviewed_at || "").slice(0, 10)}`;
  }
  if (p.status === "clinician_confirmed") return `Confirmed by ${p.reviewed_by} on ${date}`;
  return null;
}

// Every part of a record reviewed on its own: a medical record's
// document, patient and items; an invoice's document, parties, details,
// totals and lines.
export function holdersOf(record) {
  if (record?.domain === "finance") {
    return [record.document, record.vendor, record.buyer, record.details, record.totals, ...(record.line_items || [])];
  }
  const holders = [record.document, record.patient];
  for (const group of Object.keys(CORRECTABLE)) holders.push(...(record[group] || []));
  return holders;
}

// How many values of the record still await review.
export function flaggedCount(record) {
  return holdersOf(record).filter((h) => h?.provenance?.status === "low_confidence").length;
}

// A document's processing status in words, the same on every page and
// list. A document that passed every check is done but was read by no
// person, and is never called verified (docs/adr/0011-clinician-review.md,
// docs/adr/0013-model-choice-after-the-first-live-evals.md).
export const STATUS_LABELS = {
  not_started: "Not started",
  processing: "Processing",
  checks_passed: "Passed every check, not read by a person",
  verified: "Verified by a person",
  needs_review: "Needs review",
  failed: "Failed",
  stopped: "Processing stopped",
};

export function statusLabel(status) {
  return STATUS_LABELS[status] ?? status ?? "Unknown";
}

// Whether a document needs attention: flagged values to review and sign
// off, or a failed run to try again. A document that passed every check
// does not.
export function needsAttention(status) {
  return status === "needs_review" || status === "failed";
}

// A document's status as the insight page names it: "ready" once
// verified, "checks_passed" (every check passed; done, but read by no
// person), "needs_review", or null for one with nothing to show yet. No
// run ends verified until an unsafe-error rate under 1% is shown on real
// documents, so only a reviewer makes a document "ready"
// (docs/adr/0013-model-choice-after-the-first-live-evals.md).
export function pageStatus(status) {
  if (status === "verified") return "ready";
  if (status === "checks_passed" || status === "needs_review") return status;
  return null;
}

// Whether a reviewer can sign the document off: it passed every check, or
// every value flagged in it has been reviewed. Either way the values nothing
// flagged are unread until then. Only a flagged document needs the
// sign-off; for one that passed every check it is optional
// (docs/adr/0011-clinician-review.md).
export function awaitsSignOff(status, record) {
  if (!record) return false;
  return status === "checks_passed" || (status === "needs_review" && flaggedCount(record) === 0);
}

// The document's status as the page names it after a saved review, from the
// API's answer ({ status, record_updated_at, flagged }). The answer's
// record_updated_at is not taken: the next review sends the updated_at that
// came with the values on screen, so it waits for the reloaded record.
export function statusAfterReview(result, status) {
  return pageStatus(result?.status) ?? status;
}

// How many values of the record a reviewer has confirmed or corrected
// (the document's and the patient's details count once each).
export function reviewedCount(record) {
  if (!record) return 0;
  return holdersOf(record).filter((h) => h?.provenance?.reviewed_by || h?.corrections?.length).length;
}

// The Insight panel after a review, by the state of its HTML: "current",
// "updating" (read again after a saved review) or "failed" (that read
// failed or came back without the HTML). Only the current HTML is shown,
// never the page from before the review beside the reviewed values.
// See docs/adr/0011-clinician-review.md.
export function insightNotice(state) {
  if (state === "updating") {
    return { showHtml: false, text: "Updating the insight after the review…", retry: false };
  }
  if (state === "failed") {
    return {
      showHtml: false,
      text: "The review was saved, but the insight could not be loaded again.",
      retry: true,
    };
  }
  return { showHtml: true, text: null, retry: false };
}

// What to ask before reprocessing: a new run replaces the record, so its
// reviews start again (docs/adr/0011-clinician-review.md), and on a CPU it
// takes minutes a page. Without the record (recordError, or null while it
// loads) the reviews can't be counted: a 404 means none is stored, so none
// is lost; otherwise the question says they go too.
export function reprocessQuestion(record, recordError = null) {
  let lost;
  if (!record) {
    lost =
      recordError?.status === 404
        ? ""
        : " Any reviews made on it will be discarded too; they could not be counted because its values did not load.";
  } else {
    const n = reviewedCount(record);
    lost =
      n === 0
        ? ""
        : ` The ${n === 1 ? "review" : `${n} reviews`} made on it will be discarded and must be made again.`;
  }
  return `Process this document again from the start? The new run replaces what was read.${lost} It can take several minutes a page.`;
}

// A holder's place in an open audit (the record response's `audit`, or
// null): "to check" while the audit still names it as unreviewed,
// "checked" once it was confirmed or corrected during the audit, and null
// with no open audit.
export function auditMark(audit, holderId) {
  if (!audit) return null;
  return (audit.unreviewed || []).includes(holderId) ? "to check" : "checked";
}

// How far an open audit is, in plain words: "3 values left to check", or
// that it can be finished. Null with no open audit.
export function auditProgress(audit) {
  if (!audit) return null;
  const n = (audit.unreviewed || []).length;
  if (n === 0) return "Every value is checked: the audit can be finished.";
  return n === 1 ? "1 value left to check" : `${n} values left to check`;
}

// The original upload's URL; a PDF opens at `page` when one is given.
export function originalFileUrl(base, documentId, page) {
  const url = `${base}/documents/${encodeURIComponent(documentId)}/file`;
  return Number.isInteger(page) && page >= 1 ? `${url}#page=${page}` : url;
}

// Whether a document's original is a PDF (else it is an image), from the
// stored name's extension, as the API decides its type.
export function isPdfName(name) {
  return /\.pdf$/i.test(name || "");
}
