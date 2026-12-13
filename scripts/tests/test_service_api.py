"""The AI service's routes: internal token checks and job requests (no database)."""

import pytest
from fastapi.testclient import TestClient

import insights_service as service

TOKEN = "test-internal-token"


# The traceparent each recorded request was queued with.
scheduled_traces: list = []


@pytest.fixture
def scheduled(monkeypatch):
    """Record document requests instead of queueing them."""
    requests = []

    def request(document_id, reprocess=False, traceparent=None):
        requests.append((document_id, reprocess) if reprocess else document_id)
        scheduled_traces.append(traceparent)
        return "queued"

    scheduled_traces.clear()

    monkeypatch.setattr(service, "request_document", request)
    return requests


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", TOKEN)
    return TestClient(service.app)


def test_health_needs_no_token(client):
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert set(body["model_health"]) == {"failures_to_open", "cooldown_s", "models"}


def test_a_document_job_is_scheduled_with_the_right_token(client, scheduled):
    response = client.post(
        "/internal/generate-insights",
        json={"document_id": "doc-1"},
        headers={"X-Internal-Token": TOKEN},
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "accepted", "document_id": "doc-1", "result": "queued"
    }  # fmt: skip
    assert scheduled == ["doc-1"]


def test_a_reprocess_is_requested_as_one(client, scheduled):
    response = client.post(
        "/internal/reprocess-document",
        json={"document_id": "doc-1"},
        headers={"X-Internal-Token": TOKEN},
    )

    assert response.status_code == 200
    assert response.json()["result"] == "queued"
    assert scheduled == [("doc-1", True)]


@pytest.mark.parametrize(
    "path", ["/internal/generate-insights", "/internal/reprocess-document"]
)
def test_a_document_gone_meanwhile_is_not_found(client, monkeypatch, path):
    monkeypatch.setattr(
        service,
        "request_document",
        lambda d, reprocess=False, traceparent=None: "no_such_document",
    )
    response = client.post(
        path, json={"document_id": "doc-1"}, headers={"X-Internal-Token": TOKEN}
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "path, body",
    [
        ("/internal/generate-insights", {"document_id": "doc-1"}),
        ("/internal/reprocess-document", {"document_id": "doc-1"}),
        ("/internal/generate-summary", {"domain": "medical", "owner_id": "patient-1"}),
    ],
)
@pytest.mark.parametrize(
    "headers",
    [{}, {"X-Internal-Token": "wrong"}, {"X-Internal-Token": ""}],
    ids=["missing", "wrong", "empty"],
)
def test_internal_routes_reject_a_bad_token(client, scheduled, path, body, headers):
    response = client.post(path, json=body, headers=headers)

    assert response.status_code == 401
    assert scheduled == []


def test_internal_routes_are_closed_when_no_token_is_configured(
    client, scheduled, monkeypatch
):
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", "")

    response = client.post(
        "/internal/generate-insights",
        json={"document_id": "doc-1"},
        headers={"X-Internal-Token": ""},
    )

    assert response.status_code == 503
    assert scheduled == []


def test_a_request_without_a_document_id_is_rejected(client, scheduled):
    response = client.post(
        "/internal/generate-insights", json={}, headers={"X-Internal-Token": TOKEN}
    )

    assert response.status_code == 422
    assert scheduled == []


GOOD_TRACE = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        (GOOD_TRACE, GOOD_TRACE),
        (None, None),
        ("garbage", None),
        ("00-00000000000000000000000000000000-00f067aa0ba902b7-01", None),
    ],
)
def test_a_job_is_queued_with_the_request_s_traceparent_if_valid(
    client, scheduled, sent, kept
):
    headers = {"X-Internal-Token": TOKEN}
    if sent is not None:
        headers["traceparent"] = sent
    response = client.post(
        "/internal/generate-insights", json={"document_id": "doc-1"}, headers=headers
    )
    assert response.status_code == 200
    assert scheduled_traces == [kept]


