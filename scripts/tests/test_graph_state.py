"""
The graph's state: its starting values, the page-merging reducer, the
types the checkpointer may restore, and that every dataset record and its
findings come back from a checkpoint exactly as they went in.
"""

import importlib
import logging
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ValidationError

from dataset_records import DOC_IDS, PARSED_IDS, expected_patient, key, parse_of
from pipeline import checkpoints
from pipeline.state import (
    GraphState,
    PageImage,
    checkpoint_types,
    initial_state,
    merge_pages,
)
from domains.medical.record.document import PageTranscription
from domains.medical.record.printed import DocumentType
from domains.medical.validators import ExpectedPatient, validate

SRC_DIR = Path(__file__).resolve().parents[1] / "src"


def page(n: int, *lines: str) -> PageTranscription:
    return PageTranscription(page=n, lines=list(lines) or [f"page {n}"])


# -------------------------------------------------------------------
# Starting state
# -------------------------------------------------------------------
def test_a_run_starts_with_empty_results_on_the_primary_model():
    patient = ExpectedPatient(name="Dr Test")

    state = initial_state(
        "doc-1", file_path="/up/a.pdf", uploaded_by="Dr Test", expected_patient=patient
    )

    assert state == {
        "document_id": "doc-1",
        "file_path": "/up/a.pdf",
        "uploaded_by": "Dr Test",
        "expected_patient": patient,
        "transcriptions": [],
        "findings": [],
        "part_results": [],
        "parse_attempts": 0,
        "model_role": "primary",
    }


def test_the_document_id_is_kept_as_text():
    import uuid

    doc = uuid.uuid4()
    assert initial_state(doc)["document_id"] == str(doc)


def test_a_page_is_kept_without_its_image():
    image = PageImage(
        page=1, sha256="ab" * 32, size_bytes=1234, width=1654, height=2339
    )
    assert image.size_bytes == 1234

    with pytest.raises(ValidationError):
        PageImage(page=1, sha256="x", size_bytes=1, width=1, height=1, png=b"...")
    with pytest.raises(ValidationError):
        PageImage(page=0, sha256="x", size_bytes=1, width=1, height=1)


# -------------------------------------------------------------------
# Merging transcriptions
# -------------------------------------------------------------------
def test_new_pages_are_added_in_page_order():
    merged = merge_pages([page(2)], [page(3), page(1)])
    assert [p.page for p in merged] == [1, 2, 3]


def test_a_page_transcribed_again_replaces_the_old_one():
    merged = merge_pages([page(1, "old"), page(2, "keep")], [page(1, "new")])
    assert [(p.page, p.lines) for p in merged] == [(1, ["new"]), (2, ["keep"])]


@pytest.mark.parametrize(
    "current, update, expected",
    [(None, None, []), (None, [page(1)], [1]), ([page(1)], None, [1]), ([], [], [])],
)
def test_merging_handles_missing_sides(current, update, expected):
    assert [p.page for p in merge_pages(current, update)] == expected


def test_a_graph_merges_pages_returned_one_at_a_time():
    # One page per node call, as a transcribe loop or a repair would:
    # page 2, then page 1, then page 2 again.
    queue = [(2, "first reading"), (1, "page one"), (2, "second reading")]

    def transcribe(state):
        n, text = queue.pop(0)
        return {"transcriptions": [page(n, text)]}

    builder = StateGraph(GraphState)
    builder.add_node("transcribe", transcribe)
    builder.add_edge(START, "transcribe")
    builder.add_conditional_edges(
        "transcribe", lambda s: "transcribe" if queue else END
    )

    result = builder.compile().invoke(initial_state("doc-1"))

    assert [(p.page, p.lines) for p in result["transcriptions"]] == [
        (1, ["page one"]),
        (2, ["second reading"]),
    ]


# -------------------------------------------------------------------
# Checkpoint types
# -------------------------------------------------------------------
def test_the_allowlist_covers_nested_models_enums_and_dataclasses():
    types = set(checkpoint_types())

    assert {
        ("domains.medical.record.document", "DocumentRecord"),
        ("record.pages", "PageTranscription"),
        ("domains.medical.record.printed", "LabReportParse"),
        ("domains.medical.record.printed", "PrescriptionParse"),
        ("domains.medical.validators.findings", "Finding"),
        ("pipeline.state", "PageImage"),
        # nested in the ones above
        ("record.common", "Citation"),
        ("record.common", "Provenance"),
        ("domains.medical.record.document", "DateSource"),
        ("domains.medical.record.printed", "DocumentType"),
        ("record.findings", "Severity"),
        # a dataclass, and the date inside it is a builtin type
        ("domains.medical.validators.patient", "ExpectedPatient"),
    } <= types


