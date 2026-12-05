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
  signOffOffered,
  valueListShown,
} from "./cases.js";

const invoice = { id: "d1", case_id: "c1", domain: "invoices", original_name: "bill.pdf" };
const report = { id: "d2", patient_id: "p1", domain: "medical", original_name: "cbc.pdf" };

test("a document from before packs is the medical pack's", () => {
  assert.equal(domainOf({ patient_id: "p1" }), "medical");
  assert.equal(domainOf(invoice), "invoices");
  assert.equal(domainOf(null), "medical");
});

test("the way back goes to the document's folder or patient", () => {
  assert.deepEqual(ownerLink(invoice), { to: "/folders/c1", label: "← Back to the folder" });
  assert.deepEqual(ownerLink(report), { to: "/patients/p1", label: "← Back to the patient" });
  assert.equal(ownerLink(null).to, "/patients");
});

test("the value list and the chat are the medical pack's", () => {
  assert.equal(valueListShown(report), true);
  assert.equal(valueListShown(invoice), false);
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

test("an invoice is offered a sign-off only when it passed every check", () => {
  const record = { domain: "invoices", line_items: [{ provenance: { status: "low_confidence" } }] };
  assert.equal(signOffOffered(invoice, "checks_passed", record), true);
  assert.equal(signOffOffered(invoice, "needs_review", record), false);
  assert.equal(signOffOffered(invoice, "checks_passed", null), false);
  // A medical document keeps its own rule: nothing left to review.
  const medical = { document: {}, patient: {} };
  assert.equal(signOffOffered(report, "needs_review", medical), true);
});