@pytest.mark.parametrize(
    "domain, name, key",
    [
        ("medical", "Mr. Arjun  Menon", "arjun menon"),
        ("finance", "Lotus Print House Pvt. Ltd.", "lotus print house"),
        ("finance", "Pvt Ltd", None),
    ],
)
def test_a_name_s_filing_key_is_the_pack_s_own(client, domain, name, key):
    response = client.post(
        "/internal/match-key",
        json={"domain": domain, "name": name},
        headers={"X-Internal-Token": TOKEN},
    )

    assert response.status_code == 200
    assert response.json() == {"key": key}


def test_a_filing_key_needs_a_known_domain_and_the_token(client):
    body = {"domain": "astrology", "name": "X"}
    headers = {"X-Internal-Token": TOKEN}
    assert (
        client.post("/internal/match-key", json=body, headers=headers).status_code
        == 422
    )
    body["domain"] = "medical"
    assert client.post("/internal/match-key", json=body).status_code == 401


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.mark.parametrize("result, code", [("queued", 200), ("no_such_document", 404)])
def test_a_re_check_is_queued_with_its_reason_and_trace(
    client, monkeypatch, result, code
):
    asked = []

    def enqueue(conn, document_id, reason, traceparent=None):
        asked.append((document_id, reason, traceparent))
        return result

    monkeypatch.setattr(service.document_jobs, "connect", _Conn)
    monkeypatch.setattr(service.document_jobs, "enqueue_recheck", enqueue)
    trace = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    response = client.post(
        "/internal/recheck",
        json={"document_id": "doc-1", "reason": "corrected"},
        headers={"X-Internal-Token": TOKEN, "traceparent": trace},
    )
    assert response.status_code == code
    assert asked == [("doc-1", "corrected", trace)]


def test_a_re_check_needs_a_known_reason_and_the_token(client, monkeypatch):
    monkeypatch.setattr(service.document_jobs, "enqueue_recheck", None)
    body = {"document_id": "doc-1", "reason": "because"}
    ok = {"X-Internal-Token": TOKEN}
    assert client.post("/internal/recheck", json=body, headers=ok).status_code == 422
    body["reason"] = "deleted"
    assert client.post("/internal/recheck", json=body).status_code == 401


# -------------------------------------------------------------------
# Stopping a document's processing
# -------------------------------------------------------------------
@pytest.fixture
def stops(monkeypatch):
    """Record the stops asked for, each answered from `outcomes`."""
    import contextlib

    import document_jobs

    asked, outcomes = [], {}

    def stop(conn, document_id):
        asked.append(document_id)
        return outcomes.get(document_id, "stopping")

    monkeypatch.setattr(document_jobs, "connect", contextlib.nullcontext)
    monkeypatch.setattr(document_jobs, "stop", stop)
    return asked, outcomes


def test_a_stop_answers_each_document_s_outcome(client, stops):
    asked, outcomes = stops
    outcomes.update({"a": "stopped", "c": "not_running", "d": "no_such_document"})
    headers = {"X-Internal-Token": TOKEN}

    one = client.post(
        "/internal/stop-document", json={"document_id": "a"}, headers=headers
    )
    many = client.post(
        "/internal/stop-document",
        json={"document_ids": ["b", "c", "d", "b"]},
        headers=headers,
    )

    assert one.status_code == 200 and one.json() == {"results": {"a": "stopped"}}
    assert many.status_code == 200
    assert many.json() == {
        "results": {"b": "stopping", "c": "not_running", "d": "no_such_document"}
    }
    assert asked == ["a", "b", "c", "d"]  # each id once


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"document_id": "a", "document_ids": ["b"]},
        {"document_ids": []},
        {"document_ids": [f"d{i}" for i in range(201)]},
    ],
)
def test_a_stop_takes_one_document_or_at_most_200(client, stops, body):
    response = client.post(
        "/internal/stop-document", json=body, headers={"X-Internal-Token": TOKEN}
    )

    assert response.status_code == 422
    assert stops[0] == []


def test_a_stop_needs_the_internal_token(client, stops):
    response = client.post(
        "/internal/stop-document",
        json={"document_id": "a"},
        headers={"X-Internal-Token": "wrong"},
    )

    assert response.status_code == 401
    assert stops[0] == []
