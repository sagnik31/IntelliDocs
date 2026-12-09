"""
The chat's database side in the AI service: claim a question, keep its
progress line, see a cancel, and write its outcome with every model call.

The API adds the question (queued) and asks the service to answer it. The
service claims it (running) only while it is queued, not cancelled, and
its conversation and its owner are still shown. A conversation about a
case is answered by its pack's chat: its domain, as the
chat_conversation_owners view gives it (docs/adr/0018-domain-packs.md);
one about a folder or picked documents by the scope chat/scope.py
resolves, in the conversation's organisation. The outcome is written only
while the question is still running, so a question the API timed out or
cancelled meanwhile keeps that end; its model calls are kept either way,
so a real answer can always be traced. Earlier questions of the
conversation are read for context, never other conversations.
See docs/adr/0017-questions-on-a-patients-records.md.
"""

import json
import logging
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from chat import engine
from chat.kit import kit_of
from observability import export
from tools.answers import Session

logger = logging.getLogger("chat")

_CLAIM = """
UPDATE chat_turns t
SET status = 'running', started_at = now(), updated_at = now(),
    traceparent = %(traceparent)s
FROM chat_conversation_owners o
WHERE t.id = %(turn)s AND t.conversation_id = o.conversation_id
  AND t.status = 'queued' AND NOT t.cancel_requested
  AND o.conversation_deleted_at IS NULL AND o.owner_deleted_at IS NULL
RETURNING t.conversation_id::text, t.seq, t.question, t.document_id::text,
          o.owner_id::text, o.domain, o.owner_kind, o.org_id::text
"""

_EARLIER = """
SELECT question, status, answer FROM chat_turns
WHERE conversation_id = %(conversation)s AND seq < %(seq)s
  AND status NOT IN ('queued', 'running')
ORDER BY seq DESC LIMIT %(n)s
"""

_PROGRESS = """
UPDATE chat_turns SET progress = %(line)s, updated_at = now()
WHERE id = %(turn)s AND status = 'running'
"""

_CANCELLED = (
    "SELECT cancel_requested OR status <> 'running' FROM chat_turns WHERE id = %s"
)

# A cancel asked for while the outcome was being made wins: the question
# ends cancelled with no answer, in the same update, so an answer is never
# written over it.
_FINISH = """
UPDATE chat_turns
SET status = CASE WHEN cancel_requested THEN 'cancelled' ELSE %(status)s END,
    answer = CASE WHEN cancel_requested THEN NULL ELSE %(answer)s END,
    citations = CASE WHEN cancel_requested THEN '[]'::jsonb
                     ELSE %(citations)s END,
    failure = CASE WHEN cancel_requested THEN 'cancelled' ELSE %(failure)s END,
    documents_read = %(read)s, tool_calls = %(tools)s,
    left_out = %(left_out)s, progress = NULL, ended_at = now(), updated_at = now()
WHERE id = %(turn)s AND status = 'running'
"""

_CALL = """
INSERT INTO chat_model_calls
    (id, turn_id, seq, started_at, ended_at, provider, model, model_digest, role,
     request, prompt_hash, messages, reply, reply_tool_calls, status, error_type,
     input_tokens, output_tokens, total_ms, load_ms, prompt_eval_ms, eval_ms,
     first_token_ms, wall_ms)
VALUES (%(id)s, %(turn)s, %(seq)s, %(started_at)s, %(ended_at)s, %(provider)s,
        %(model)s, %(model_digest)s, %(role)s, %(request)s, %(prompt_hash)s,
        %(messages)s, %(reply)s, %(tool_calls)s, %(status)s, %(error_type)s,
        %(input_tokens)s, %(output_tokens)s, %(total_ms)s, %(load_ms)s,
        %(prompt_eval_ms)s, %(eval_ms)s, %(first_token_ms)s, %(wall_ms)s)
"""


@dataclass(frozen=True)
class Claimed:
    turn_id: str
    conversation_id: str
    seq: int
    question: str
    document_id: str | None
    owner_id: str  # the case's, folder's or (picked documents) conversation's id
    domain: str | None  # the case's pack; None for a folder or picked documents
    owner_kind: str = "patient"  # patient, case, folder or selection
    org_id: str | None = None


def claim(conn, turn_id: str, traceparent: str | None = None) -> Claimed | None:
    """The question, now running; `traceparent`, the request's, is kept on it."""
    with conn.cursor() as cur:
        cur.execute(_CLAIM, {"turn": turn_id, "traceparent": traceparent})
        row = cur.fetchone()
    conn.commit()
    return Claimed(turn_id, *row) if row else None


def load_scope(conn, claimed: Claimed):
    """What the question can read: its case's scope, or its folder's or
    picked documents' (chat/scope.py)."""
    if claimed.owner_kind in ("folder", "selection"):
        from chat import scope

        return scope.load(
            conn,
            claimed.org_id,
            claimed.owner_kind,
            claimed.owner_id,
            claimed.document_id,
        )
    import domains

    return domains.get(claimed.domain).chat.load_scope(
        conn, claimed.owner_id, claimed.document_id
    )


