// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { chatOwnerOf, documentActions, documentTabs, shownTab } from "./documentPage.js";

const CLINICIAN = { permissions: ["document.read", "document.reprocess", "document.delete", "folder.write", "review.write"] };
const ADMIN = { permissions: ["audit.read"] };
const LAB = { id: "d1", domain: "medical", folder: { id: "f1", kind: "entity", domain: "medical" }, original_name: "a.pdf" };

function ids(list) {
  return list.map((x) => x.id);
}

test("a processed document's tabs; the trail only for one uploaded to the organisation", () => {
  assert.deepEqual(ids(documentTabs(LAB, "needs_review", CLINICIAN)), ["record", "page", "decisions", "trace", "chat"]);
  assert.deepEqual(ids(documentTabs(LAB, "generating", CLINICIAN)), ["decisions", "trace", "chat"]);
  assert.deepEqual(ids(documentTabs({ ...LAB, patient_id: "p1", folder: null }, "ready", CLINICIAN)), ["record", "page", "trace", "chat"]);
  assert.equal(documentTabs({ ...LAB, domain: "other", folder: { id: "o", kind: "system", domain: null } }, "ready", CLINICIAN)[0].label, "Pages");
  assert.equal(shownTab(documentTabs(LAB, "ready", CLINICIAN), "trace"), "trace");
  assert.equal(shownTab(documentTabs(LAB, "generating", CLINICIAN), "record"), "decisions");
});

test("questions are about the document's patient's or vendor's folder", () => {
  assert.deepEqual(chatOwnerOf(LAB), { folderId: "f1", domain: "medical" });
  assert.equal(chatOwnerOf({ ...LAB, folder: { id: "u", kind: "system", domain: null } }), null);
  assert.deepEqual(chatOwnerOf({ case_id: "c1" }), { caseId: "c1" });
  assert.deepEqual(chatOwnerOf({ patient_id: "p1", domain: "medical" }), { patientId: "p1" });
});

test("actions by status and permission", () => {
  const state = { record: {}, auditing: false };
  assert.deepEqual(ids(documentActions(LAB, "needs_review", CLINICIAN, state)), ["reprocess", "move", "labels", "print", "delete"]);
  // Being read: nothing to reprocess, move or print yet.
  assert.deepEqual(ids(documentActions(LAB, "generating", CLINICIAN, {})), ["labels", "delete"]);
  assert.deepEqual(ids(documentActions(LAB, "failed", CLINICIAN, {})), ["retry", "move", "labels", "delete"]);
  // While reviewing a new run would discard the reviews.
  assert.ok(!ids(documentActions(LAB, "needs_review", CLINICIAN, { ...state, reviewing: true })).includes("reprocess"));
  // Reprocess waits for the record: its question counts the reviews it discards.
  assert.equal(documentActions(LAB, "ready", CLINICIAN, {}).find((a) => a.id === "reprocess").disabled, true);
  const audit = documentActions(LAB, "checks_passed", CLINICIAN, { ...state, auditing: true, auditLeft: 2 }).find((a) => a.id === "audit");
  assert.equal(audit.disabled, true);
  // A patient's document of the old kind is neither moved nor labelled.
  assert.deepEqual(ids(documentActions({ ...LAB, patient_id: "p1" }, "ready", CLINICIAN, state)), ["reprocess", "print", "delete"]);
  assert.deepEqual(documentActions(LAB, "ready", ADMIN, state).map((a) => a.id), ["print"]);
});

test("the pill's status and where a deleted document's page goes", async () => {
  const { afterDelete, pillStatus } = await import("./documentPage.js");
  assert.equal(pillStatus("generating"), "processing");
  assert.equal(pillStatus("ready"), "verified");
  assert.equal(pillStatus("needs_review"), "needs_review");
  assert.equal(afterDelete(LAB), "/folders/f1");
  assert.equal(afterDelete({}), "/documents");
});
