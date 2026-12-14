// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { chatOwnerOf, documentActions, documentTabs, shownTab } from "./documentPage.js";

const REVIEWER = { permissions: ["document.read", "document.reprocess", "document.delete", "folder.write", "review.write"] };
const ADMIN = { permissions: ["audit.read"] };
const LAB = { id: "d1", domain: "medical", folder: { id: "f1", kind: "entity", domain: "medical" }, original_name: "a.pdf" };

function ids(list) {
  return list.map((x) => x.id);
}

test("a processed document's tabs", () => {
  assert.deepEqual(ids(documentTabs(LAB, "needs_review", REVIEWER)), ["record", "page", "decisions", "trace", "chat"]);
  assert.deepEqual(ids(documentTabs(LAB, "generating", REVIEWER)), ["decisions", "trace", "chat"]);
  assert.deepEqual(ids(documentTabs({ ...LAB, folder: null }, "ready", REVIEWER)), ["record", "page", "decisions", "trace"]);
  assert.equal(documentTabs({ ...LAB, domain: "other", folder: { id: "o", kind: "system", domain: null } }, "ready", REVIEWER)[0].label, "Pages");
  assert.equal(shownTab(documentTabs(LAB, "ready", REVIEWER), "trace"), "trace");
  assert.equal(shownTab(documentTabs(LAB, "generating", REVIEWER), "record"), "decisions");
});

test("questions are about the document's patient's or vendor's folder", () => {
  assert.deepEqual(chatOwnerOf(LAB), { folderId: "f1", domain: "medical" });
  assert.equal(chatOwnerOf({ ...LAB, folder: { id: "u", kind: "system", domain: null } }), null);
  assert.equal(chatOwnerOf({ ...LAB, folder: null }), null);
});

test("actions by status and permission", () => {
  const state = { record: {}, auditing: false };
  assert.deepEqual(ids(documentActions(LAB, "needs_review", REVIEWER, state)), ["reprocess", "move", "labels", "print", "delete"]);
  // Being read: nothing to reprocess, move or print yet; it can be stopped.
  assert.deepEqual(ids(documentActions(LAB, "generating", REVIEWER, {})), ["stop", "labels", "delete"]);
  assert.deepEqual(ids(documentActions(LAB, "failed", REVIEWER, {})), ["retry", "move", "labels", "delete"]);
  // While reviewing a new run would discard the reviews.
  assert.ok(!ids(documentActions(LAB, "needs_review", REVIEWER, { ...state, reviewing: true })).includes("reprocess"));
  // Reprocess waits for the record: its question counts the reviews it discards.
  assert.equal(documentActions(LAB, "ready", REVIEWER, {}).find((a) => a.id === "reprocess").disabled, true);
  const audit = documentActions(LAB, "checks_passed", REVIEWER, { ...state, auditing: true, auditLeft: 2 }).find((a) => a.id === "audit");
  assert.equal(audit.disabled, true);
  const open = { ...state, auditing: true, auditLeft: 0 };
  assert.equal(documentActions(LAB, "needs_review", REVIEWER, open).find((a) => a.id === "audit").disabled, false);
  assert.ok(!ids(documentActions({ ...LAB, domain: "other" }, "checks_passed", REVIEWER, open)).includes("audit"));
  assert.deepEqual(documentActions(LAB, "ready", ADMIN, state).map((a) => a.id), ["print"]);
});

test("a document being read can be stopped, and a stopped one processed", async () => {
  const { STOP_QUESTION } = await import("./documentPage.js");
  assert.equal(documentActions(LAB, "generating", REVIEWER, { stopping: true }).find((a) => a.id === "stop").disabled, true);
  assert.ok(ids(documentActions(LAB, "stopped", REVIEWER, {})).includes("process"));
  assert.ok(!ids(documentActions(LAB, "stopped", REVIEWER, {})).includes("stop"));
  // Only someone who may process a document may stop it.
  assert.deepEqual(ids(documentActions(LAB, "generating", ADMIN, {})), []);
  assert.deepEqual(ids(documentActions(LAB, "stopped", ADMIN, {})), []);
  assert.match(STOP_QUESTION, /keeps its upload/);
  // Its tabs are those of a document not read: no values or page.
  assert.deepEqual(ids(documentTabs(LAB, "stopped", REVIEWER)), ["decisions", "trace", "chat"]);
});

test("the pill's status and where a deleted document's page goes", async () => {
  const { afterDelete, pillStatus } = await import("./documentPage.js");
  assert.equal(pillStatus("generating"), "processing");
  assert.equal(pillStatus("ready"), "verified");
  assert.equal(pillStatus("needs_review"), "needs_review");
  assert.equal(afterDelete(LAB), "/folders/f1");
  assert.equal(afterDelete({}), "/documents");
});
