"""
The chat's tables (db/schema.sql): a deleted folder's conversations are
hidden and a question under way is cancelled, a purge removes everything
with the folder, and the rows keep their invariants.
See docs/adr/0017-questions-on-a-patients-records.md.
"""

import uuid

import psycopg
import pytest

from db_rows import add_patient


def one(db, query, params=()):
    with db.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchone()


def conversation(db, patient_id) -> str:
    (cid,) = one(
        db,
        "INSERT INTO chat_conversations (folder_id, org_id, started_by)"
        " SELECT id, org_id, created_by FROM folders WHERE id = %s RETURNING id",
        (patient_id,),
    )
    return str(cid)


def turn(db, conversation_id, seq=1, **cols) -> str:
    cols = {"question": "What was the haemoglobin?", **cols}
    names = ", ".join(["conversation_id", "seq", *cols])
    marks = ", ".join(["%s"] * (len(cols) + 2))
    (tid,) = one(
        db,
        f"INSERT INTO chat_turns ({names}) VALUES ({marks}) RETURNING id",
        (conversation_id, seq, *cols.values()),
    )
    return str(tid)


def model_call(db, turn_id, seq=1):
    one(
        db,
        "INSERT INTO chat_model_calls (turn_id, seq, started_at, ended_at, provider,"
        " model, role, prompt_hash, messages, status, wall_ms)"
        " VALUES (%s, %s, now(), now(), 'ollama', 'qwen3.5:4b', 'primary', %s,"
        " '[]', 'ok', 5) RETURNING id",
        (turn_id, seq, "0" * 64),
    )


def test_deleting_a_folder_hides_its_conversations_and_cancels_a_question(db):
    patient = add_patient(db)
    other = add_patient(db)
    mine, theirs = conversation(db, patient), conversation(db, other)
    open_turn = turn(db, mine, status="queued")
    one(
        db,
        "UPDATE folders SET deleted_at = now(), deleted_by = created_by"
        " WHERE id = %s RETURNING id",
        (patient,),
    )
    hidden = one(
        db,
        "SELECT deleted_at IS NOT NULL FROM chat_conversations WHERE id = %s",
        (mine,),
    )
    kept = one(
        db, "SELECT deleted_at IS NULL FROM chat_conversations WHERE id = %s", (theirs,)
    )
    cancelled = one(
        db, "SELECT cancel_requested FROM chat_turns WHERE id = %s", (open_turn,)
    )
    assert hidden == (True,) and kept == (True,) and cancelled == (True,)


def test_purging_a_folder_removes_its_conversations_turns_and_model_calls(db):
    patient = add_patient(db)
    c = conversation(db, patient)
    t = turn(db, c, status="answered", answer="10.4", ended_at="2026-12-04T10:00Z")
    model_call(db, t)
    one(db, "DELETE FROM folders WHERE id = %s RETURNING id", (patient,))
    for table in ("chat_conversations", "chat_turns", "chat_model_calls"):
        assert one(db, f"SELECT count(*) FROM {table}") == (0,), table


def test_one_open_question_per_conversation(db):
    c = conversation(db, add_patient(db))
    turn(db, c, 1)
    with pytest.raises(psycopg.errors.UniqueViolation):
        turn(db, c, 2)


@pytest.mark.parametrize(
    "cols",
    [
        {"status": "answered", "ended_at": "2026-12-04T10:00Z"},  # no answer
        {"status": "abstained", "answer": "x", "ended_at": "2026-12-04T10:00Z"},
        {"status": "answered", "answer": "x"},  # ended, but no end time
        {"status": "running", "ended_at": "2026-12-04T10:00Z"},
        {"delivered_at": "2026-12-04T10:00Z"},  # delivered before it ended
        {"question": ""},
        {"question": "x" * 1001},
        {"status": "thinking"},
    ],
)
def test_a_turn_refuses_inconsistent_values(db, cols):
    c = conversation(db, add_patient(db))
    with pytest.raises(psycopg.errors.CheckViolation):
        turn(db, c, **cols)


def test_a_model_call_is_numbered_within_its_question(db):
    t = turn(db, conversation(db, add_patient(db)))
    model_call(db, t, 1)
    with pytest.raises(psycopg.errors.UniqueViolation):
        model_call(db, t, 1)


def test_a_conversation_belongs_to_a_folder_that_exists(db):
    patient = add_patient(db)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        one(
            db,
            "INSERT INTO chat_conversations (folder_id, org_id)"
            " SELECT %s, org_id FROM folders WHERE id = %s RETURNING id",
            (str(uuid.uuid4()), patient),
        )
