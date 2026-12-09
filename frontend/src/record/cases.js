// Cases of the domain packs other than the medical one, and what a page
// shows for a document of each pack. Plain functions, so they are tested
// without a browser. A patient is the medical pack's case; a folder of
// invoices and receipts is the finance pack's. See docs/adr/0018-domain-packs.md.

export const MEDICAL = "medical";
export const FINANCE = "finance";

// The longest case name the API takes (backend/internal/httpapi/cases.go).
export const MAX_CASE_NAME = 200;

// A document's pack: a patient's document from before packs names none.
// A document uploaded to no patient or case names its pack once routed;
// until then it is "undecided" (docs/adr/0019-intellidocs-routing-filing-and-folders.md).
export function domainOf(doc) {
  if (doc?.domain) return doc.domain;
  return doc && !doc.patient_id && !doc.case_id ? "undecided" : MEDICAL;
}

import { awaitsSignOff } from "./review.js";

// Where the document page's way back goes: the document's folder or its
// patient.
export function ownerLink(doc) {
  if (!doc) return { to: "/patients", label: "← Back to patients" };
  if (doc.case_id) return { to: `/folders/${doc.case_id}`, label: "← Back to the folder" };
  if (!doc.patient_id) return { to: "/documents", label: "← Back to documents" };
  return { to: `/patients/${doc.patient_id}`, label: "← Back to the patient" };
}

// Which list of values, with its review controls, a document's page shows:
// a medical record's items ("medical") or an invoice's parts ("invoice");
// null for a pack with none.
export function valueList(doc) {
  const domain = domainOf(doc);
  if (domain === MEDICAL) return "medical";
  if (domain === FINANCE) return "invoice";
  return null;
}

export function valueListShown(doc) {
  return valueList(doc) !== null;
}

// Who reviews a document's values, as its page says.
export function reviewerWord(doc) {
  return domainOf(doc) === MEDICAL ? "a clinician" : "a reviewer";
}

// What the questions on a document's page are about: its patient's
// records, or its folder's invoices; null when it has neither.
export function chatOwner(doc) {
  if (doc?.case_id) return { caseId: doc.case_id };
  if (doc?.patient_id && domainOf(doc) === MEDICAL) return { patientId: doc.patient_id };
  return null;
}

export function chatShown(doc) {
  return chatOwner(doc) !== null;
}

// The name a folder is saved with (spaces collapsed, as the API does), or
// what is wrong with it.
export function checkCaseName(raw) {
  const name = String(raw ?? "").split(/\s+/).filter(Boolean).join(" ");
  if (name === "") return { name, error: "Give the folder a name." };
  if ([...name].length > MAX_CASE_NAME) {
    return { name, error: `A folder's name can be at most ${MAX_CASE_NAME} characters.` };
  }
  return { name, error: "" };
}

// The count line of a folder in the list.
export function folderCounts(folder) {
  const docs = folder?.documents ?? 0;
  const parts = [`${docs} ${docs === 1 ? "document" : "documents"}`];
  const attention = folder?.attention ?? 0;
  if (attention > 0) parts.push(`${attention} need${attention === 1 ? "s" : ""} attention`);
  return parts.join(" · ");
}

// What to ask before deleting a folder, and one of its documents.
export function deleteFolderQuestion(folder, documentCount) {
  const docs =
    documentCount === 0 ? "" : ` and ${documentCount === 1 ? "its document" : `its ${documentCount} documents`}`;
  return (
    `Delete the folder ${folder.name}${docs}? It will no longer appear anywhere in IntelliDocs. ` +
    "Nothing is erased from this computer: the records and files stay in the data folder until it is purged."
  );
}

export function deleteFolderDocumentQuestion(doc) {
  return `Delete ${doc.original_name}? It will no longer appear in this folder. Nothing is erased from this computer.`;
}

// Whether the page offers to sign a document off as verified: once it
// passed every check, or nothing in it awaits review, in every pack whose
// values can be reviewed. A pack with no list of values offers it only
// once it passed every check (the API refuses a sign-off while any value
// is flagged).
export function signOffOffered(doc, status, record) {
  if (valueListShown(doc)) return awaitsSignOff(status, record);
  return Boolean(record) && status === "checks_passed";
}