def test_the_allowlist_covers_every_packs_state():
    types = set(checkpoint_types())

    assert {
        ("domains.finance.record", "InvoiceParse"),
        ("domains.finance.record", "InvoiceRecord"),
        ("domains.finance.record", "InvoiceType"),
        ("domains.finance.record", "PrintedAmount"),
        ("domains.finance.validators", "InvoiceFinding"),
        ("domains.finance.validators", "InvoicePeer"),
    } <= types


def test_a_checkpoint_saved_before_the_medical_pack_still_restores():
    """
    A checkpoint names each class by its module; one saved before the
    medical code moved into its pack names the old modules, which the
    reader still accepts and resolves to the moved classes.
    """
    from pipeline import checkpoints

    allowed = set(checkpoints.serializer()._allowed_msgpack_modules)

    for old, name in [
        ("record.document", "DocumentRecord"),
        ("record.document", "PageTranscription"),
        ("record.printed", "LabReportParse"),
        ("validators.findings", "Finding"),
        ("validators.findings", "Severity"),
        ("validators.patient", "ExpectedPatient"),
    ]:
        assert (old, name) in allowed
        assert hasattr(importlib.import_module(old), name), (old, name)
    # Only the module names are mapped: the old packages can't be imported.
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("validators")


def test_a_checkpoint_saved_under_the_invoice_pack_name_still_restores():
    """
    The finance pack was released as the invoice pack: a run saved then
    names its classes under domains.invoices and its domain "invoices".
    The reader resolves the old module names, gives the restored record
    the pack's name now, and the state's old domain still picks the pack.
    """
    import domains
    from evals import finance_faultcheck as finance

    serde = checkpoints.serializer()
    allowed = set(serde._allowed_msgpack_modules)
    for old, name in [
        ("domains.invoices.record", "InvoiceRecord"),
        ("domains.invoices.record", "InvoiceParse"),
        ("domains.invoices.validators", "InvoiceFinding"),
        ("domains.invoices.validators", "InvoicePeer"),
    ]:
        assert (old, name) in allowed
        assert hasattr(importlib.import_module(old), name), (old, name)

    record = finance.answer_key(next(iter(finance.documents())))
    # What an earlier build wrote: its classes under the old module, and
    # the old domain.
    module = importlib.import_module("domains.finance.record")
    classes = [
        c
        for c in vars(module).values()
        if isinstance(c, type) and c.__module__ == module.__name__
    ]
    try:
        for c in classes:
            c.__module__ = "domains.invoices.record"
        kind, old = serde.dumps_typed(
            {"record": record.model_copy(update={"domain": "invoices"})}
        )
    finally:
        for c in classes:
            c.__module__ = module.__name__
    assert b"domains.invoices.record" in old and b"domains.finance" not in old

    back = serde.loads_typed((kind, old))["record"]

    assert type(back) is type(record)
    assert back.domain == "finance"
    assert type(back.pages[0]) is type(record.pages[0])
    assert back.model_dump(mode="json") == record.model_dump(mode="json")
    assert domains.of_state({"domain": "invoices"}) is domains.get("finance")
    with pytest.raises(KeyError):
        domains.get("invoices")


def test_every_allowed_type_exists():
    for module, name in checkpoint_types():
        assert hasattr(importlib.import_module(module), name), (module, name)


def full_state(doc_id: str) -> dict:
    record = key(doc_id)
    return {
        **initial_state(doc_id, expected_patient=expected_patient(doc_id)),
        "doc_type": record.document.type,
        "pages_in_file": len(record.pages),
        "pages": [
            PageImage(page=p.page, sha256="0" * 64, size_bytes=1, width=1, height=1)
            for p in record.pages
        ],
        "transcriptions": record.pages,
        "parse": parse_of(record),
        "parse_error": None,
        "parse_attempts": 1,
        "record": record,
        "findings": validate(
            record, expected_patient=expected_patient(doc_id), today=date(2026, 11, 9)
        ),
        "insight_html": "<html></html>",
        "end_state": "needs_review",
        "error": None,
    }