def earlier(conn, claimed: Claimed, kit) -> list[engine.Earlier]:
    """The conversation's last questions before this one, oldest first."""
    with conn.cursor() as cur:
        cur.execute(
            _EARLIER,
            {
                "conversation": claimed.conversation_id,
                "seq": claimed.seq,
                "n": engine.HISTORY_PAIRS,
            },
        )
        rows = cur.fetchall()
    conn.commit()
    return [
        engine.Earlier(q, answer if status == "answered" else engine.fixed(status, kit))
        for q, status, answer in reversed(rows)
    ]


def set_progress(conn, turn_id: str, line: str) -> None:
    with conn.cursor() as cur:
        cur.execute(_PROGRESS, {"turn": turn_id, "line": line})
    conn.commit()


def is_cancelled(conn, turn_id: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(_CANCELLED, (turn_id,))
        row = cur.fetchone()
    conn.commit()
    return row is None or bool(row[0])


def _call_row(
    turn_id: str, seq: int, stored: engine.StoredCall, prompt_hash: str
) -> dict:
    c = stored.call
    return {
        "id": c.id,
        "turn": turn_id,
        "seq": seq,
        "started_at": c.started_at,
        "ended_at": c.ended_at,
        "provider": c.provider,
        "model": c.model,
        "model_digest": c.model_digest,
        "role": c.role,
        "request": Jsonb(c.request),
        "prompt_hash": prompt_hash,
        "messages": Jsonb(_jsonable(stored.messages)),
        "reply": stored.reply,
        "tool_calls": Jsonb(_jsonable(stored.tool_calls)),
        # A tool turn has no stop marker: "stopped" can't occur, but is ok.
        "status": "ok" if c.status == "stopped" else c.status,
        "error_type": c.error_type,
        "input_tokens": c.prompt_tokens,
        "output_tokens": c.completion_tokens,
        "total_ms": c.total_ms,
        "load_ms": c.load_ms,
        "prompt_eval_ms": c.prompt_eval_ms,
        "eval_ms": c.eval_ms,
        "first_token_ms": c.first_token_ms,
        "wall_ms": c.wall_ms,
    }


def _jsonable(value):
    return json.loads(json.dumps(value, default=str))


def finish(conn, turn_id: str, outcome: engine.Outcome, left_out: int) -> bool:
    """Write the model calls, then the outcome if the question is still
    running; False when it was ended meanwhile (its end is kept)."""
    prompt_hash = engine.prompt_hash(outcome.kit)
    with conn.cursor() as cur:
        for seq, stored in enumerate(outcome.model_calls, start=1):
            cur.execute(_CALL, _call_row(turn_id, seq, stored, prompt_hash))
        cur.execute(
            _FINISH,
            {
                "turn": turn_id,
                "status": outcome.status,
                "answer": outcome.answer,
                "citations": Jsonb(outcome.citations),
                "failure": outcome.failure,
                "read": Jsonb(outcome.documents_read),
                "tools": Jsonb(outcome.tool_calls),
                "left_out": left_out,
            },
        )
        written = cur.rowcount == 1
    conn.commit()
    return written


def run_turn(
    turn_id: str, connect, *, chat=None, traceparent: str | None = None
) -> engine.Outcome | None:
    """Claim the question and answer it. None when it couldn't be claimed."""
    conn = connect()
    try:
        claimed = claim(conn, turn_id, traceparent)
        if claimed is None:
            return None
        scope = load_scope(conn, claimed)
        conn.commit()
        kit = kit_of(scope)
        if getattr(scope, "parts", None) == ():
            # Nothing here any pack's chat reads: no model is asked.
            outcome = engine.Outcome(status="abstained", session=Session(), kit=kit)
        else:
            outcome = engine.answer(
                scope,
                claimed.question,
                earlier(conn, claimed, kit),
                on_progress=lambda line: set_progress(conn, turn_id, line),
                cancelled=lambda: is_cancelled(conn, turn_id),
                chat=chat,
            )
        written = finish(conn, turn_id, outcome, scope.left_out)
        if export.exporter() is not None:
            # The question's spans, queued for export (observability/export.py).
            with conn.cursor() as cur:
                export.export_chat(cur, turn_id)
            conn.commit()
        logger.info(
            "chat question ended",
            extra={
                "obs": {
                    "event": "chat_question_ended",
                    "status": outcome.status if written else "ended_elsewhere",
                    "duration_ms": round(outcome.seconds * 1000),
                    "model_calls": len(outcome.model_calls),
                }
            },
        )
        return outcome
    except Exception:
        conn.rollback()
        logger.exception(
            "chat question failed", extra={"obs": {"event": "chat_question_failed"}}
        )
        _fail(conn, turn_id)
        return None
    finally:
        conn.close()


def _fail(conn, turn_id: str) -> None:
    """An error of ours (not the model's) ends the question as failed."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE chat_turns SET status = 'failed', failure = 'internal_error',"
                " progress = NULL, ended_at = now(), updated_at = now()"
                " WHERE id = %s AND status = 'running'",
                (turn_id,),
            )
        conn.commit()
    except Exception:
        conn.rollback()
