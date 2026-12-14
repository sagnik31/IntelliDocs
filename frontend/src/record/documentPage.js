// src/record/documentPage.js
//
// Which tabs and actions a document's page shows, by its status, its
// domain, where it was uploaded and what the person may do. The page
// renders what this says; the API checks every action again. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import { PERM, can } from "../auth/permissions.js";
import { canMove } from "./folders.js";
import { valueListShown } from "./cases.js";

const PROCESSED = new Set(["ready", "needs_review", "checks_passed"]);

// The page's status words ("checking", "generating", "failed", or a
// processed one) as a list entry's: what canMove and the rest read.
function entryOf(doc, status) {
  return { ...doc, status: status === "generating" || status === "checking" ? "processing" : status };
}

// The tabs, in order: the record (its values beside the original), the
// page built by code, the decision trail (a document uploaded to the
// organisation), the run's trace, and questions about it.
export function documentTabs(doc, status, user) {
  const tabs = [];
  if (PROCESSED.has(status)) tabs.push({ id: "record", label: valueListShown(doc) ? "Values" : "Pages" });
  if (PROCESSED.has(status)) tabs.push({ id: "page", label: "Page" });
  if (doc) tabs.push({ id: "decisions", label: "Decisions" });
  if (status !== "checking") tabs.push({ id: "trace", label: "Trace" });
  if (doc && chatOwnerOf(doc) && can(user, PERM.documentRead)) tabs.push({ id: "chat", label: "Ask" });
  return tabs;
}

// The tab to show: the one asked for when it is offered, else the first.
export function shownTab(tabs, asked) {
  return tabs.some((t) => t.id === asked) ? asked : tabs[0]?.id || "";
}

// Who a document's questions are about: the patient's or vendor's
// folder it is filed in (which takes their words), or no one yet.
export function chatOwnerOf(doc) {
  if (!doc) return null;
  if (doc.folder && doc.folder.kind === "entity") return { folderId: doc.folder.id, domain: doc.folder.domain };
  return null;
}

// The actions menu's items, by id, in order. `state` holds what the page
// knows: { record, recordError, noRecord, reviewing, auditing, auditLeft,
// busy, desktop }.
export function documentActions(doc, status, user, state = {}) {
  if (!doc) return [];
  const entry = entryOf(doc, status);
  const out = [];
  const recordKnown = Boolean(state.record || state.recordError || state.noRecord);
  if (can(user, PERM.documentReprocess) && PROCESSED.has(status) && !state.reviewing) {
    out.push({ id: "reprocess", label: "Reprocess…", disabled: state.busy || !recordKnown });
  }
  if (can(user, PERM.documentReprocess) && status === "failed") out.push({ id: "retry", label: "Try again" });
  // A document waiting or being read can be stopped, and a stopped one
  // processed when the person chooses (docs/adr/0006-durable-traceable-runs.md).
  if (can(user, PERM.documentReprocess) && status === "generating") {
    out.push({ id: "stop", label: "Stop processing…", disabled: state.stopping });
  }
  if (can(user, PERM.documentReprocess) && status === "stopped") out.push({ id: "process", label: "Process" });
  if (can(user, PERM.folderWrite) && canMove(entry)) out.push({ id: "move", label: "Move to another folder…" });
  if (can(user, PERM.folderWrite) && doc.domain) out.push({ id: "labels", label: "Add to custom folders…" });
  if (PROCESSED.has(status) && state.record) out.push({ id: "print", label: "Print" });
  if (state.auditing && valueListShown(doc) && ["needs_review", "checks_passed"].includes(status) && can(user, PERM.reviewWrite)) {
    out.push({ id: "audit", label: "Finish the audit sample", disabled: state.busy || (state.auditLeft ?? 0) > 0 });
  }
  if (can(user, PERM.documentDelete)) out.push({ id: "delete", label: "Delete…", danger: true, disabled: state.busy });
  return out;
}

// The question a person confirms before stopping a document's processing.
export const STOP_QUESTION =
  "Stop processing this document? It keeps its upload, and you can process it later from this page.";

// The status pill's status for the page's: a run under way is
// "processing", a signed-off document "verified".
export function pillStatus(status) {
  if (status === "generating" || status === "checking") return "processing";
  if (status === "ready") return "verified";
  return status;
}

// Where the page goes after its document is deleted: its folder, or the
// documents list.
export function afterDelete(doc) {
  return doc?.folder ? `/folders/${encodeURIComponent(doc.folder.id)}` : "/documents";
}
