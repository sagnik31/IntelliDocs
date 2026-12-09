"""
Patient-data protection: every column and log field has a data class,
redaction of what leaves the clinical stores, the cloud-call guard in
llm.chat, and the leak test: the whole dataset through the graph with the
fake model client, after which no dataset identifier is in a log line or a
telemetry column.
"""

import json
import re

import pytest

import llm
import providers
from dataset.build import DATASET_DIR
from dataset.content import DOCUMENTS, PATIENTS
from dataset_records import DOCS, expected_patient, key, part_replies
from db_rows import add_patient
from evals import redaction
from observability import context, data_classes, logs
from observability.data_classes import COLUMNS, LOG_FIELDS, OUTSIDE_CLINICAL, TELEMETRY
from observability.redact import PATIENT, VALUE, redact, redact_finding
from pipeline import graph as pipeline_graph
from pipeline import nodes
from pipeline.state import initial_state
from domains.medical.validators.patient import ExpectedPatient
from domains.medical.validators.source import check_source_text

PRIMARY, FALLBACK = llm.PRIMARY_MODEL, llm.FALLBACK_MODEL


# -------------------------------------------------------------------
# Data classes
# -------------------------------------------------------------------
def test_every_column_has_a_class_and_every_class_names_a_column(db):
    with db.cursor() as cur:
        cur.execute(
            "SELECT c.table_name, c.column_name FROM information_schema.columns c"
            " JOIN information_schema.tables t USING (table_schema, table_name)"
            " WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'"
        )
        found = set(cur.fetchall())
        cur.execute(
            "SELECT DISTINCT table_schema FROM information_schema.tables"
            " WHERE table_schema NOT IN ('public', 'pg_catalog', 'information_schema')"
        )
        schemas = {s for (s,) in cur.fetchall()}
    classified = {(t, c) for t, cols in COLUMNS.items() for c in cols}
    assert found - classified == set(), "columns without a data class"
    assert classified - found == set(), "classes for columns that don't exist"
    assert schemas <= set(data_classes.SCHEMAS)
    assert {k for cols in COLUMNS.values() for k in cols.values()} <= set(
        data_classes.CLASSES
    )


def test_every_log_field_has_a_class_that_may_leave_the_clinical_stores():
    assert set(LOG_FIELDS) == set(logs.LOG_FIELDS)
    assert set(LOG_FIELDS.values()) <= set(OUTSIDE_CLINICAL)


# -------------------------------------------------------------------
# Redaction
# -------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "known", "masked"),
    [
        (
            "Mrs. Meera Iyer does not match",
            ["Meera Iyer"],
            "Mrs. [PATIENT] does not match",
        ),
        ("printed MEERA  IYER", ["Meera Iyer"], "printed [PATIENT]"),
        ("Patient: Iyer, M.", ["Meera Iyer"], "Patient: [PATIENT], M."),
        ("Lab ID SD-25-092011", [], "Lab ID [ID]"),
        ("MRN SH-100231 on page 1", [], "MRN [ID] on page 1"),
        ("call 98765 43210 or +91 9876543210", [], "call [PHONE] or [PHONE]"),
        ("Aadhaar 2345 6789 0123", [], "Aadhaar [AADHAAR]"),
        ("ABHA 91-2345-6789-0123", [], "ABHA [ABHA]"),
        ("PAN ABCDE1234F", [], "PAN [PAN]"),
        ("mail a.b@example.test now", [], "mail [EMAIL] now"),
    ],
)
def test_identifiers_are_masked(text, known, masked):
    assert redact(text, known) == masked


