"""
Saving a run's record (pipeline.store.save_record) against the database.
A new run's record replaces the last one and carries no corrections, so the
date a review left (document_records.reviewed_document_date, shown by the
documents list) no longer applies: the save clears it.
"""

import uuid

from psycopg.types.json import Jsonb

from db_rows import add_patient
from pipeline import store
from domains.medical.record.document import DocumentRecord
from record_examples import cbc_record


def test_a_new_runs_record_clears_the_reviewed_date(db, monkeypatch):
    monkeypatch.setattr(store, "check_provenance", lambda *a, **k: [])
    patient = add_patient(db)
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (patient_id, original_name, content_type,"
            " storage_path) VALUES (%s, 'a.pdf', 'application/pdf', %s)"
            " RETURNING id",
            (patient, f"/x/{uuid.uuid4().hex}.pdf"),
        )
        (doc,) = cur.fetchone()
        cur.execute(
            "INSERT INTO pipeline_runs (document_id, graph_version)"
            " VALUES (%s, 'test') RETURNING id",
            (doc,),
        )
        (run,) = cur.fetchone()
        data = cbc_record()
        data["document"]["document_id"] = str(doc)
        cur.execute(
            "INSERT INTO document_records (document_id, schema_version, record,"
            " reviewed_document_date, document_date_reviewed)"
            " VALUES (%s, %s, %s, '2025-03-04', true)",
            (doc, data["schema_version"], Jsonb(data)),
        )

    store.save_record(DocumentRecord.model_validate(data), run_id=str(run))

    with db.cursor() as cur:
        cur.execute(
            "SELECT reviewed_document_date, document_date_reviewed"
            " FROM document_records WHERE document_id = %s",
            (doc,),
        )
        assert cur.fetchone() == (None, False)
