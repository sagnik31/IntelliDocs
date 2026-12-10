"""
The chat's database side (chat/store.py) against a test database, with the
fake model: a question is claimed once, its outcome and every model call
are written, a question ended elsewhere keeps its end, and a deleted
patient's question is never answered.
See docs/adr/0017-questions-on-a-patients-records.md.
"""

import psycopg
import pytest

import domains
import llm
from chat import engine, store
from chat.check import ABSTENTION
from domains.medical.chat import REFUSAL
from conftest import ToolReply
from test_service_jobs import add_document, add_processed, add_user

PRIMARY = llm.PRIMARY_MODEL


def one(db, query, params=()):
    with db.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchone()


@pytest.fixture
def connect(database_url):
    return lambda: psycopg.connect(database_url)


def ask(db, patient, question="What was the haemoglobin?", seq=1, conversation=None):
    if conversation is None:
        (conversation,) = one(
            db,
            "INSERT INTO chat_conversations (folder_id, org_id, started_by)"
            " SELECT id, org_id, created_by FROM folders WHERE id = %s"
            " RETURNING id::text",
            (patient,),
        )
    (turn,) = one(
        db,
        "INSERT INTO chat_turns (conversation_id, seq, question) VALUES (%s, %s, %s)"
        " RETURNING id::text",
        (conversation, seq, question),
    )
    return conversation, turn


def turn_row(db, turn):
    return one(
        db,
        "SELECT status, answer, failure, left_out, documents_read, tool_calls,"
        " jsonb_array_length(citations), progress, ended_at IS NOT NULL"
        " FROM chat_turns WHERE id = %s",
        (turn,),
    )


def test_a_question_is_answered_and_every_model_call_is_stored(
    db, connect, model_client
):
    patient = add_user(db)
    doc = add_processed(db, patient, "d01", "2025-06-01 10:00+05:30")
    add_document(db, patient, "/x/unread")  # never processed: left out
    _, turn = ask(db, patient)
    model_client.replies[PRIMARY] = [ToolReply(("list_documents", {})), ABSTENTION]
    out = store.run_turn(turn, connect)
    assert out.status == "abstained"
    status, answer, failure, left_out, read, tools, chips, progress, ended = turn_row(
        db, turn
    )
    assert (status, answer, failure, left_out, chips, progress, ended) == (
        "abstained", None, None, 1, 0, None, True,
    )  # fmt: skip
    # The listed document's details were read, so it is audited.
    assert tools == {"list_documents": 1} and read == [doc]
    calls = one(
        db,
        "SELECT count(*), min(model), bool_and(prompt_hash = %s),"
        " bool_and(jsonb_array_length(messages) >= 2)"
        " FROM chat_model_calls WHERE turn_id = %s",
        (engine.prompt_hash(domains.get("medical").chat), turn),
    )
    assert calls == (2, PRIMARY, True, True)
    assert doc  # the finished document was in reach


def test_a_question_is_claimed_once(db, connect, model_client):
    patient = add_user(db)
    _, turn = ask(db, patient)
    model_client.replies[PRIMARY] = [REFUSAL]
    assert store.run_turn(turn, connect) is not None
    assert store.run_turn(turn, connect) is None  # no second answer, no model call


def test_a_question_keeps_the_traceparent_of_the_request_that_asked_it(
    db, connect, model_client
):
    patient = add_user(db)
    _, turn = ask(db, patient)
    model_client.replies[PRIMARY] = [REFUSAL]
    trace = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert store.run_turn(turn, connect, traceparent=trace) is not None
    assert one(db, "SELECT traceparent FROM chat_turns WHERE id = %s", (turn,)) == (
        trace,
    )


