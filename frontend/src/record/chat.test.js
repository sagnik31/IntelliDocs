// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { ApiError } from "../api/request.js";
import {
  OUTCOMES,
  askAboutLabel,
  togglePick,
  chatWords,
  answerParts,
  chipLabel,
  chipLink,
  chipNotes,
  conversationLabel,
  isOpen,
  leftOutNote,
  reviewLabel,
  patchTurn,
  pollFailure,
  withAskedTurn,
} from "./chat.js";

const DOC = "11111111-2222-4333-8444-555555555555";
const OTHER = "99999999-2222-4333-8444-555555555555";
const CITE = `document:${DOC}#p1:4`;
const CHIP = {
  cite: CITE,
  document_id: DOC,
  page: 1,
  first_line: 4,
  last_line: 4,
  text_layer: false,
  item_id: "obs-1",
  review: "awaiting",
  document: "lab report, 12 Oct 2026",
  other_document: false,
};

test("an answer becomes text and chips, the citation's brackets with it", () => {
  const parts = answerParts(`Haemoglobin was 10.4 g/dL (${CITE}).`, [CHIP]);
  assert.equal(parts.length, 3);
  assert.deepEqual(parts[0], { text: "Haemoglobin was 10.4 g/dL " });
  assert.equal(parts[1].chip.cite, CITE);
  assert.deepEqual(parts[2], { text: "." });
});

test("an answer is never markup: tags and links stay text", () => {
  const parts = answerParts(`<img src=x onerror=alert(1)> [x](http://evil) (${CITE})`, [CHIP]);
  assert.equal(parts[0].text.includes("<img"), true);
  assert.equal(parts.filter((p) => p.chip).length, 1);
});

test("a citation with no chip is left out, not shown raw", () => {
  const parts = answerParts(`10.4 (document:${OTHER}#p1:4)`, [CHIP]);
  assert.deepEqual(parts, [{ text: "10.4 " }]);
});

test("a chip says what changed since the answer", () => {
  const [, { chip }] = answerParts(`x (${CITE})`, [CHIP], { correctedSince: [CITE] });
  assert.deepEqual(chipNotes(chip), ["awaiting review", "corrected since this answer"]);
  const [, { chip: gone }] = answerParts(`x (${CITE})`, [CHIP], { deletedSince: [CITE] });
  assert.equal(chipLink(gone), null);
});

test("another document's chip is labelled with its type and date", () => {
  const notes = chipNotes({ ...CHIP, review: "corrected" }, OTHER);
  assert.deepEqual(notes, ["From another document: lab report, 12 Oct 2026", "corrected by a clinician"]);
});

test("whether a chip is from another document depends on the page it is shown on", () => {
  // The stored flag was set for the page the question was asked on; a
  // conversation reopened elsewhere must not trust it.
  const stale = { ...CHIP, other_document: false };
  assert.deepEqual(chipNotes(stale, DOC), ["awaiting review"]);
  assert.deepEqual(chipNotes(stale, OTHER), ["From another document: lab report, 12 Oct 2026", "awaiting review"]);
  assert.deepEqual(chipNotes({ ...CHIP, other_document: true }, null), ["awaiting review"]);
});

test("a chip's label and link point at the cited lines", () => {
  assert.equal(chipLabel(CHIP), "p. 1, line 4");
  assert.equal(chipLabel({ ...CHIP, last_line: 6 }), "p. 1, lines 4-6");
  assert.equal(chipLink(CHIP), `/documents/${DOC}?page=1&lines=4`);
  assert.equal(chipLink({ ...CHIP, text_layer: true }), null);
  assert.equal(chipLink({ ...CHIP, document_id: "../x" }), null);
});

test("every outcome but an answer has its fixed sentence", () => {
  for (const s of ["abstained", "refused", "unavailable", "timed_out", "failed", "cancelled", "lost"]) {
    assert.ok(OUTCOMES[s], s);
  }
  assert.equal(isOpen({ status: "running" }), true);
  assert.equal(isOpen({ status: "answered" }), false);
});

