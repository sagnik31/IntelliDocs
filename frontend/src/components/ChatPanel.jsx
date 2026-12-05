// src/components/ChatPanel.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import {
  askChat,
  cancelChatTurn,
  deleteChat,
  fetchChat,
  fetchChats,
  pollChatTurn,
} from "../api/client.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";
import {
  EXPERIMENTAL,
  FOOTER,
  OUTCOMES,
  answerParts,
  chipLabel,
  chipLink,
  chipNotes,
  conversationLabel,
  isOpen,
  leftOutNote,
  patchTurn,
  pollFailure,
  withAskedTurn,
} from "../record/chat.js";

const MAX_QUESTION = 1000;
const POLL_MS = 2000;

// Questions about a patient's records, answered from the records with a
// citation for every value, or not at all. On a document page the open
// document is searched first. Answers are plain text and code-built chips.
// See docs/adr/0017-questions-on-a-patients-records.md.
function ChatPanel({ patientId, documentId = null }) {
  const [open, setOpen] = useState(false);
  const [conversations, setConversations] = useState(null);
  const [conv, setConv] = useState(null); // { id, turns }
  const [question, setQuestion] = useState("");
  const [error, setError] = useState(null);
  const [sending, setSending] = useState(false);
  // Bumped on every change of what the panel shows, so an answer that
  // arrives after the person moved on doesn't take the panel over.
  const selection = useRef(0);

  function showConversation(next) {
    selection.current += 1;
    setConv(next);
  }

  const loadList = useCallback(async () => {
    try {
      setConversations(await fetchChats(patientId));
    } catch (err) {
      setError(err);
    }
  }, [patientId]);

  useEffect(() => {
    if (open && conversations === null) loadList();
  }, [open, conversations, loadList]);

  const pending = conv?.turns.find(isOpen) ?? null;

  // Poll the open question until it ends; the first finished read is the
  // answer's delivery.
  useEffect(() => {
    if (!conv || !pending) return;
    const convId = conv.id;
    const turnId = pending.id;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const turn = await pollChatTurn(convId, turnId);
        if (cancelled) return;
        setConv((c) => patchTurn(c, convId, turn.id, turn));
        if (!isOpen(turn)) loadList();
      } catch (err) {
        if (cancelled) return;
        const failure = pollFailure(err);
        if (failure === "retry") {
          setConv((c) => (c ? { ...c, turns: [...c.turns] } : c)); // try again
          return;
        }
        setError(err);
        if (failure === "gone") {
          setConv((c) => (c && c.id === convId ? null : c));
          loadList();
        } else {
          setConv((c) => patchTurn(c, convId, turnId, { status: "lost" }));
        }
      }
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [conv, pending, loadList]);

  async function openConversation(id) {
    setError(null);
    const mine = ++selection.current;
    try {
      const data = await fetchChat(id);
      if (selection.current !== mine) return;
      setConv({ id: data.id, turns: data.turns });
    } catch (err) {
      setError(err);
    }
  }

  async function handleAsk(e) {
    e.preventDefault();
    const text = question.trim();
    if (!text || sending || pending) return;
    setSending(true);
    setError(null);
    const sentConvId = conv?.id ?? null;
    const mine = ++selection.current;
    try {
      const res = await askChat(patientId, {
        question: text,
        documentId: documentId ?? undefined,
        conversationId: sentConvId ?? undefined,
      });
      const turn = {
        id: res.turn_id,
        question: text,
        status: "queued",
        progress: null,
        citations: [],
        corrected_since: [],
        deleted_since: [],
      };
      setConv((c) => withAskedTurn(c, sentConvId, res, turn));
      if (selection.current === mine) setQuestion("");
      loadList();
    } catch (err) {
      setError(err);
    } finally {
      setSending(false);
    }
  }

  async function handleCancel() {
    if (!conv || !pending) return;
    const convId = conv.id;
    const turnId = pending.id;
    try {
      await cancelChatTurn(convId, turnId);
      setConv((c) => patchTurn(c, convId, turnId, { cancel_requested: true }));
    } catch (err) {
      setError(err);
    }
  }

  async function handleDelete(id) {
    if (!window.confirm("Delete this conversation? It is hidden from you and kept for the audit.")) return;
    try {
      await deleteChat(id);
      if (conv?.id === id) showConversation(null);
      loadList();
    } catch (err) {
      setError(err);
    }
  }

  if (!open) {
    return (
      <div className="mt-8 pt-6 border-t">
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="w-full px-4 py-2 border border-indigo-300 text-indigo-700 rounded-md font-medium hover:bg-indigo-50"
        >
          Ask about this patient&apos;s records <ExperimentalTag />
        </button>
      </div>
    );
  }

  return (
    <section className="mt-8 pt-6 border-t" aria-label="Questions about the records">
      <div className="flex items-center justify-between mb-2">
        <h2 className="text-lg font-semibold text-gray-800">
          Ask about the records <ExperimentalTag />
        </h2>
        <button type="button" onClick={() => setOpen(false)} className="text-sm text-gray-500 hover:underline">
          Close
        </button>
      </div>
      <p className="text-xs text-gray-500 mb-3">{EXPERIMENTAL}</p>

      <ApiErrorNotice error={error} />

      {conversations && conversations.length > 0 && (
        <details className="mb-3 text-sm">
          <summary className="cursor-pointer text-gray-700">Earlier conversations</summary>
          <ul className="mt-2 space-y-1">
            {conversations.map((c) => (
              <li key={c.id} className="flex items-center justify-between gap-2">
                <button type="button" onClick={() => openConversation(c.id)} className="text-blue-600 hover:underline text-left">
                  {conversationLabel(c)}
                </button>
                <button type="button" onClick={() => handleDelete(c.id)} className="text-xs text-red-600 hover:underline">
                  Delete
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}

      {conv && (
        <div className="mb-3">
          <button type="button" onClick={() => showConversation(null)} className="text-xs text-gray-500 hover:underline mb-2">
            Start a new conversation
          </button>
          <ol className="space-y-4">
            {conv.turns.map((t) => (
              <Turn key={t.id} turn={t} documentId={documentId} onCancel={handleCancel} />
            ))}
          </ol>
        </div>
      )}

      <form onSubmit={handleAsk} className="space-y-2">
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value.slice(0, MAX_QUESTION))}
          rows={2}
          placeholder={documentId ? "Ask about this document or the patient's other records" : "Ask about this patient's records"}
          className="w-full border rounded-md px-3 py-2 text-sm"
          disabled={Boolean(pending)}
        />
        <div className="flex items-center justify-between">
          <span className="text-xs text-gray-500">{FOOTER}</span>
          <button
            type="submit"
            disabled={!question.trim() || sending || Boolean(pending)}
            className="px-4 py-1.5 bg-indigo-600 text-white rounded-md text-sm font-medium disabled:opacity-50"
          >
            Ask
          </button>
        </div>
      </form>
    </section>
  );
}

function ExperimentalTag() {
  return (
    <span className="ml-1 align-middle text-xs font-medium uppercase tracking-wide bg-amber-100 text-amber-800 rounded px-1.5 py-0.5">
      Experimental
    </span>
  );
}

function Turn({ turn, documentId, onCancel }) {
  return (
    <li>
      <p className="text-sm font-medium text-gray-800 whitespace-pre-wrap">{turn.question}</p>
      <div className="mt-1 text-sm text-gray-700">
        {isOpen(turn) ? (
          <div className="flex items-center gap-3 text-gray-500">
            <span>{turn.cancel_requested ? "Cancelling…" : turn.progress || "Waiting for the assistant…"}</span>
            {!turn.cancel_requested && (
              <button type="button" onClick={onCancel} className="text-xs text-red-600 hover:underline">
                Cancel
              </button>
            )}
          </div>
        ) : turn.status === "answered" ? (
          <Answer turn={turn} documentId={documentId} />
        ) : turn.status === "refused" ? (
          <div className="bg-slate-50 border border-slate-200 rounded-md px-3 py-2">{OUTCOMES.refused}</div>
        ) : (
          <p className="text-gray-600 italic">{OUTCOMES[turn.status] ?? OUTCOMES.failed}</p>
        )}
        {!isOpen(turn) && leftOutNote(turn.left_out) && (
          <p className="mt-1 text-xs text-gray-500">{leftOutNote(turn.left_out)}</p>
        )}
      </div>
    </li>
  );
}

function Answer({ turn, documentId }) {
  const parts = answerParts(turn.answer ?? "", turn.citations ?? [], {
    correctedSince: turn.corrected_since ?? [],
    deletedSince: turn.deleted_since ?? [],
  });
  return (
    <p className="whitespace-pre-wrap leading-relaxed">
      {parts.map((p, i) => (p.chip ? <Chip key={i} chip={p.chip} documentId={documentId} /> : <React.Fragment key={i}>{p.text}</React.Fragment>))}
    </p>
  );
}

function Chip({ chip, documentId }) {
  const to = chipLink(chip);
  const warn = chip.correctedSince || chip.deletedSince;
  const label = chipLabel(chip);
  const notes = chipNotes(chip, documentId).join(" · ");
  const cls = `inline-flex items-center gap-1 mx-0.5 px-1.5 py-0.5 rounded text-xs border ${
    warn ? "bg-amber-50 border-amber-300 text-amber-900" : "bg-indigo-50 border-indigo-200 text-indigo-800"
  }`;
  const body = (
    <>
      <span className="font-medium">{label}</span>
      <span className="text-[11px] opacity-80">({notes})</span>
    </>
  );
  return to ? (
    <Link to={to} className={`${cls} hover:underline`}>
      {body}
    </Link>
  ) : (
    <span className={cls}>{body}</span>
  );
}

export default ChatPanel;
