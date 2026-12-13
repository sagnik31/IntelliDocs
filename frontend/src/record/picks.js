// src/record/picks.js
//
// Picking rows of the documents list to act on together: the Select all
// box, and the questions and messages of the picked-rows bar's actions.
// Select all picks the rows shown (loaded and matching the filters), never
// older pages not loaded. See docs/adr/0015-patient-records-on-the-desktop.md.
import { MAX_SELECTION } from "./chat.js";

// The Select all box's state for the rows shown: checked when every row
// shown is picked, indeterminate when only some picked rows are shown or
// only some shown rows are picked, and off with why when there are more
// rows shown than may be picked at once.
export function selectAllState(picked, entries) {
  const shown = (entries || []).map((e) => e.document_id);
  if (shown.length === 0) return { checked: false, indeterminate: false, disabled: true, label: "Select all" };
  if (shown.length > MAX_SELECTION) {
    return {
      checked: false,
      indeterminate: picked.length > 0,
      disabled: true,
      label: `Select all: more than ${MAX_SELECTION} rows shown; narrow the filters`,
    };
  }
  const pickedShown = shown.filter((id) => picked.includes(id)).length;
  const all = pickedShown === shown.length && picked.length === shown.length;
  return {
    checked: all,
    indeterminate: !all && picked.length > 0,
    disabled: false,
    label: all ? "Unpick all" : "Select all",
  };
}

// The picks after the Select all box is pressed: every row shown when it
// wasn't checked, none when it was.
export function selectAll(picked, entries) {
  const state = selectAllState(picked, entries);
  if (state.disabled) return picked;
  if (state.checked || state.indeterminate) return [];
  return (entries || []).map((e) => e.document_id);
}

function documents(n) {
  return n === 1 ? "1 document" : `${n} documents`;
}

// The one confirmation before the picked documents are deleted.
export function deleteQuestion(n) {
  return n === 1
    ? "Delete 1 document? It is hidden everywhere, and kept with its pages for the audit."
    : `Delete ${n} documents? They are hidden everywhere, and kept with their pages for the audit.`;
}

// What the bulk delete did, from its counts: { text, tone } for a toast.
export function deleteOutcome(counts = {}) {
  const deleted = counts.deleted || 0;
  const gone = counts.not_found || 0;
  if (gone === 0) return { text: `${documents(deleted)} deleted.`, tone: "success" };
  const already = gone === 1 ? "1 was already gone" : `${gone} were already gone`;
  return { text: `${documents(deleted)} deleted; ${already}.`, tone: deleted > 0 ? "info" : "danger" };
}