test("the notes and labels code adds", () => {
  assert.equal(leftOutNote(0), null);
  assert.match(leftOutNote(2), /^2 of the patient's documents are/);
  assert.equal(
    conversationLabel({ updated_at: "2026-12-04T10:00:00Z", questions: 1, document_id: DOC }),
    "4 Dec 2026 · 1 question · opened on a document"
  );
});

test("a late answer patches only the turn of the conversation still shown", () => {
  const conv = { id: "c1", turns: [{ id: "t1", status: "running" }, { id: "t2", status: "answered" }] };
  assert.equal(patchTurn(null, "c1", "t1", { cancel_requested: true }), null);
  assert.equal(patchTurn(conv, "c2", "t1", { cancel_requested: true }), conv);
  assert.equal(patchTurn(conv, "c1", "t9", { cancel_requested: true }), conv);
  const next = patchTurn(conv, "c1", "t1", { cancel_requested: true });
  assert.notEqual(next, conv);
  assert.deepEqual(next.turns[0], { id: "t1", status: "running", cancel_requested: true });
  assert.equal(next.turns[1], conv.turns[1]);
});

test("an asked question's answer goes only to the conversation it was sent from", () => {
  const turn = { id: "t9", status: "queued" };
  const a = { id: "A", turns: [{ id: "t1", status: "answered" }] };
  const b = { id: "B", turns: [] };
  const appended = withAskedTurn(a, "A", { conversation_id: "A" }, turn);
  assert.deepEqual(appended.turns, [a.turns[0], turn]);
  assert.deepEqual(withAskedTurn(null, null, { conversation_id: "N" }, turn), { id: "N", turns: [turn] });
  // The person moved on while the question was sent.
  assert.equal(withAskedTurn(b, "A", { conversation_id: "A" }, turn), b);
  assert.equal(withAskedTurn(b, null, { conversation_id: "N" }, turn), b);
  assert.equal(withAskedTurn(null, "A", { conversation_id: "A" }, turn), null);
});

test("a poll that fails for good says whether the question is gone or lost", () => {
  assert.equal(pollFailure(new ApiError(404, "not found")), "gone");
  assert.equal(pollFailure(new ApiError(403, "forbidden")), "lost");
  assert.equal(pollFailure(new ApiError(503, "unavailable")), "retry");
  assert.equal(pollFailure(new TypeError("Failed to fetch")), "retry");
  assert.equal(isOpen({ status: "lost" }), false);
  assert.match(OUTCOMES.lost, /^Lost track of this question\./);
});

test("a folder's panel speaks of its invoices, with the finance pack's refusal", () => {
  const folder = chatWords({ folderId: "v1", domain: "finance" });
  assert.match(folder.open, /vendor's invoices/);
  assert.equal(folder.refused, "I only report what the invoices say, and can't give tax, legal or financial advice.");
  assert.doesNotMatch(folder.footer, /medical/);
  const patient = chatWords({ folderId: "p1", domain: "medical" });
  assert.equal(patient.refused, OUTCOMES.refused);
  assert.equal(patient.footer, "Answers quote the records; they are not medical advice.");
});

test("a folder's chips and notes say reviewer and invoices, a patient's keep theirs", () => {
  const folder = chatWords({ folderId: "v1", domain: "finance" });
  const patient = chatWords({ folderId: "p1", domain: "medical" });
  for (const state of ["corrected", "confirmed", "signed_off", "awaiting", "unread"]) {
    assert.doesNotMatch(reviewLabel(state, folder), /clinician|patient/, state);
  }
  assert.equal(reviewLabel("signed_off", folder), "signed off by a reviewer");
  assert.equal(reviewLabel("signed_off", patient), "signed off by a clinician");
  assert.equal(reviewLabel("nonsense", folder), "read by no person");
  assert.deepEqual(chipNotes({ ...CHIP, review: "corrected" }, null, folder), ["corrected by a reviewer"]);
  assert.equal(leftOutNote(1, folder), "1 of the folder's invoices is still being read or failed, and wasn't searched.");
  assert.equal(leftOutNote(2, patient), leftOutNote(2));
});

test("a folder takes its pack's words, and a custom folder or a selection the mixed ones", () => {
  assert.match(chatWords({ folderId: "f", domain: "medical" }).open, /patient's records/);
  assert.match(chatWords({ folderId: "f", domain: "finance" }).open, /vendor's invoices/);
  assert.equal(chatWords({ folderId: "f", domain: null }).open, "Ask about these documents");
  assert.equal(chatWords({ documentIds: [DOC] }).open, "Ask about these documents");
  assert.match(chatWords({ documentIds: [DOC] }).refused, /medical, tax, legal or financial advice/);
});

test("over several patients or vendors a chip names whose value it is", () => {
  const words = chatWords({ documentIds: [DOC] });
  assert.deepEqual(chipNotes({ ...CHIP, entity: "Asha Rao" }, null, words), ["Asha Rao", "awaiting review"]);
  assert.deepEqual(chipNotes(CHIP, null, words), ["awaiting review"]);
  assert.match(leftOutNote(2, words), /^2 of these documents are still being read, failed, or are not ones the assistant reads/);
  assert.match(leftOutNote(1, words), /^1 of these documents is/);
});

test("documents picked to ask about together", () => {
  assert.equal(askAboutLabel(1), "Ask about 1 document");
  assert.equal(askAboutLabel(3), "Ask about 3 documents");
  assert.match(askAboutLabel(201), /at most 200/);
  assert.deepEqual(togglePick(["a"], "b", true), ["a", "b"]);
  assert.deepEqual(togglePick(["a", "b"], "b", true), ["a", "b"]);
  assert.deepEqual(togglePick(["a", "b"], "a", false), ["b"]);
});
