"""
Documents uploaded to no case: the job's first state (domain, the hint's
expectation, placement, peers), the record write storing the domain, and
finish filing the document into its folder in the record's transaction.
See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

import json
import threading

import psycopg
import pytest

import document_jobs as jobs
import domains
from dataset.build import DATASET_DIR
from dataset.invoices import DATASET_DIR as INVOICES_DIR
from dataset_records import DOCS, expected_patient
from evals.finance_faultcheck import answer_key as invoice_key
from evals.finance_faultcheck import documents as invoices
from evals.finance_faultcheck import parse_of as invoice_parse
from observability.decisions import Decision, Evidence
from pipeline import filing, store
from pipeline import graph as pipeline_graph
from test_route_step import PRIMARY, prescription_replies

PATIENT = domains.get("medical").filing
VENDOR = domains.get("finance").filing

pytestmark = pytest.mark.db


# -------------------------------------------------------------------
# Rows
# -------------------------------------------------------------------
def an_account(db) -> tuple[str, str]:
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO organizations (name) VALUES ('Test Hospital')"
            " ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id"
        )
        (org,) = cur.fetchone()
        cur.execute(
            "INSERT INTO staff_users (org_id, email, full_name)"
            " VALUES (%s, 'up@hospital.test', 'Dr Test')"
            " ON CONFLICT (email) DO UPDATE SET full_name = EXCLUDED.full_name"
            " RETURNING id",
            (org,),
        )
        return str(org), str(cur.fetchone()[0])


def patient_folder(db, org: str, doc_id: str = "d02") -> str:
    p = expected_patient(doc_id)
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO folders (org_id, kind, domain, name, mrn, date_of_birth, sex)"
            " VALUES (%s, 'entity', 'medical', %s, %s, %s, %s) RETURNING id",
            (org, p.name, p.mrn, p.date_of_birth, p.sex),
        )
        folder = str(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO folder_names (folder_id, org_id, domain, key, name)"
            " VALUES (%s, %s, 'medical', %s, %s)",
            (folder, org, PATIENT.match_key(p.name), p.name),
        )
        return folder


def upload(db, path, *, hint=None, domain=None) -> str:
    org, user = an_account(db)
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (org_id, hint_folder_id, domain, uploaded_by,"
            " original_name, content_type, storage_path)"
            " VALUES (%s, %s, %s, %s, 'a', 'application/pdf', %s) RETURNING id",
            (org, hint, domain, user, str(path)),
        )
        return str(cur.fetchone()[0])


def prescription_file():
    return DATASET_DIR / DOCS["d02"]["file"]


def invoice_file(doc_id):
    return INVOICES_DIR / invoices()[doc_id]["file"]


def invoice_replies(doc_id) -> list[str]:
    key = invoice_key(doc_id)
    return [
        *("\n".join(p.lines) for p in key.pages),
        json.dumps({"document_type": key.document.type.value}),
        invoice_parse(key).model_dump_json(),
    ]


def document_row(db, document_id) -> tuple:
    with db.cursor() as cur:
        cur.execute(
            "SELECT domain, folder_id::text, placed FROM documents WHERE id = %s",
            (document_id,),
        )
        return cur.fetchone()


def decisions(db, document_id) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT kind, outcome, decided_by, target_id::text, evidence"
            " FROM decisions WHERE document_id = %s ORDER BY created_at, kind",
            (document_id,),
        )
        return cur.fetchall()


def user_route(db, document_id, domain, source=None):
    evidence = psycopg.types.json.Jsonb({"source": source} if source else {})
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO decisions (document_id, kind, outcome, decided_by, evidence)"
            " VALUES (%s, 'route', %s, 'user', %s)",
            (document_id, domain, evidence),
        )


def test_choice_survives_interruptions_until_the_replacement_commits(
    db, model_client, monkeypatch
):
    from test_route_step import _pages_only

    doc = upload(db, invoice_file("i12"), domain="other")
    old = _pages_only("other", ["line"]).model_dump(mode="json")
    db.execute(
        "INSERT INTO document_records(document_id, schema_version, record) VALUES (%s,1,%s)",
        (doc, psycopg.types.json.Jsonb(old)),
    )
    user_route(db, doc, "finance", "chosen")
    jobs.enqueue(db, doc)
    assert jobs.stop(db, doc) == "stopped"
    assert jobs.document_state(db, doc)["domain"] == "finance"

    for interrupt in ("stop", "failure", "success"):
        jobs.enqueue(db, doc, reprocess=True)
        job = jobs.claim_next(db, "A")
        model_client.replies[PRIMARY] = invoice_replies("i12")

        def interrupt_save(*args, **kwargs):
            if interrupt == "stop":
                jobs.stop(db, doc)
                return save(*args, **kwargs)
            raise RuntimeError("interrupted")

        save = store.save_record
        with monkeypatch.context() as patch:
            if interrupt != "success":
                patch.setattr(store, "save_record", interrupt_save)
            jobs.process(job, "A")
        record, status = db.execute(
            "SELECT record, status FROM document_records JOIN insights USING(document_id) WHERE document_id=%s",
            (doc,),
        ).fetchone()
        if interrupt == "success":
            assert document_row(db, doc)[0] == record["domain"] == "finance"
        else:
            assert status == ("stopped" if interrupt == "stop" else "failed")
            assert document_row(db, doc)[0] == "other" and record == old
            assert jobs.document_state(db, doc)["domain"] == "finance"


def test_interrupted_legacy_switch_does_not_poison_peers_or_rechecks(db):
    from test_route_step import _pages_only

    doc = upload(db, invoice_file("i12"), domain="finance")
    old = _pages_only("undecided", ["line"]).model_dump(mode="json")
    db.execute(
        "INSERT INTO document_records(document_id, schema_version, record) VALUES (%s,1,%s)",
        (doc, psycopg.types.json.Jsonb(old)),
    )
    db.execute(
        "INSERT INTO insights(document_id,status) VALUES (%s,'needs_review')", (doc,)
    )
    other = upload(db, invoice_file("i13"))
    assert not jobs.document_state(db, other).get("peers_by_domain", {}).get("finance")
    jobs.enqueue_recheck(db, doc, "filed")
    assert jobs.run_recheck(db, jobs.claim_next(db, "A"), "A") == []


# -------------------------------------------------------------------
# The first state
# -------------------------------------------------------------------
def test_a_hint_gives_the_patient_folder_s_details_and_leaves_the_domain_open(db):
    org, _ = an_account(db)
    folder = patient_folder(db, org)
    doc = upload(db, prescription_file(), hint=folder)

    state = jobs.document_state(db, doc)

    # The same expectation the patient record gave before folders.
    assert state["expected_patient"] == expected_patient("d02")
    assert state["domain"] == "undecided"
    assert state["placed"] == filing.HINT
    assert state["uploaded_by"] == "Dr Test"
    assert "case_peers" not in state


def test_no_hint_expects_nothing_and_files_by_the_printed_name(db):
    doc = upload(db, prescription_file())
    state = jobs.document_state(db, doc)
    assert state["expected_patient"] is None
    assert state["placed"] is None
    assert state["domain"] == "undecided"


def test_a_choice_ignores_an_incompatible_upload_hint(db):
    org, _ = an_account(db)
    doc = upload(db, invoice_file("i12"), hint=patient_folder(db, org))
    user_route(db, doc, "finance", "chosen")
    state = jobs.document_state(db, doc)
    assert (state["expected_patient"], state["placed"]) == (None, None)


def test_a_deleted_hint_folder_is_no_hint(db):
    org, _ = an_account(db)
    folder = patient_folder(db, org)
    doc = upload(db, prescription_file(), hint=folder)
    db.execute("UPDATE folders SET deleted_at = now() WHERE id = %s", (folder,))
    state = jobs.document_state(db, doc)
    assert (state["expected_patient"], state["placed"]) == (None, None)


def test_only_a_person_s_choice_names_the_domain(db):
    doc = upload(db, invoice_file("i11"))
    # The model's routing stored a domain, which the next run decides again.
    db.execute("UPDATE documents SET domain = 'finance' WHERE id = %s", (doc,))
    db.execute(
        "INSERT INTO decisions (document_id, kind, outcome, decided_by)"
        " VALUES (%s, 'route', 'finance', 'model')",
        (doc,),
    )
    assert jobs.document_state(db, doc)["domain"] == "undecided"
    user_route(db, doc, "finance", source="confirmed")
    state = jobs.document_state(db, doc)
    assert state["domain"] == "finance"
    # The run's route step names how the person decided, not an owner.
    assert state["domain_source"] == "confirmed"


def add_record(db, document_id, doc_id):
    from domains.finance.record import InvoiceRecord  # noqa: PLC0415

    key = invoice_key(doc_id)
    record = InvoiceRecord.model_validate(key.model_dump(mode="json")).model_copy(
        update={
            "document": key.document.model_copy(update={"document_id": document_id})
        }
    )
    db.execute(
        "INSERT INTO document_records (document_id, schema_version, record)"
        " VALUES (%s, %s, %s)",
        (document_id, record.schema_version, psycopg.types.json.Jsonb(
            record.model_dump(mode="json"))),
    )  # fmt: skip


def test_peers_are_the_organisation_s_documents_of_the_domain(db):
    earlier = upload(db, invoice_file("i12"), domain="finance")
    add_record(db, earlier, "i12")
    elsewhere = upload(db, prescription_file(), domain="medical")
    assert elsewhere
    doc = upload(db, invoice_file("i13"))

    state = jobs.document_state(db, doc)
    # Not routed yet: each pack's peers wait for the route step to pick one.
    assert "case_peers" not in state
    assert len(state["peers_by_domain"]["finance"]) == 1
    assert "medical" not in state["peers_by_domain"]  # its checks need none

    user_route(db, doc, "finance")
    state = jobs.document_state(db, doc)
    assert len(state["case_peers"]) == 1 and "peers_by_domain" not in state


@pytest.mark.parametrize(
    "placed, folder, hint, expected",
    [
        (False, None, None, None),
        (False, None, "h", "hint"),
        (True, "h", "h", "hint"),
        (True, "f", "h", "moved"),
        (True, "f", None, "moved"),
    ],
)
def test_the_placement_says_where_a_person_put_it(placed, folder, hint, expected):
    assert jobs.placement(placed=placed, folder_id=folder, hint_folder_id=hint) == (
        expected
    )


# -------------------------------------------------------------------
# A run: routed, the domain stored, filed
# -------------------------------------------------------------------
def test_a_hinted_prescription_is_routed_and_placed_in_its_patient_s_folder(
    db, model_client
):
    org, _ = an_account(db)
    folder = patient_folder(db, org)
    doc = upload(db, prescription_file(), hint=folder)
    model_client.replies[PRIMARY] = prescription_replies()

    final = pipeline_graph.run_document(jobs.document_state(db, doc))

    assert final["end_state"] == "checks_passed"
    assert document_row(db, doc) == ("medical", folder, True)
    route, file = decisions(db, doc)
    assert route[:3] == ("route", "medical", "rule")
    assert file[:4] == ("file", "folder", "user", folder)
    assert file[4] == {
        "entity": "patient", "source": "hint", "hint": True, "hint_applied": True
    }  # fmt: skip


def test_a_prescription_with_no_hint_opens_its_patient_s_folder_and_the_next_joins_it(
    db, model_client
):
    first = upload(db, prescription_file())
    model_client.replies[PRIMARY] = prescription_replies()
    pipeline_graph.run_document(jobs.document_state(db, first))

    domain, folder, placed = document_row(db, first)
    assert (domain, placed) == ("medical", False) and folder is not None
    name, kind = db.execute(
        "SELECT name, kind FROM folders WHERE id = %s", (folder,)
    ).fetchone()
    assert kind == "entity"
    assert PATIENT.match_key(name) == PATIENT.match_key(expected_patient("d02").name)
    assert decisions(db, first)[1][:4] == ("file", "new_folder", "rule", folder)

    second = upload(db, prescription_file())
    model_client.replies[PRIMARY] = prescription_replies()
    pipeline_graph.run_document(jobs.document_state(db, second))
    assert document_row(db, second) == ("medical", folder, False)
    assert decisions(db, second)[1][:4] == ("file", "folder", "rule", folder)


def test_a_hint_on_an_invoice_is_not_applied_and_it_files_by_its_vendor(
    db, model_client
):
    org, _ = an_account(db)
    folder = patient_folder(db, org)
    doc = upload(db, invoice_file("i12"), hint=folder)
    state = jobs.document_state(db, doc)
    assert state["placed"] == filing.HINT
    model_client.replies[PRIMARY] = invoice_replies("i12")

    pipeline_graph.run_document(state)

    domain, filed_into, placed = document_row(db, doc)
    assert (domain, placed) == ("finance", False)
    assert filed_into not in (None, folder)
    _, file = decisions(db, doc)
    assert file[:3] == ("file", "new_folder", "rule")
    assert file[4]["hint"] is True and file[4]["hint_applied"] is False


# -------------------------------------------------------------------
# apply_filing, the folder write itself
# -------------------------------------------------------------------
def decision_for(document_id) -> Decision:
    return Decision(
        document_id=document_id, kind="file", outcome="other", decided_by="rule"
    )


@pytest.mark.parametrize("outcome, key", [("unassigned", "unassigned"),
                                          ("other", "other")])  # fmt: skip
def test_no_name_and_no_pack_file_into_the_system_folders(db, outcome, key):
    doc = upload(db, prescription_file())
    filed = filing.Filed(outcome, "rule", Evidence())
    with db.transaction():
        got = store.apply_filing(db, decision_for(doc), filed, domain="medical")
    system = db.execute(
        "SELECT id::text FROM folders WHERE system_key = %s", (key,)
    ).fetchone()[0]
    assert (got.outcome, got.target_id) == (outcome, system)
    assert document_row(db, doc)[1:] == (system, False)


def test_two_documents_racing_to_the_same_new_name_make_one_folder(db, database_url):
    a = upload(db, invoice_file("i12"))
    b = upload(db, invoice_file("i13"))
    filed = filing.Filed(
        "new_folder", "rule", Evidence(entity="vendor"),
        display_name="Acme Traders", key="acme traders",
    )  # fmt: skip
    first = psycopg.connect(database_url)
    second = psycopg.connect(database_url)
    try:
        got_a = store.apply_filing(first, decision_for(a), filed, domain="finance")
        result = {}

        def other_run():
            result["b"] = store.apply_filing(
                second, decision_for(b), filed, domain="finance"
            )
            second.commit()

        t = threading.Thread(target=other_run)
        t.start()
        t.join(timeout=1.0)
        assert t.is_alive(), "the second run should wait on the first's key"
        first.commit()
        t.join(timeout=10)
        assert got_a.outcome == "new_folder"
        assert (result["b"].outcome, result["b"].target_id) == (
            "folder", got_a.target_id
        )  # fmt: skip
        assert (
            db.execute("SELECT count(*) FROM folders WHERE kind = 'entity'").fetchone()[
                0
            ]
            == 1
        )
    finally:
        first.close()
        second.close()
