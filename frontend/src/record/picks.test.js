// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { MAX_SELECTION } from "./chat.js";
import { deleteOutcome, deleteQuestion, processingPicked, selectAll, selectAllState, stopOutcome, stopQuestion } from "./picks.js";

const rows = (n, from = 0) => Array.from({ length: n }, (_, i) => ({ document_id: `d${from + i}` }));

test("Select all picks every row shown, and pressed again unpicks them all", () => {
  const shown = rows(3);
  assert.deepEqual(selectAll([], shown), ["d0", "d1", "d2"]);
  assert.deepEqual(selectAllState(["d0", "d1", "d2"], shown), { checked: true, indeterminate: false, disabled: false, label: "Unpick all" });
  assert.deepEqual(selectAll(["d0", "d1", "d2"], shown), []);
});

test("Some rows picked: the box is indeterminate, and pressing it unpicks them", () => {
  const shown = rows(3);
  assert.deepEqual(selectAllState(["d1"], shown), { checked: false, indeterminate: true, disabled: false, label: "Select all" });
  assert.deepEqual(selectAll(["d1"], shown), []);
  // A pick no longer shown (the filter changed) keeps it indeterminate.
  assert.equal(selectAllState(["d0", "d1", "d2", "x"], shown).indeterminate, true);
  assert.equal(selectAllState(["x"], shown).checked, false);
});

test("Select all picks only the rows shown, never older pages", () => {
  const loaded = rows(50);
  assert.equal(selectAll([], loaded).length, 50);
});

test("More rows shown than may be picked: the box is off and says why", () => {
  const shown = rows(MAX_SELECTION + 1);
  const state = selectAllState([], shown);
  assert.equal(state.disabled, true);
  assert.equal(state.checked, false);
  assert.match(state.label, /more than 200 rows shown/);
  assert.deepEqual(selectAll(["d3"], shown), ["d3"]);
  assert.equal(selectAll([], rows(MAX_SELECTION)).length, MAX_SELECTION);
});

test("No rows shown: nothing to select", () => {
  assert.equal(selectAllState([], []).disabled, true);
  assert.equal(selectAllState([], null).disabled, true);
  assert.deepEqual(selectAll([], []), []);
});

test("The delete's confirmation names the count", () => {
  assert.equal(deleteQuestion(1), "Delete 1 document? It is hidden everywhere, and kept with its pages for the audit.");
  assert.equal(deleteQuestion(5), "Delete 5 documents? They are hidden everywhere, and kept with their pages for the audit.");
});

test("The delete's outcome says how many were deleted and how many were already gone", () => {
  assert.deepEqual(deleteOutcome({ deleted: 3 }), { text: "3 documents deleted.", tone: "success" });
  assert.deepEqual(deleteOutcome({ deleted: 1 }), { text: "1 document deleted.", tone: "success" });
  assert.deepEqual(deleteOutcome({ deleted: 3, not_found: 2 }), { text: "3 documents deleted; 2 were already gone.", tone: "info" });
  assert.deepEqual(deleteOutcome({ not_found: 1 }), { text: "0 documents deleted; 1 was already gone.", tone: "danger" });
});

test("Stop processing acts on the picked rows still being read", () => {
  const shown = [
    { document_id: "a", status: "processing" },
    { document_id: "b", status: "checks_passed" },
    { document_id: "c", status: "not_started" },
    { document_id: "d", status: "stopped" },
  ];
  assert.deepEqual(processingPicked(["a", "b", "c", "d"], shown), ["a", "c"]);
  assert.deepEqual(processingPicked(["b", "d"], shown), []);
  assert.deepEqual(processingPicked(["a", "x"], shown), ["a"]);
});

test("The stop's confirmation names how many will stop, of how many picked", () => {
  assert.equal(
    stopQuestion(3, 5),
    "Stop processing 3 of the 5 picked documents? They keep their uploads; process them later from each document's page."
  );
  assert.equal(stopQuestion(2, 2), "Stop processing 2 documents? They keep their uploads; process them later from each document's page.");
  assert.equal(stopQuestion(1, 1), "Stop processing 1 document? It keeps its upload; process it later from its page.");
  assert.match(stopQuestion(1, 4), /^Stop processing 1 of the 4 picked documents\? It keeps its upload/);
});

test("The stop's outcome says what happened to each", () => {
  assert.deepEqual(stopOutcome({ stopped: 2, stopping: 1 }), { text: "2 documents stopped; 1 stopping within seconds.", tone: "success" });
  assert.deepEqual(stopOutcome({ not_running: 2, not_found: 1 }), { text: "2 had already finished; 1 was gone.", tone: "info" });
  assert.deepEqual(stopOutcome({}), { text: "Nothing was stopped.", tone: "info" });
});
