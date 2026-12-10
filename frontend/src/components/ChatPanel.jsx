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
import TraceLink from "./TraceLink.jsx";
import {
  CHECKED,
  OUTCOMES,
  answerParts,
  chatWords,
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

// Questions about a folder's documents or documents picked by hand,
// answered from them with a citation for every value, or not at all.
// owner is { folderId, domain } or { documentIds } (chatWords). On a document page the open document is
// searched first. Answers are plain text and code-built chips; over
// several patients or vendors each chip names whose value it is. A
// selection's conversations aren't listed: it is asked about where it was
// picked. `startOpen` shows the panel at once (a folder's Ask tab, or a
// selection's dialog), with no rule above it, and `onClose` replaces its
// own Close. See docs/adr/0017-questions-on-a-patients-records.md,
// docs/adr/0018-domain-packs.md and
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
function ChatPanel({ owner, documentId = null, startOpen = false, onClose = null }) {
  const words = chatWords(owner);
  const { folderId } = owner;
  const listed = !owner.documentIds;
  const [open, setOpen] = useState(startOpen);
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
    if (!listed) return;
    try {
      setConversations(await fetchChats({ folderId }));
    } catch (err) {
      setError(err);
    }
  }, [folderId, listed]);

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
      const res = await askChat(owner, {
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
          className="w-full px-4 py-2 border border-info-line text-info rounded-md font-medium hover:bg-info-soft"
        >
          {words.open}
        </button>
      </div>
    );
  }

  return (
    <section className={startOpen ? "" : "mt-8 pt-6 border-t"} aria-label="Questions about the records">
      <div className="flex items-center justify-between mb-2">
        <h2 className="text-lg font-semibold text-fg">
          {startOpen ? words.open : "Ask about the records"}
        </h2>
        {(onClose || !startOpen) && (
          <button type="button" onClick={onClose ?? (() => setOpen(false))} className="text-sm text-faint hover:underline">
            Close
          </button>
        )}
      </div>
      <p className="text-xs text-faint mb-3">{CHECKED}</p>

      <ApiErrorNotice error={error} />

      {conversations && conversations.length > 0 && (
        <details className="mb-3 text-sm">
          <summary className="cursor-pointer text-fg">Earlier conversations</summary>
          <ul className="mt-2 space-y-1">
            {conversations.map((c) => (
              <li key={c.id} className="flex items-center justify-between gap-2">
                <button type="button" onClick={() => openConversation(c.id)} className="text-link hover:underline text-left">
                  {conversationLabel(c)}
                </button>
                <button type="button" onClick={() => handleDelete(c.id)} className="text-xs text-danger hover:underline">
                  Delete
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}

      {conv && (
        <div className="mb-3">
          <button type="button" onClick={() => showConversation(null)} className="text-xs text-faint hover:underline mb-2">
            Start a new conversation
          </button>
          <ol className="space-y-4">
            {conv.turns.map((t) => (
              <Turn key={t.id} turn={t} documentId={documentId} words={words} onCancel={handleCancel} />
            ))}
          </ol>
        </div>
      )}

      <form onSubmit={handleAsk} className="space-y-2">
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value.slice(0, MAX_QUESTION))}
          rows={2}
          placeholder={documentId ? words.onDocument : words.placeholder}
          className="w-full border rounded-md px-3 py-2 text-sm"
          disabled={Boolean(pending)}
        />
        <div className="flex items-center justify-between">
          <span className="text-xs text-faint">{words.footer}</span>
          <button
            type="submit"
            disabled={!question.trim() || sending || Boolean(pending)}
            className="px-4 py-1.5 bg-primary text-on-primary rounded-md text-sm font-medium disabled:opacity-50"
          >
            Ask
          </button>
        </div>
      </form>
    </section>
  );
}

function Turn({ turn, documentId, words, onCancel }) {
  return (
    <li>
      <p className="text-sm font-medium text-fg whitespace-pre-wrap">{turn.question}</p>
      <div className="mt-1 text-sm text-fg">
        {isOpen(turn) ? (
          <div className="flex items-center gap-3 text-faint">
            <span>{turn.cancel_requested ? "Cancelling…" : turn.progress || "Waiting for the assistant…"}</span>
            {!turn.cancel_requested && (
              <button type="button" onClick={onCancel} className="text-xs text-danger hover:underline">
                Cancel
              </button>
            )}
          </div>
        ) : turn.status === "answered" ? (
          <Answer turn={turn} documentId={documentId} words={words} />
        ) : turn.status === "refused" ? (
          <div className="bg-subtle border border-line rounded-md px-3 py-2">{words.refused}</div>
        ) : (
          <p className="text-muted italic">{OUTCOMES[turn.status] ?? OUTCOMES.failed}</p>
        )}
        {!isOpen(turn) && leftOutNote(turn.left_out, words) && (
          <p className="mt-1 text-xs text-faint">{leftOutNote(turn.left_out, words)}</p>
        )}
        {!isOpen(turn) && <TraceLink traceId={turn.trace_id} className="mt-1 inline-block text-xs" />}
      </div>
    </li>
  );
}

function Answer({ turn, documentId, words }) {
  const parts = answerParts(turn.answer ?? "", turn.citations ?? [], {
    correctedSince: turn.corrected_since ?? [],
    deletedSince: turn.deleted_since ?? [],
  });
  return (
    <p className="whitespace-pre-wrap leading-relaxed">
      {parts.map((p, i) => (p.chip ? <Chip key={i} chip={p.chip} documentId={documentId} words={words} /> : <React.Fragment key={i}>{p.text}</React.Fragment>))}
    </p>
  );
}

function Chip({ chip, documentId, words }) {
  const to = chipLink(chip);
  const warn = chip.correctedSince || chip.deletedSince;
  const label = chipLabel(chip);
  const notes = chipNotes(chip, documentId, words).join(" · ");
  const cls = `inline-flex items-center gap-1 mx-0.5 px-1.5 py-0.5 rounded text-xs border ${
    warn ? "bg-warning-soft border-warning-line text-warning" : "bg-info-soft border-info-line text-info"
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
