"""The print layout of the document page and the summary (views/print_layout.py)."""

from datetime import datetime, timezone

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

import insights_service as service
from dataset_records import DOCS, key
from domains.medical.record.printed import DocumentType
from domains.medical.summary.build import SummaryInput, build_facts
from domains.medical.summary.overview import Overview
from domains.medical.views.document import citation_text, document_html
from domains.medical.views.print_layout import (
    STATE,
    document_print_html,
    state_words,
    summary_print_html,
)
from domains.medical.views.summary import summary_html

TOKEN = "test-internal-token"
WHEN = datetime(2026, 12, 1, 10, 30, tzinfo=timezone.utc)


def printed(doc_id: str, status: str = "checks_passed") -> str:
    record = key(doc_id)
    return document_print_html(
        record,
        parsed=record.document.type is not DocumentType.OTHER,
        status=status,
        version="2026.12.1",
        printed_at=WHEN,
    )


@pytest.mark.parametrize("doc_id", sorted(DOCS))
def test_every_value_on_the_printed_page_has_its_page_and_lines(doc_id):
    record = key(doc_id)
    html = printed(doc_id)
    soup = BeautifulSoup(html, "html.parser")
    shown = {c.get_text() for c in soup.select("cite.src, td.src")}
    for item in record.items():
        assert citation_text(item.printed.citation) in shown, item.id
    if record.patient is not None:
        p = record.patient.printed
        for field in ("name", "age", "sex", "date_of_birth", "patient_id"):
            value = getattr(p, field)
            if value is not None:
                assert citation_text(value.citation) in shown
    # The page without cite stays as it was: no sources on screen.
    plain = document_html(record, parsed=record.document.type is not DocumentType.OTHER)
    assert 'class="src"' not in plain


def test_the_header_gives_the_version_the_date_and_the_state_in_words():
    soup = BeautifulSoup(printed("d01", "needs_review"), "html.parser")
    header = soup.select_one('[data-section="print-header"]')
    text = header.get_text(" ")
    assert "IntelliDocs 2026.12.1" in text
    assert "2026-12-01 10:30" in text
    assert "awaiting review" in text
    assert "not a medical device" in text
    assert state_words("checks_passed") == "passed every check, not read by a person"
    assert state_words("verified") == "verified by a person"
    assert set(STATE) >= {"verified", "checks_passed", "needs_review", "failed"}


def test_a_citation_reads_page_and_lines():
    c = key("d01").observations[0].printed.citation
    one = c.model_copy(update={"first_line": 3, "last_line": 3, "page": 2})
    two = c.model_copy(update={"first_line": 3, "last_line": 4, "page": 2})
    assert citation_text(one) == "p2:3"
    assert citation_text(two) == "p2:3-4"


def summary_page() -> str:
    ins = [
        SummaryInput(
            document_id=f"id-{d}",
            name=f"{d}.pdf",
            uploaded_at=datetime(2026, 1, n + 1, tzinfo=timezone.utc),
            status="verified",
            record=key(d),
        )
        for n, d in enumerate(["d01", "d02", "d03"])
    ]
    return summary_html(build_facts(ins), Overview(None, "no_model"), generated_at=WHEN)


def test_the_printed_summary_says_each_documents_state_now():
    html = summary_page()
    out = summary_print_html(
        html,
        statuses={"id-d01": "verified", "id-d02": "checks_passed"},
        version="2026.12.1",
        printed_at=WHEN,
    )
    soup = BeautifulSoup(out, "html.parser")
    header = soup.select_one('[data-section="print-header"]')
    items = [li.get_text() for li in header.select("li")]
    assert len(items) == 3
    assert any(i.endswith("verified by a person") for i in items)
    assert any(i.endswith("passed every check, not read by a person") for i in items)
    assert any(i.endswith("no longer in the app") for i in items)
    # The rest of the page is the stored one.
    assert out.replace(str(header), "").replace("\n\n", "\n").count(
        "<cite"
    ) == html.count("<cite")
    with pytest.raises(ValueError):
        summary_print_html("<p>x</p>", statuses={}, version="v", printed_at=WHEN)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", TOKEN)
    return TestClient(service.app)


def test_the_print_routes_need_the_token_and_a_valid_page(client):
    h = {"X-Internal-Token": TOKEN}
    body = {
        "record": key("d01").model_dump(mode="json"),
        "status": "verified",
        "version": "dev",
        "printed_at": WHEN.isoformat(),
    }
    assert client.post("/internal/print-view/document", json=body).status_code == 401
    r = client.post("/internal/print-view/document", json=body, headers=h)
    assert r.status_code == 200 and "verified by a person" in r.json()["html"]
    bad = {**body, "record": {**body["record"], "pages": []}}
    assert (
        client.post("/internal/print-view/document", json=bad, headers=h).status_code
        == 422
    )

    s = {
        "html": summary_page(),
        "domain": "medical",
        "statuses": {},
        "version": "dev",
        "printed_at": WHEN.isoformat(),
    }
    assert client.post("/internal/print-view/summary", json=s).status_code == 401
    r = client.post("/internal/print-view/summary", json=s, headers=h)
    assert r.status_code == 200 and 'data-section="print-header"' in r.json()["html"]
    s["html"] = "<p>no</p>"
    assert (
        client.post("/internal/print-view/summary", json=s, headers=h).status_code
        == 422
    )
