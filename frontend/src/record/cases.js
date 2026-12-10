// The domain packs, and what a page shows for a document of each pack.
// Plain functions, so they are tested without a browser. See
// docs/adr/0018-domain-packs.md.

export const MEDICAL = "medical";
export const FINANCE = "finance";

// A document's pack, named once it is routed; until then it is
// "undecided" (docs/adr/0019-intellidocs-routing-filing-and-folders.md).
// Before the document has loaded, the medical pack's words.
export function domainOf(doc) {
  if (doc?.domain) return doc.domain;
  return doc ? "undecided" : MEDICAL;
}

import { awaitsSignOff } from "./review.js";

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
