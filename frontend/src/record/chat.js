// The chat panel's plain logic: an answer split into text and the chips
// code built for its citations, the fixed sentences of every other
// outcome, and the notes code adds. Answers are shown as plain text with
// these chips, never as Markdown, HTML, links or images, so text a
// document plants for the model can't make the window fetch anything.
// See docs/adr/0017-questions-on-a-patients-records.md.
import { isTransient } from "../api/request.js";
import { citeLink } from "./recordView.js";

export const FOOTER = "Answers quote the records; they are not medical advice.";
export const CHECKED =
  "Each answer is checked by code before it is shown: every value links to the lines it was read from.";

// What the person sees for each outcome that isn't an answer.
export const OUTCOMES = {
  abstained: "The records hold no answer.",
  refused: "I only report what the records say, and can't advise on diagnosis or treatment.",
  unavailable: "The assistant is unavailable right now.",
  timed_out: "Couldn't answer in time.",
  failed: "Couldn't give a checked answer.",
  cancelled: "Cancelled.",
  // Set by the panel, never by the server: a poll failed for good.
  lost: "Lost track of this question. Open the conversation again to see whether it was answered.",
};

// What a cited value's review state says, by who reviews it: a clinician
// for a patient's records, a reviewer for a folder's invoices.
function reviewWords(who) {
  return {
    corrected: `corrected by ${who}`,
    confirmed: `confirmed by ${who}`,
    awaiting: "awaiting review",
    signed_off: `signed off by ${who}`,
    unread: "read by no person",
  };
}

// The panel's words for what it is asked about: a patient's records, or a
// folder of invoices (a case of the finance pack). The refusal is the
// pack's fixed sentence (scripts/src/domains/finance/chat.py), shown for
// a question code refused. Medical screens keep the clinical words; an
// invoice's say "reviewer". See docs/adr/0018-domain-packs.md.
const WORDS = {
  patient: {
    open: "Ask about this patient's records",
    placeholder: "Ask about this patient's records",
    onDocument: "Ask about this document or the patient's other records",
    footer: FOOTER,
    refused: OUTCOMES.refused,
    review: reviewWords("a clinician"),
    documents: "of the patient's documents",
  },
  folder: {
    open: "Ask about this folder's invoices",
    placeholder: "Ask about this folder's invoices",
    onDocument: "Ask about this invoice or the folder's other invoices",
    footer: "Answers quote the invoices; they are not tax, legal or financial advice.",
    refused: "I only report what the invoices say, and can't give tax, legal or financial advice.",
    review: reviewWords("a reviewer"),
    documents: "of the folder's invoices",
  },
  // A folder of several patients or vendors, or of both packs, and
  // documents picked by hand: every value names its patient or vendor.
  mixed: {
    open: "Ask about these documents",
    placeholder: "Ask about these documents",
    onDocument: "Ask about this document or the others here",
    footer: "Answers quote the documents; they are not medical, tax, legal or financial advice.",
    refused: "I only report what the documents say, and can't give medical, tax, legal or financial advice.",
    review: reviewWords("a person"),
    documents: "of these documents",
    notRead: true,
  },
};

// owner is { patientId }, { caseId }, { folderId, domain } or
// { documentIds }. A patient's folder takes the patient's words and a
// vendor's the invoices'; a custom folder and a selection may hold both.
export function chatWords(owner) {
  if (owner?.folderId) {
    if (owner.domain === "medical") return { ...WORDS.patient, open: "Ask about this patient's records" };
    if (owner.domain === "finance") return { ...WORDS.folder, open: "Ask about this vendor's invoices", placeholder: "Ask about this vendor's invoices" };
    return WORDS.mixed;
  }
  if (owner?.documentIds) return WORDS.mixed;
  return owner?.caseId ? WORDS.folder : WORDS.patient;
}

// A review state in the panel's words (chatWords; a patient's by default).
export function reviewLabel(state, words = WORDS.patient) {
  return words.review[state] ?? words.review.unread;
}

// What to do when polling a question fails: "retry" a transient failure,
// treat the conversation as "gone" on a 404 (deleted, say in another tab),
// and mark the question "lost" on any other refusal, so the panel stops
// waiting and Ask is released.
export function pollFailure(err) {
  if (isTransient(err)) return "retry";
  return err.status === 404 ? "gone" : "lost";
}

export function isOpen(turn) {
  return turn.status === "queued" || turn.status === "running";
}

// One turn merged with patch, for an answer that arrives after an await:
// conv as it is when the panel was cleared, shows another conversation, or
// no longer has the turn.
export function patchTurn(conv, convId, turnId, patch) {
  if (!conv || conv.id !== convId || !conv.turns.some((t) => t.id === turnId)) return conv;
  return { ...conv, turns: conv.turns.map((t) => (t.id === turnId ? { ...t, ...patch } : t)) };
}

// The panel after a question's answer: the turn appended to the
// conversation it was sent into, or a new conversation if it was sent as
// one. If the person opened or started another conversation meanwhile
// (conv's id is no longer sentConvId), conv is left as it is.
export function withAskedTurn(conv, sentConvId, res, turn) {
  if ((conv?.id ?? null) !== sentConvId) return conv;
  if (conv && conv.id === res.conversation_id) return { ...conv, turns: [...conv.turns, turn] };
  return { id: res.conversation_id, turns: [turn] };
}