@pytest.mark.parametrize(
    "text",
    [
        "Haemoglobin 13.2 g/dL not on line 4 (LC-02)",
        "run 3f2a9c1e-0b4d-4e6f-8a1b-123456789012 step 7",
        "ValueError: 4096 tokens at 1731487200123 ms",
        "TSH 2.5 mIU/L, 2025-06-01, ref 0.4-4.0",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert redact(text) == text


def test_a_finding_s_message_and_details_are_masked():
    finding = {
        "validator": "patient",
        "message": "printed Meera Iyer, expected Rohan Kulkarni",
        "details": {"printed": "Meera Iyer", "lines": "3", "same_as": "obs-2"},
    }
    out = redact_finding(finding, ["Meera Iyer", "Rohan Kulkarni"])
    assert out["message"] == f"printed {PATIENT}, expected {PATIENT}"
    # Detail values are what was read: only their keys stay, and an item id.
    assert out["details"] == {"printed": VALUE, "lines": VALUE, "same_as": "obs-2"}
    assert finding["message"].startswith("printed Meera")  # not changed in place


def _source_findings():
    """The source check's findings for a value and a quote not on their line."""
    record = key("d01")
    hb = next(o for o in record.observations if o.printed.test_name == "Haemoglobin")
    hb.printed.value_text = "17.91"
    hb.printed.citation.quote = "| Haemoglobin | 17.91 |"
    return [f.model_dump(mode="json") for f in check_source_text(record)], record


def test_a_finding_s_telemetry_copy_holds_no_value_or_line_text():
    findings, record = _source_findings()
    assert {f["field"] for f in findings} >= {"value_text", None}
    page = record.pages[0].lines
    for finding in findings:
        out = redact_finding(finding)
        text = json.dumps(out)
        assert "17.91" not in text
        assert "Haemoglobin" not in text
        assert not any(line.strip() and line in text for line in page)
        # The structure stays: which check, which item and field, where.
        for k in ("validator", "severity", "item_id", "field", "page", "lines"):
            assert out[k] == finding[k]
        assert set(out.get("details", {})) == set(finding["details"])


def test_a_finding_s_message_keeps_its_words_and_indexes():
    finding = {
        "message": "reference_ranges[1] '10-20 mg/dL' of o12 is 3 times the value 4.5",
    }
    assert redact_finding(finding)["message"] == (
        f"reference_ranges[1] {VALUE} of o12 is {VALUE} times the value {VALUE}"
    )
    finding = {"message": "printed hospital ID \"O'Neil-9\" is not the patient's 'X'"}
    assert redact_finding(finding)["message"] == (
        f"printed hospital ID {VALUE} is not the patient's {VALUE}"
    )


def test_redaction_recall_with_the_run_s_known_values_is_complete():
    result = redaction.measure()
    assert all(r["with_known"] == r["total"] for r in result.values())
    for kind in ("hospital_id", "phone", "aadhaar", "abha", "pan", "email"):
        assert result[kind]["patterns_only"] == result[kind]["total"], kind
    assert "| printed_name |" in redaction.report(result)


# -------------------------------------------------------------------
# The cloud-call guard
# -------------------------------------------------------------------
TEXT = [{"role": "user", "content": "Parse this."}]
IMAGE = [{"role": "user", "content": "Read this page.", "images": [b"png"]}]


@pytest.mark.parametrize(
    "model", ["gemini-2.5-flash", "gpt-4o", "claude-x", "gpt-oss:120b-cloud"]
)
def test_cloud_models_are_recognised(model):
    assert llm.is_cloud(model)


@pytest.mark.parametrize(
    "model",
    ["mistral-large-latest", "grok-4", "deepseek-chat", "openai/gpt-4o",
     "models/gemini-2.5-flash", "llama3:8b"],
)  # fmt: skip
def test_a_model_that_is_not_configured_is_treated_as_cloud(model):
    assert llm.is_cloud(model, environ={})


def test_local_and_listed_models():
    assert not llm.is_cloud("qwen3.5:4b", environ={})
    assert not llm.is_cloud("Gemma4:E2B", environ={})  # names ignore case
    assert llm.is_cloud(
        "qwen3.5:4b", environ={"INTELLIDOCS_CLOUD_MODELS": "x, QWEN3.5:4b"}
    )


@pytest.mark.parametrize(
    "host, local",
    [(None, True), ("", True), ("localhost", True), ("127.0.0.1:11434", True),
     ("http://127.0.0.2:8080", True), ("[::1]:11434", True), ("0.0.0.0", True),
     ("LOCALHOST", True), ("192.168.1.20", False), ("ollama.example.com", False),
     ("https://api.example.com:443", False), ("10.0.0.5:11434", False),
     ("localhost.example.com", False)],
)  # fmt: skip
def test_a_model_is_local_only_on_an_ollama_on_this_machine(host, local):
    environ = {} if host is None else {"OLLAMA_HOST": host}
    assert llm.is_local_host(llm.ollama_host(environ)) is local
    assert llm.is_cloud("qwen3.5:4b", environ=environ) is not local
    if local:
        llm.require_local_host(environ)
    else:
        with pytest.raises(llm.ModelHostError) as err:
            llm.require_local_host(environ)
        assert host not in str(err.value)


def test_a_remote_ollama_host_is_sent_only_synthetic_pages(model_client, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.20:11434")
    with pytest.raises(llm.ModelUnavailableError, match="not marked synthetic"):
        llm.chat(IMAGE, max_tokens=10)
    assert model_client.calls == []
    model_client.replies[llm.PRIMARY_MODEL] = ["read remotely"]
    with context.synthetic_documents():
        assert llm.chat(IMAGE, max_tokens=10) == "read remotely"


@pytest.fixture
def cloud_primary(monkeypatch, model_client):
    monkeypatch.setitem(llm._MODELS, "primary", "gemini-test")
    model_client.replies["gemini-test"] = ["from the cloud"]
    return model_client


def test_a_cloud_model_is_not_sent_a_document_not_marked_synthetic(cloud_primary):
    cloud_primary.replies[FALLBACK] = ["local"]
    assert llm.chat(TEXT, max_tokens=10) == "local"
    assert [c["model"] for c in cloud_primary.calls] == [FALLBACK]


def test_a_cloud_model_is_never_sent_a_real_page(cloud_primary, monkeypatch):
    monkeypatch.setitem(llm._MODELS, "fallback", "gemini-test")
    with pytest.raises(llm.ModelUnavailableError, match="not marked synthetic"):
        llm.chat(IMAGE, max_tokens=10)
    assert cloud_primary.calls == []


def test_a_synthetic_page_image_may_go_to_a_cloud_model(cloud_primary):
    with context.synthetic_documents():
        assert llm.chat(IMAGE, max_tokens=10) == "from the cloud"
    assert cloud_primary.calls[0]["messages"][0]["images"] == [b"png"]


def test_a_synthetic_dev_deployment_sends_any_document(cloud_primary, monkeypatch):
    monkeypatch.setenv("INTELLIDOCS_SYNTHETIC_DEPLOYMENT", "1")
    monkeypatch.setenv("INTELLIDOCS_ENV", "dev")
    assert llm.chat(IMAGE, max_tokens=10) == "from the cloud"
    monkeypatch.setenv("INTELLIDOCS_SYNTHETIC_DEPLOYMENT", "true")  # only "1" counts
    cloud_primary.replies[FALLBACK] = ["local"]
    assert llm.chat(TEXT, max_tokens=10) == "local"


@pytest.mark.parametrize(
    "environ, refused",
    [({"INTELLIDOCS_PRIMARY_PROVIDER": "nvidia"}, True),
     ({"INTELLIDOCS_FALLBACK_PROVIDER": "mistral"}, True),
     ({"INTELLIDOCS_PRIMARY_PROVIDER": "openai",
       "INTELLIDOCS_PRIMARY_BASE_URL": "http://127.0.0.1:8000/v1"}, False),
     ({"INTELLIDOCS_PRIMARY_PROVIDER": "openai",
       "INTELLIDOCS_PRIMARY_BASE_URL": "https://llm.example.com/v1"}, True),
     ({"INTELLIDOCS_FALLBACK_BASE_URL": "http://10.0.0.5:11434"}, True),
     ({"OLLAMA_HOST": "10.0.0.5", "INTELLIDOCS_SYNTHETIC_DEPLOYMENT": "1",
       "INTELLIDOCS_PRIMARY_PROVIDER": "nvidia"}, True),
     ({"OLLAMA_HOST": "10.0.0.5", "INTELLIDOCS_SYNTHETIC_DEPLOYMENT": "1",
       "INTELLIDOCS_ENV": "dev", "INTELLIDOCS_PRIMARY_PROVIDER": "nvidia"}, False)],
)  # fmt: skip
def test_the_service_starts_only_with_local_models_unless_synthetic(environ, refused):
    if refused:
        with pytest.raises(llm.ModelHostError) as err:
            llm.require_local_host(environ)
        assert "example.com" not in str(err.value)
        assert "10.0.0.5" not in str(err.value)
    else:
        llm.require_local_host(environ)


def test_a_provider_setting_that_cannot_be_read_stops_the_service():
    with pytest.raises(providers.ProviderConfigError, match="unknown provider"):
        llm.require_local_host({"INTELLIDOCS_PRIMARY_PROVIDER": "somewhere"})
    with pytest.raises(providers.ProviderConfigError):
        llm.require_local_host(
            {
                "INTELLIDOCS_SYNTHETIC_DEPLOYMENT": "1",
                "INTELLIDOCS_ENV": "dev",
                "INTELLIDOCS_PRIMARY_PROVIDER": "x",
            }
        )
    assert llm.is_cloud("qwen3.5:4b", environ={"INTELLIDOCS_PRIMARY_PROVIDER": "x"})


@pytest.mark.parametrize(
    "environ",
    [{"INTELLIDOCS_PRIMARY_PROVIDER": "nvidia"}, {"INTELLIDOCS_PRIMARY_PROVIDER": "gemini"},
     {"INTELLIDOCS_PRIMARY_PROVIDER": "nvidia",
      "INTELLIDOCS_PRIMARY_BASE_URL": "http://localhost:9999/v1"}],
)  # fmt: skip
def test_a_hosted_provider_is_cloud_even_on_a_local_address(environ):
    assert llm.is_cloud("qwen3.5:4b", environ=environ)
    assert not llm.is_cloud("gemma4:e2b", environ=environ)


def test_synthetic_text_may_go_to_a_cloud_model(cloud_primary):
    with context.synthetic_documents():
        assert llm.chat(TEXT, max_tokens=10) == "from the cloud"
    assert context.synthetic_only.get() is False


# -------------------------------------------------------------------
# The leak test
# -------------------------------------------------------------------
def dataset_identifiers() -> set[str]:
    values = set()
    for p in PATIENTS:
        values |= {p.name, p.mrn, p.dob.isoformat(), p.dob.strftime("%d/%m/%Y")}
    for d in DOCUMENTS:
        patient = key(d.id).patient
        if patient is not None:
            for field in ("name", "patient_id", "date_of_birth"):
                value = getattr(patient.printed, field)
                if value is not None:
                    values.add(value.text)
    # A name's parts too: "Iyer" alone still names her.
    parts = {w for v in list(values) for w in re.findall(r"[A-Za-z]{4,}", v)}
    return values | (parts - {"Mrs", "Miss", "Master"})


def replies(doc_id: str) -> list[str]:
    out = ["\n".join(p.lines) for p in key(doc_id).pages]
    out.append(json.dumps({"document_type": DOCS[doc_id]["type"]}))
    if DOCS[doc_id]["type"] != "other":
        out.extend(part_replies(doc_id))
    return out


def run_doc(db, doc_id, model_client, expected=None):
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (patient_id, original_name, content_type,"
            " storage_path) VALUES (%s, 'a', 'application/pdf', '/x') RETURNING id",
            (add_patient(db, f"{doc_id}-{len(model_client.calls)}@hospital.test"),),
        )
        document_id = str(cur.fetchone()[0])
    model_client.replies[PRIMARY] = replies(doc_id) * 3  # room for repairs
    model_client.replies[FALLBACK] = replies(doc_id) * 3
    state = initial_state(
        document_id,
        file_path=str(DATASET_DIR / DOCS[doc_id]["file"]),
        uploaded_by="Dr Test",
        expected_patient=expected or expected_patient(doc_id),
        domain="medical",
    )
    return pipeline_graph.run_document(state)["end_state"]


def telemetry_text(db) -> dict[str, str]:
    out = {}
    with db.cursor() as cur:
        for table, column in data_classes.columns_of(TELEMETRY):
            cur.execute(f'SELECT string_agg("{column}"::text, chr(10)) FROM {table}')
            out[f"{table}.{column}"] = cur.fetchone()[0] or ""
    return out


@pytest.fixture(autouse=False)
def fixed_today(monkeypatch):
    from datetime import date

    monkeypatch.setattr(nodes, "today", lambda: date(2026, 11, 9))


def test_no_dataset_identifier_reaches_a_log_or_a_telemetry_column(
    db, model_client, json_log, fixed_today
):
    ends = {d.id: run_doc(db, d.id, model_client) for d in DOCUMENTS}
    # A document uploaded for the wrong patient: its findings name both.
    wrong = ExpectedPatient(name=PATIENTS[1].name, mrn=PATIENTS[1].mrn)
    ends["d01-wrong"] = run_doc(db, "d01", model_client, expected=wrong)
    assert list(ends.values()).count("failed") == 0, ends

    with db.cursor() as cur:  # the wrong-patient finding was stored, masked
        cur.execute(
            "SELECT count(*) FROM pipeline_steps"
            " WHERE findings::text LIKE %s AND findings::text LIKE %s"
            " AND node = 'validate'",
            ('%"field": "name"%', f"%{VALUE}%"),
        )
        assert cur.fetchone()[0] >= 1

    needles = dataset_identifiers()
    places = {"logs": json_log.getvalue(), **telemetry_text(db)}
    leaks = {
        place: sorted(n for n in needles if n.lower() in text.lower())
        for place, text in places.items()
    }
    assert {p: n for p, n in leaks.items() if n} == {}


# -------------------------------------------------------------------
# Masking where a run is resumed, a job or summary fails, or a client logs
# -------------------------------------------------------------------
def test_a_finding_s_nested_details_are_masked():
    finding = {
        "message": "two patients",
        "details": {"parts": [{"name": "Meera Iyer"}, {"name": "Rohan Kulkarni"}],
                    "count": 2},
    }  # fmt: skip
    out = redact_finding(finding, ["Meera Iyer", "Rohan Kulkarni"])
    assert out["details"] == {
        "parts": [{"name": VALUE}, {"name": VALUE}],
        "count": 2,
    }


def test_a_graph_state_names_every_identifier_it_holds():
    from datetime import date

    record = key("d09")
    state = {
        "domain": "medical",
        "uploaded_by": "Dr Test",
        "expected_patient": ExpectedPatient(
            name="Asha Rao", mrn="MRN-1", date_of_birth=date(1970, 5, 1)
        ),
        "record": record,
    }
    found = set(nodes.state_identifiers(state))
    assert {"Dr Test", "Asha Rao", "MRN-1", "01/05/1970"} <= found
    assert record.patient.printed.name.text in found


def test_a_resumed_run_notes_the_identifiers_its_checkpoint_holds():
    from types import SimpleNamespace

    import document_jobs

    record = key("d09")
    saved = {
        "domain": "medical",
        "record": record,
        "end_state": "checks_passed",
        "uploaded_by": "Dr Test",
    }

    class Graph:
        def get_state(self, config):
            return SimpleNamespace(values=saved, next=())

    class Run:
        id = "run-1"
        identifiers: set = set()

        def add_identifiers(self, *values):
            self.identifiers |= {v for v in values if v}

    run = Run()
    assert document_jobs._invoke(Graph(), run, {}) is saved
    assert record.patient.printed.name.text in run.identifiers
    assert "Dr Test" in run.identifiers


def test_a_summary_failure_is_masked_with_the_patient_s_identifiers(db):
    import insights_service

    patient = add_patient(db, name="Meera Iyer", mrn="UHID-4471")
    with db.cursor() as cur:
        known = insights_service.owner_of("medical").identifiers(cur, patient)
    assert {"Meera Iyer", "UHID-4471"} <= set(known)
    assert redact("no record for Meera Iyer (UHID-4471)", known) == (
        f"no record for {PATIENT} ({PATIENT})"
    )


def test_http_clients_log_no_request_urls():
    # httpx logs "GET .../patients?q=Asha+Rao" at INFO: warnings only.
    import logging

    before = {n: logging.getLogger(n).level for n in logs.QUIET_LOGGERS}
    try:
        logs.configure_logging(console=False)
        for name in logs.QUIET_LOGGERS:
            assert not logging.getLogger(name).isEnabledFor(logging.INFO)
            assert logging.getLogger(name).isEnabledFor(logging.WARNING)
    finally:
        for name, level in before.items():
            logging.getLogger(name).setLevel(level)
