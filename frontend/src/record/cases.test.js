import { test } from "node:test";
import assert from "node:assert/strict";
import {
  chatOwner,
  chatShown,
  checkCaseName,
  deleteFolderDocumentQuestion,
  deleteFolderQuestion,
  domainOf,
  folderCounts,
  MAX_CASE_NAME,
  ownerLink,
  reviewerWord,
  signOffOffered,
  valueList,
  valueListShown,
} from "./cases.js";

const invoice = { id: "d1", case_id: "c1", domain: "finance", original_name: "bill.pdf" };
const report = { id: "d2", patient_id: "p1", domain: "medical", original_name: "cbc.pdf" };

test("a document from before packs is the medical pack's", () => {
  assert.equal(domainOf({ patient_id: "p1" }), "medical");
  assert.equal(domainOf(invoice), "finance");
  assert.equal(domainOf(null), "medical");
});

test("the way back goes to the document's folder or patient", () => {
  assert.deepEqual(ownerLink(invoice), { to: "/folders/c1", label: "← Back to the folder" });
  assert.deepEqual(ownerLink(report), { to: "/patients/p1", label: "← Back to the patient" });
  assert.equal(ownerLink(null).to, "/patients");
});

test("each pack lists its own values, and the chat its own case's", () => {
  assert.equal(valueListShown(report), true);
  assert.equal(valueListShown(invoice), true);
  assert.equal(valueList(report), "medical");
  assert.equal(valueList({ patient_id: "p1" }), "medical"); // from before packs
  assert.equal(valueList(invoice), "invoice");
  assert.equal(valueList({ domain: "recipes" }), null);
  assert.equal(reviewerWord(report), "a clinician");
  assert.equal(reviewerWord(invoice), "a reviewer");
  assert.equal(chatShown(report), true);
  assert.equal(chatShown(invoice), true);
  assert.equal(chatShown({ domain: "medical" }), false); // no patient to ask about
  // Questions on an invoice's page are about its folder.
  assert.deepEqual(chatOwner(invoice), { caseId: "c1" });
  assert.deepEqual(chatOwner(report), { patientId: report.patient_id });
});

test("a folder's name is collapsed and checked as the API does", () => {
  assert.deepEqual(checkCaseName("  Sharma   household "), { name: "Sharma household", error: "" });
  assert.match(checkCaseName("   ").error, /name/);
  assert.equal(checkCaseName("a".repeat(MAX_CASE_NAME)).error, "");
  assert.match(checkCaseName("a".repeat(MAX_CASE_NAME + 1)).error, /at most 200/);
  // Characters, not UTF-16 units, as the API counts them.
  assert.equal(checkCaseName("😀".repeat(MAX_CASE_NAME)).error, "");
});

test("a folder's counts read in words", () => {
  assert.equal(folderCounts({ documents: 0, attention: 0 }), "0 documents");
  assert.equal(folderCounts({ documents: 1, attention: 1 }), "1 document · 1 needs attention");
  assert.equal(folderCounts({ documents: 3, attention: 2 }), "3 documents · 2 need attention");
});

test("deleting asks with the folder's name and how many documents go with it", () => {
  const q = deleteFolderQuestion({ name: "Home" }, 2);
  assert.match(q, /^Delete the folder Home and its 2 documents\?/);
  assert.match(deleteFolderQuestion({ name: "Home" }, 1), /and its document\?/);
  assert.match(deleteFolderQuestion({ name: "Home" }, 0), /^Delete the folder Home\?/);
  assert.match(deleteFolderDocumentQuestion(invoice), /^Delete bill\.pdf\? .*this folder/);
});

test("an invoice is offered a sign-off once nothing in it awaits review", () => {
  const flagged = { domain: "finance", totals: { provenance: { status: "low_confidence" } } };
  const reviewed = { domain: "finance", totals: { provenance: { status: "clinician_corrected" } } };
  assert.equal(signOffOffered(invoice, "checks_passed", flagged), true);
  assert.equal(signOffOffered(invoice, "needs_review", flagged), false);
  assert.equal(signOffOffered(invoice, "needs_review", reviewed), true);
  assert.equal(signOffOffered(invoice, "checks_passed", null), false);
  // A pack with no list of values: only once it passed every check.
  const other = { domain: "recipes" };
  assert.equal(signOffOffered(other, "checks_passed", {}), true);
  assert.equal(signOffOffered(other, "needs_review", {}), false);
  // A medical document keeps its own rule: nothing left to review.
  const medical = { document: {}, patient: {} };
  assert.equal(signOffOffered(report, "needs_review", medical), true);
});

test("a document uploaded to no patient or case shows no value list until it is routed", () => {
  const routed = (domain) => ({ id: "d1", domain, patient_id: undefined, case_id: undefined });
  assert.equal(domainOf(routed("")), "undecided");
  assert.equal(valueList(routed("")), null);
  assert.equal(valueList(routed("other")), null);
  assert.equal(valueList(routed("medical")), "medical");
  assert.equal(valueList(routed("finance")), "invoice");
  assert.deepEqual(ownerLink(routed("finance")), { to: "/documents", label: "← Back to documents" });
});