@pytest.fixture
def serde_warnings(caplog):
    caplog.set_level(logging.WARNING, logger="langgraph")
    yield caplog
    assert [
        r.getMessage() for r in caplog.records if r.name.startswith("langgraph")
    ] == []


@pytest.mark.parametrize("doc_id", DOC_IDS)
def test_a_dataset_state_round_trips_through_the_serializer(doc_id, serde_warnings):
    state = full_state(doc_id)
    serde = checkpoints.serializer()

    back = serde.loads_typed(serde.dumps_typed(state))

    assert back == state
    assert type(back["record"]) is type(state["record"])
    assert type(back["doc_type"]) is DocumentType
    if doc_id in PARSED_IDS:
        assert type(back["parse"]) is type(state["parse"])
    assert all(type(f) is type(g) for f, g in zip(back["findings"], state["findings"]))
    assert isinstance(back["expected_patient"], ExpectedPatient)


class NotInTheState(BaseModel):
    value: str


def test_a_type_outside_the_state_is_not_restored(caplog):
    serde = checkpoints.serializer()
    caplog.set_level(logging.WARNING, logger="langgraph")

    back = serde.loads_typed(serde.dumps_typed({"x": NotInTheState(value="v")}))

    assert not isinstance(back["x"], NotInTheState)
    assert any("Blocked" in r.getMessage() for r in caplog.records)


def test_a_dataset_state_comes_back_from_a_postgres_checkpoint(
    db, database_url, serde_warnings
):
    doc_id = PARSED_IDS[0]
    state = full_state(doc_id)

    builder = StateGraph(GraphState)
    builder.add_node(
        "load", lambda s: {k: v for k, v in state.items() if k != "document_id"}
    )
    builder.add_edge(START, "load")
    builder.add_edge("load", END)
    config = {"configurable": {"thread_id": "state-test"}}

    with checkpoints.open_checkpointer(database_url) as saver:
        builder.compile(checkpointer=saver).invoke(initial_state(doc_id), config)
    with checkpoints.open_checkpointer(database_url) as saver:
        restored = builder.compile(checkpointer=saver).get_state(config).values

    assert restored == state


# -------------------------------------------------------------------
# Local only
# -------------------------------------------------------------------
# Every name LangSmith reads its tracing switch from, under both prefixes.
# Each one alone must be overridden, since any one of them set to "true"
# turns tracing on.
_TRACING_SWITCHES = [
    f"{prefix}_{name}"
    for prefix in ("LANGSMITH", "LANGCHAIN")
    for name in ("TRACING_V2", "TRACING")
]


@pytest.mark.parametrize("switch", [*_TRACING_SWITCHES, "all"])
def test_importing_the_pipeline_switches_langsmith_tracing_off(switch):
    on = _TRACING_SWITCHES if switch == "all" else [switch]
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LANGSMITH_", "LANGCHAIN_"))
    }
    env.update({name: "true" for name in on})
    env.update({"LANGSMITH_API_KEY": "not-a-key", "LANGCHAIN_API_KEY": "not-a-key",
                "LANGSMITH_ENDPOINT": "https://example.invalid"})  # fmt: skip
    code = (
        "import os, langsmith.utils as u, pipeline;"
        "from langchain_core.tracers.context import _tracing_v2_is_enabled as v2;"
        "print(u.tracing_is_enabled(), v2(),"
        " any(k in os.environ for k in ('LANGSMITH_API_KEY', 'LANGCHAIN_API_KEY',"
        " 'LANGSMITH_ENDPOINT')))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=SRC_DIR, env=env,
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert out.stdout.split() == ["False", "False", "False"]


def test_the_tracing_switch_is_on_without_the_pipeline():
    # Guards the test above: with these settings and without importing the
    # pipeline, LangSmith really would trace.
    env = {
        **os.environ,
        "LANGSMITH_TRACING_V2": "true",
        "LANGSMITH_API_KEY": "not-a-key",
    }
    code = "import langsmith.utils as u; print(u.tracing_is_enabled())"
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=SRC_DIR, env=env,
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert out.stdout.split() == ["True"]