// The same citation form the tools use; the chips are matched by it.
const CITATION =
  /(?:patient|document):[0-9a-fA-F-]{36}(?:#(?:text-layer:)?p\d+:\d+(?:-\d+)?)?/g;

// The answer as parts: { text } and { chip } in order. A citation's
// surrounding brackets go with it; a citation no chip was built for stays
// out (the check let none through, so it can only be a stored oddity).
export function answerParts(answer, citations = [], { correctedSince = [], deletedSince = [] } = {}) {
  const byCite = new Map(citations.map((c) => [c.cite, c]));
  const corrected = new Set(correctedSince);
  const deleted = new Set(deletedSince);
  const parts = [];
  let at = 0;
  const pushText = (text) => {
    if (!text) return;
    const last = parts[parts.length - 1];
    if (last && "text" in last) last.text += text;
    else parts.push({ text });
  };
  for (const m of answer.matchAll(CITATION)) {
    let start = m.index;
    let end = start + m[0].length;
    if (answer[start - 1] === "(" && answer[end] === ")") {
      start -= 1;
      end += 1;
    }
    pushText(answer.slice(at, start).replace(/\s+$/, start > at ? " " : ""));
    const chip = byCite.get(m[0]);
    if (chip) {
      parts.push({
        chip: {
          ...chip,
          correctedSince: corrected.has(chip.cite),
          deletedSince: deleted.has(chip.cite),
        },
      });
    }
    at = end;
  }
  pushText(answer.slice(at));
  return parts.map((p) => ("text" in p ? { text: p.text.replace(/ +([.,;:])/g, "$1") } : p));
}

// "p. 2, line 7" or "p. 2, lines 7-9"; "text layer" for the PDF's own text.
export function chipLabel(chip) {
  if (!chip.page) return chip.document;
  const lines = chip.first_line === chip.last_line ? `line ${chip.first_line}` : `lines ${chip.first_line}-${chip.last_line}`;
  return `${chip.text_layer ? "text layer, " : ""}p. ${chip.page}, ${lines}`;
}

// The words beside a chip: where it is from, its review state, and what
// changed since the answer. "From another document" is relative to the
// document page the answer is shown on (openDocumentId; null on the patient
// page), not the one it was asked on, so a conversation reopened on another
// document's page still marks values that aren't this document's. Another
// document's value is never read as this one's.
// See docs/adr/0017-questions-on-a-patients-records.md.
export function chipNotes(chip, openDocumentId = null, words = WORDS.patient) {
  const notes = [];
  // Over several patients or vendors, each value says whose it is.
  if (chip.entity) notes.push(chip.entity);
  if (openDocumentId != null && chip.document_id !== openDocumentId) {
    notes.push(`From another document: ${chip.document}`);
  }
  notes.push(reviewLabel(chip.review, words));
  if (chip.correctedSince) notes.push("corrected since this answer");
  if (chip.deletedSince) notes.push("document deleted since this answer");
  return notes;
}

// Where a chip leads: the cited lines on the document page, or nowhere for
// the text layer or a deleted document.
export function chipLink(chip) {
  if (chip.text_layer || chip.deletedSince || !chip.page) return null;
  const lines = chip.first_line === chip.last_line ? `${chip.first_line}` : `${chip.first_line}-${chip.last_line}`;
  return citeLink({ documentId: chip.document_id, page: String(chip.page), lines });
}

export function leftOutNote(n, words = WORDS.patient) {
  if (!n) return null;
  if (words.notRead) {
    return n === 1
      ? `1 ${words.documents} is still being read, failed, or is not one the assistant reads, and wasn't searched.`
      : `${n} ${words.documents} are still being read, failed, or are not ones the assistant reads, and weren't searched.`;
  }
  return n === 1
    ? `1 ${words.documents} is still being read or failed, and wasn't searched.`
    : `${n} ${words.documents} are still being read or failed, and weren't searched.`;
}

// The most documents one question can be asked over (the API's limit).
export const MAX_SELECTION = 200;

// The button for documents picked on the Documents page, or why it can't
// be pressed.
export function askAboutLabel(n) {
  if (n > MAX_SELECTION) return `Pick at most ${MAX_SELECTION} documents to ask about`;
  return n === 1 ? "Ask about 1 document" : `Ask about ${n} documents`;
}

// The picked ids with id added or taken away, in the order picked.
export function togglePick(picked, id, on) {
  if (on) return picked.includes(id) ? picked : [...picked, id];
  return picked.filter((x) => x !== id);
}

// "4 Dec 2026 · 3 questions · opened on a document"
export function conversationLabel(conv) {
  const d = new Date(conv.updated_at);
  const when = Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
  const count = conv.questions === 1 ? "1 question" : `${conv.questions} questions`;
  return [when, count, conv.document_id ? "opened on a document" : null].filter(Boolean).join(" · ");
}