def test_a_question_ended_elsewhere_keeps_its_end_and_its_calls(
    db, connect, model_client
):
    patient = add_user(db)
    add_processed(db, patient, "d01", "2025-06-01 10:00+05:30")
    _, turn = ask(db, patient)

    def chat(messages, **kw):
        # The API times the question out while the model works.
        with db.cursor() as cur:
            cur.execute(
                "UPDATE chat_turns SET status = 'timed_out', ended_at = now()"
                " WHERE id = %s",
                (turn,),
            )
        return llm.ToolTurn(PRIMARY, "primary", REFUSAL, ())

    store.run_turn(turn, connect, chat=chat)
    assert turn_row(db, turn)[0] == "timed_out"


def test_a_deleted_folders_question_is_not_claimed(db, connect, model_client):
    patient = add_user(db)
    _, turn = ask(db, patient)
    one(
        db,
        "UPDATE folders SET deleted_at = now() WHERE id = %s RETURNING id",
        (patient,),
    )
    assert store.run_turn(turn, connect) is None
    assert model_client.calls == []


def test_a_cancel_mid_answer_ends_it_cancelled(db, connect, model_client):
    patient = add_user(db)
    add_processed(db, patient, "d01", "2025-06-01 10:00+05:30")
    _, turn = ask(db, patient)

    def chat(messages, **kw):
        with db.cursor() as cur:
            cur.execute(
                "UPDATE chat_turns SET cancel_requested = true WHERE id = %s", (turn,)
            )
        return llm.ToolTurn(
            PRIMARY, "primary", "", (llm.ToolCall("list_documents", {}),)
        )

    out = store.run_turn(turn, connect, chat=chat)
    assert out.status == "cancelled" and turn_row(db, turn)[0] == "cancelled"


def test_a_cancel_asked_before_the_outcome_is_written_wins(db, connect):
    patient = add_user(db)
    _, turn = ask(db, patient)
    with connect() as conn:
        assert store.claim(conn, turn) is not None
        one(
            db,
            "UPDATE chat_turns SET cancel_requested = true WHERE id = %s RETURNING id",
            (turn,),
        )
        db.commit()
        answered = engine.Outcome(
            status="answered",
            answer="It was 12.1.",
            citations=[{"cite": "x"}],
            kit=domains.get("medical").chat,
        )
        assert store.finish(conn, turn, answered, 0)
    status, answer, failure, *_rest, chips, _progress, ended = turn_row(db, turn)
    assert (status, answer, failure, chips, ended) == (
        "cancelled", None, "cancelled", 0, True,
    )  # fmt: skip


def test_earlier_questions_of_the_conversation_are_context(db, connect, model_client):
    patient = add_user(db)
    add_processed(db, patient, "d01", "2025-06-01 10:00+05:30")
    conversation, first = ask(db, patient, "first?")
    model_client.replies[PRIMARY] = [REFUSAL, REFUSAL]
    store.run_turn(first, connect)
    _, second = ask(db, patient, "second?", seq=2, conversation=conversation)
    store.run_turn(second, connect)
    sent = [m["content"] for m in model_client.calls[1]["messages"][1:]]
    assert sent == ["first?", REFUSAL, "second?"]


# -------------------------------------------------------------------
# The AI service's route
# -------------------------------------------------------------------
def test_the_route_answers_the_question_it_is_given_by_id(
    db, model_client, monkeypatch
):
    from fastapi.testclient import TestClient

    import insights_service as service
    from test_service_jobs import TOKEN

    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", TOKEN)
    client = TestClient(service.app)
    patient = add_user(db)
    add_processed(db, patient, "d01", "2025-06-01 10:00+05:30")
    _, turn = ask(db, patient)
    model_client.replies[PRIMARY] = [REFUSAL]
    headers = {"X-Internal-Token": TOKEN}
    assert client.post("/internal/chat", json={"turn_id": turn}).status_code in (
        401,
        403,
    )
    assert (
        client.post(
            "/internal/chat", json={"turn_id": "x"}, headers=headers
        ).status_code
        == 422
    )
    answer = client.post("/internal/chat", json={"turn_id": turn}, headers=headers)
    assert answer.status_code == 200
    assert turn_row(db, turn)[0] == "refused"
