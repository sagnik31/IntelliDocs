"""
Summaries per folder: a patient's or a vendor's folder has its summary,
stored in folder_summaries and built by the core's summary job from the
documents filed in it, by the patient summary's rules. Moving a document
into or out of a folder, deleting a document and deleting the folder clear
the page; a custom or system folder has no summary. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

import insights_service as service
import llm
from db_rows import add_case
from evals.finance_faultcheck import answer_key
from test_folder_summary import add_invoice
from test_new_model_jobs import an_account, patient_folder, upload
from test_service_logging import line_with

pytestmark = pytest.mark.db
TOKEN = "test-internal-token"
FINANCE = service.folder_owner("finance")


def vendor_folder(db, name="Lotus Print House") -> str:
    org, _ = an_account(db)
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO folders (org_id, kind, domain, name) VALUES"
            " (%s, 'entity', 'finance', %s) RETURNING id",
            (org, name),
        )
        return str(cur.fetchone()[0])


def filed_invoice(db, folder, doc_id, status="checks_passed") -> str:
    doc = upload(db, f"/x/{doc_id}", domain="finance")
    record = answer_key(doc_id).model_copy(deep=True)
    record.document.document_id = doc
    with db.cursor() as cur:
        cur.execute("UPDATE documents SET folder_id = %s WHERE id = %s", (folder, doc))
        cur.execute(
            "INSERT INTO insights (document_id, status) VALUES (%s, %s)", (doc, status)
        )
        cur.execute(
            "INSERT INTO document_records (document_id, schema_version, record)"
            " VALUES (%s, 1, %s)",
            (doc, Jsonb(record.model_dump(mode="json"))),
        )
    return doc


def summary(db, folder):
    with db.cursor() as cur:
        cur.execute(
            "SELECT html, status, error, rerun_requested FROM folder_summaries"
            " WHERE folder_id = %s",
            (folder,),
        )
        return cur.fetchone() or (None, None, None, None)


def build(folder, owner=FINANCE):
    claim = service.claim_summary(owner, folder)
    assert claim is not None
    service.run_summary(owner, folder, claim)


def test_a_vendor_folder_summary_is_built_from_the_invoices_filed_in_it(
    db, model_client, json_log
):
    folder = vendor_folder(db)
    elsewhere = vendor_folder(db, "Another vendor")
    for doc_id in ("i02", "i06"):
        filed_invoice(db, folder, doc_id)
    filed_invoice(db, elsewhere, "i01")
    model_client.replies[llm.PRIMARY_MODEL] = ["x"] * 4

    build(folder)

    html, status, error, _ = summary(db, folder)
    assert (status, error) == ("completed", None)
    soup = BeautifulSoup(html, "html.parser")
    assert len(soup.select('[data-section="invoices"] tbody tr')) == 2
    assert line_with(json_log, "summary_completed")["folder_id"] == folder


def test_a_folder_reads_the_same_inputs_a_case_did(db):
    """The page builders are unchanged, so the same documents read the same."""
    folder = vendor_folder(db)
    case = add_case(db)
    for doc_id in ("i02", "i06"):
        filed_invoice(db, folder, doc_id)
        add_invoice(db, case, doc_id)
    pack = FINANCE.pack().summary

    def shape(inputs):
        return [(i.status, i.record.model_dump(exclude={"document"})) for i in inputs]

    assert shape(pack.load_folder_inputs(db, folder)) == shape(
        pack.load_inputs(db, case)
    )


def test_moving_a_document_clears_both_folders_and_the_refresh_rebuilds(
    db, model_client
):
    a, b = vendor_folder(db), vendor_folder(db, "Another vendor")
    moved = filed_invoice(db, a, "i02")
    filed_invoice(db, a, "i06")
    filed_invoice(db, b, "i01")
    model_client.replies[llm.PRIMARY_MODEL] = ["x"] * 8
    build(a)
    build(b)
    with db.cursor() as cur:
        cur.execute("UPDATE documents SET folder_id = %s WHERE id = %s", (b, moved))
    assert summary(db, a)[0] is None and summary(db, b)[0] is None
    assert service.refresh_stale_summary() is True
    assert service.refresh_stale_summary() is True
    rows = {
        f: len(
            BeautifulSoup(summary(db, f)[0], "html.parser").select(
                '[data-section="invoices"] tbody tr'
            )
        )
        for f in (a, b)
    }
    assert rows == {a: 1, b: 2}
    assert service.refresh_stale_summary() is False


def test_a_move_during_a_build_makes_it_build_once_more(db):
    a, b = vendor_folder(db), vendor_folder(db, "Another vendor")
    moved = filed_invoice(db, a, "i02")
    assert service.claim_summary(FINANCE, a) is not None
    with db.cursor() as cur:
        cur.execute("UPDATE documents SET folder_id = %s WHERE id = %s", (b, moved))
    assert summary(db, a) == (None, "processing", None, True)


def test_deleting_a_document_or_the_folder_clears_its_summary(db, model_client):
    folder = vendor_folder(db)
    doc = filed_invoice(db, folder, "i02")
    filed_invoice(db, folder, "i06")
    model_client.replies[llm.PRIMARY_MODEL] = ["x"] * 4
    build(folder)
    with db.cursor() as cur:
        cur.execute("UPDATE documents SET deleted_at = NOW() WHERE id = %s", (doc,))
    assert summary(db, folder)[0] is None
    assert service.refresh_stale_summary() is True
    assert summary(db, folder)[0] is not None
    with db.cursor() as cur:
        cur.execute("UPDATE folders SET deleted_at = NOW() WHERE id = %s", (folder,))
    assert summary(db, folder)[:2] == (None, "completed")
    assert service.claim_summary(FINANCE, folder) is None


def test_only_an_entity_folder_of_the_pack_has_a_summary(db):
    org, _ = an_account(db)
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO folders (org_id, kind, name) VALUES (%s, 'custom', 'Tax')"
            " RETURNING id",
            (org,),
        )
        custom = str(cur.fetchone()[0])
    patient = patient_folder(db, org)
    assert service.claim_summary(FINANCE, custom) is None
    assert service.claim_summary(FINANCE, patient) is None  # another pack's
    assert service.claim_summary(service.folder_owner("medical"), patient)
    with pytest.raises(KeyError):
        service.folder_owner("other")


def test_a_request_with_a_folder_id_builds_the_folder_summary(db, monkeypatch):
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", TOKEN)
    started = []
    monkeypatch.setattr(
        service, "run_summary", lambda o, i, c, **kw: started.append((o.table, i))
    )
    folder = vendor_folder(db)
    client = TestClient(service.app)
    reply = client.post(
        "/internal/generate-summary",
        json={"domain": "finance", "owner_id": folder},
        headers={"X-Internal-Token": TOKEN},
    )
    assert reply.json() == {"status": "accepted"}
    assert started == [("folder_summaries", folder)]


def test_a_folder_summary_failure_is_masked_with_its_names(db):
    folder = vendor_folder(db)
    filed_invoice(db, folder, "i02")
    vendor = answer_key("i02").vendor.printed.name.text
    with db.cursor() as cur:
        known = FINANCE.identifiers(cur, folder)
    assert vendor in known and "Lotus Print House" in known
    org, _ = an_account(db)
    patient = patient_folder(db, org)
    with db.cursor() as cur:
        known = service.folder_owner("medical").identifiers(cur, patient)
    assert known  # the folder's name and details
