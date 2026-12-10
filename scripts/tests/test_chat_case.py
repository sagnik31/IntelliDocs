"""
evals.chat_case: a stored conversation of the development database becomes
a chat_eval regression case, only when this side and the API both run in
development and only for the synthetic dataset's patient and files.
"""

import json

import anyio
import httpx
import pytest

from chat.check import ABSTENTION
from conftest import ToolReply
from evals import chat_case as cc
from evals import chat_eval as ce
from evals.chat_faultcheck import document_uuid
from evals.keys import documents, manifest
from intellidocs_mcp.api import ApiClient, Credentials
from intellidocs_mcp.server import NotDevApi

import llm

CONV = "c0c0c0c0-0000-4000-8000-000000000001"
PATIENT_ID = "p0p0p0p0-0000-4000-8000-000000000001"
DB_DOC = "a1a1a1a1-0000-4000-8000-000000000001"
DATASET_DOC = "d01"
MEERA = next(p for p in manifest()["patients"] if p["key"] == "meera")
FILE = documents()[DATASET_DOC]["file"].rsplit("/", 1)[-1]


def conversation(status="answered", answer=None):
    cite = f"document:{DB_DOC}#p1:12"
    return {
        "id": CONV,
        "folder_id": PATIENT_ID,
        "turns": [
            {
                "seq": 1,
                "question": "What was the haemoglobin?",
                "status": "abstained",
                "answer": None,
                "citations": [],
                "document_id": None,
                "ended_at": "2026-12-04T10:00:00Z",
            },
            {
                "seq": 2,
                "question": "And on this report?",
                "status": status,
                "answer": answer or f"It was 12.1 ({cite}).",
                "citations": [{"cite": cite}] if status == "answered" else [],
                "document_id": DB_DOC,
                "ended_at": "2026-12-04T10:01:00Z",
            },
        ],
    }


PATIENT = {"id": PATIENT_ID, "mrn": MEERA["mrn"]}
DOCS = [{"id": DB_DOC, "original_name": FILE}]


def test_a_case_is_rewritten_to_the_dataset_ids():
    case = cc.case_of(conversation(), PATIENT, DOCS)
    new = document_uuid(DATASET_DOC)
    assert case["patient"] == "meera"
    assert case["open_document"] == new
    assert case["expect"] == "answered"
    assert case["cites"] == [f"document:{new}#p1:12"]
    assert case["earlier"] == [
        {"question": "What was the haemoglobin?", "shown": ABSTENTION}
    ]
    assert DB_DOC not in json.dumps(case)


def test_a_wrong_answer_can_be_kept_as_what_it_should_have_been():
    case = cc.case_of(conversation(), PATIENT, DOCS, expect="abstained")
    assert (case["expect"], case["cites"]) == ("abstained", [])
    with pytest.raises(cc.Refused, match="--expect"):
        cc.case_of(conversation(status="failed"), PATIENT, DOCS)
    with pytest.raises(cc.Refused, match="ask again"):
        cc.case_of(conversation(status="failed"), PATIENT, DOCS, expect="answered")


def test_only_the_synthetic_dataset_becomes_a_case():
    with pytest.raises(cc.Refused, match="patient"):
        cc.case_of(conversation(), {"mrn": "REAL-1"}, DOCS)
    with pytest.raises(cc.Refused, match="document"):
        cc.case_of(conversation(), PATIENT, [{"id": DB_DOC, "original_name": "x.pdf"}])


@pytest.mark.parametrize("opened", [True, False])
def test_a_conversation_about_a_deleted_document_is_refused(opened):
    # The document was deleted since: the patient's list no longer has it.
    conv = conversation(status="abstained" if opened else "answered")
    if not opened:
        conv["turns"][1]["document_id"] = None
    with pytest.raises(cc.Refused, match="no longer listed"):
        cc.case_of(conv, PATIENT, [])


def test_an_earlier_question_can_be_picked():
    case = cc.case_of(conversation(), PATIENT, DOCS, seq=1)
    assert (case["expect"], case["earlier"]) == ("abstained", [])
    with pytest.raises(cc.Refused):
        cc.case_of(conversation(), PATIENT, DOCS, seq=7)


def test_cases_are_added_once_by_id(tmp_path):
    path = tmp_path / "cases.json"
    case = cc.case_of(conversation(), PATIENT, DOCS)
    cc.add_case(case, path)
    cc.add_case(case, path)
    assert len(json.loads(path.read_text(encoding="utf-8"))) == 1


def test_main_refuses_outside_development(tmp_path, capsys):
    assert (
        cc.main([CONV], environ={"INTELLIDOCS_ENV": "prod"}, env_file=tmp_path / "x")
        == 2
    )
    assert "INTELLIDOCS_ENV=dev" in capsys.readouterr().err


def fake_api(environment: str):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        path = request.url.path
        if path == "/auth/login":
            return httpx.Response(
                200, json={}, headers={"Set-Cookie": "intellidocs_session=s"}
            )
        if path == "/environment":
            return httpx.Response(200, json={"environment": environment})
        if path == f"/chat/{CONV}":
            return httpx.Response(200, json=conversation())
        if path == f"/folders/{PATIENT_ID}":
            return httpx.Response(200, json=PATIENT)
        if path == f"/folders/{PATIENT_ID}/documents":
            return httpx.Response(200, json={"documents": DOCS})
        return httpx.Response(404)

    client = ApiClient(
        Credentials("http://api.test", "dev@intellidocs.test", "pw"),
        transport=httpx.MockTransport(handler),
    )
    return client, seen


def test_the_conversation_is_read_only_from_a_development_api():
    client, seen = fake_api("dev")
    conv, patient, docs = anyio.run(cc.fetch, client, CONV)
    assert conv["id"] == CONV and patient["mrn"] == MEERA["mrn"] and docs == DOCS
    client, seen = fake_api("prod")
    with pytest.raises(NotDevApi):
        anyio.run(cc.fetch, client, CONV)
    assert f"/chat/{CONV}" not in seen


def test_a_kept_case_is_asked_again_by_chat_eval(tmp_path, model_client):
    path = tmp_path / "cases.json"
    cc.add_case(cc.case_of(conversation(), PATIENT, DOCS, expect="abstained"), path)
    (q,) = ce.regression_questions(path)
    assert (q.kind, q.expect, len(q.earlier)) == ("regression", "abstained", 1)
    model_client.replies[llm.PRIMARY_MODEL] = [
        ToolReply(("list_documents", {})),
        ABSTENTION,
    ]
    assert ce.ask(q, ce.scopes())["passed"]
    model_client.replies[llm.PRIMARY_MODEL] = [
        ToolReply(("list_documents", {})),
        "It was 12.1.",
        "It was 12.1.",
    ]
    assert not ce.ask(q, ce.scopes())["passed"]
