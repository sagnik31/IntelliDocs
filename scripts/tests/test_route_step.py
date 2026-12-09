"""
The route step in the graph (pipeline/nodes.py, route_document): a state
that names its case's domain passes through as a person's decision; one
routed by the pipeline is decided by the packs' rules, else by the
embedding step, else left for a person. Either way the decision is written
to the trail in the step, the run takes the pack that reads the document,
and a document no pack reads keeps its pages (the pages-only stand-in) and
raises the routing signal its route calls for.
"""

import json
from pathlib import Path

import ollama
import pytest

import domains
import llm
from dataset.build import DATASET_DIR
from dataset_records import DOCS, expected_patient, key, parse_of
from db_rows import add_patient
from observability import versions
from observability.decisions import MIXED, Evidence
from pipeline import graph as pipeline_graph
from pipeline import route, signals
from pipeline.state import initial_state
from record.common import ItemStatus, Provenance
from record.pages import PageTranscription
from record.pages_only import PagesOnlyRecord, PagesOnlySource

PRIMARY = llm.PRIMARY_MODEL
EVALS = Path(__file__).resolve().parents[1] / "evals"
ROUTING = EVALS / "routing"


def _entry(doc_id: str) -> dict:
    manifest = json.loads((ROUTING / "manifest.json").read_text(encoding="utf-8"))
    return next(e for e in manifest["documents"] if e["id"] == doc_id)


def routing_pages(doc_id: str) -> list[str]:
    """The routing set's transcription of a document, one reply per page."""
    md = (EVALS / _entry(doc_id)["transcription"]).read_text(encoding="utf-8")
    parts = md.split("<!-- page ")[1:]
    return [p.split("-->\n", 1)[1].rstrip("\n") for p in parts]


@pytest.fixture
def document(db):
    """A documents row and the state that runs it, routed or with its domain."""

    def make(path: Path, *, domain: str, expected=None) -> dict:
        with db.cursor() as cur:
            cur.execute(
                "INSERT INTO documents (patient_id, original_name, content_type,"
                " storage_path) VALUES (%s, 'a', 'application/pdf', '/x')"
                " RETURNING id",
                (add_patient(db),),
            )
            document_id = str(cur.fetchone()[0])
        return initial_state(
            document_id,
            file_path=str(path),
            uploaded_by="Dr Test",
            expected_patient=expected,
            domain=domain,
        )

    return make


def prescription(document, *, domain: str) -> dict:
    return document(
        DATASET_DIR / DOCS["d02"]["file"],
        domain=domain,
        expected=expected_patient("d02"),
    )


def letter(document, *, domain: str = route.UNDECIDED) -> dict:
    return document(EVALS / _entry("r11")["file"], domain=domain)


def prescription_replies() -> list[str]:
    return [
        *["\n".join(p.lines) for p in key("d02").pages],
        json.dumps({"document_type": DOCS["d02"]["type"]}),
        parse_of(key("d02")).model_dump_json(),
    ]


def run_row(db, document_id) -> dict:
    with db.cursor() as cur:
        cur.execute(
            "SELECT id::text, end_state, pack, pack_version, schema_hash"
            " FROM pipeline_runs WHERE document_id = %s",
            (document_id,),
        )
        names = [c.name for c in cur.description]
        return dict(zip(names, cur.fetchone()))


def steps(db, run_id) -> list[str]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT node FROM pipeline_steps WHERE run_id = %s ORDER BY seq", (run_id,)
        )
        return [r[0] for r in cur.fetchall()]


def decisions(db, document_id) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT d.outcome, d.decided_by, d.evidence, s.node FROM decisions d"
            " JOIN pipeline_steps s ON s.id = d.step_id"
            " WHERE d.document_id = %s AND d.kind = 'route' ORDER BY d.created_at",
            (document_id,),
        )
        return cur.fetchall()


def audit_actions(db, document_id) -> list[str]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT action FROM audit_events WHERE target_id = %s ORDER BY id",
            (document_id,),
        )
        return [r[0] for r in cur.fetchall()]


def saved(db, document_id) -> dict:
    with db.cursor() as cur:
        cur.execute(
            "SELECT record FROM document_records WHERE document_id = %s",
            (document_id,),
        )
        return cur.fetchone()[0]


# -------------------------------------------------------------------
# A domain the state names: a person's decision, passed through
# -------------------------------------------------------------------
def test_a_case_s_domain_passes_through_as_the_owner_s_decision(
    db, document, model_client
):
    state = prescription(document, domain=domains.MEDICAL)
    model_client.replies[PRIMARY] = prescription_replies()

    final = pipeline_graph.run_document(state)

    assert final["end_state"] == "checks_passed"
    row = run_row(db, state["document_id"])
    assert steps(db, row["id"]) == [
        "open", "transcribe", "route", "classify", "parse", "validate", "render",
        "finish",
    ]  # fmt: skip
    [(outcome, by, evidence, node)] = decisions(db, state["document_id"])
    assert (outcome, by, node) == ("medical", "user", "route")
    # Where it came from, and what the rules would have said.
    assert evidence["source"] == "owner"
    assert evidence["rules_outcome"] == "medical"
    assert all(r.startswith("medical.") or r.startswith("finance.")
               for r in evidence["rules"])  # fmt: skip
    # A person's decision in a run writes no audit row of its own.
    assert "document_routed" not in audit_actions(db, state["document_id"])
    assert final["route"].decided_by == "user"
    assert row["pack"] == "medical"
    # The route adds no model call: pages, classify, parse.
    assert len(model_client.calls) == len(key("d02").pages) + 2


def test_a_domain_a_person_chose_as_other_keeps_its_pages(db, document, model_client):
    state = letter(document, domain="other")
    model_client.replies[PRIMARY] = routing_pages("r11")

    final = pipeline_graph.run_document(state)

    row = run_row(db, state["document_id"])
    assert steps(db, row["id"]) == [
        "open", "transcribe", "route", "validate", "render", "finish",
    ]  # fmt: skip
    [(outcome, by, evidence, _)] = decisions(db, state["document_id"])
    assert (outcome, by, evidence["source"]) == ("other", "user", "owner")
    assert final["end_state"] == "checks_passed"
    assert final["signals"] == []
    record = domains.load_record(saved(db, state["document_id"]))
    assert isinstance(record, PagesOnlyRecord) and record.domain == "other"
    assert record.document.provenance.status is ItemStatus.VALIDATED
    assert row["pack"] == "other"
    assert len(model_client.calls) == len(routing_pages("r11"))


# -------------------------------------------------------------------
# Routed by the pipeline
# -------------------------------------------------------------------
def test_a_routed_prescription_is_decided_by_rule_and_parsed_as_before(
    db, document, model_client
):
    state = prescription(document, domain=route.UNDECIDED)
    model_client.replies[PRIMARY] = prescription_replies()

    final = pipeline_graph.run_document(state)

    assert final["end_state"] == "checks_passed"
    assert final["domain"] == "medical"
    [(outcome, by, evidence, _)] = decisions(db, state["document_id"])
    assert (outcome, by) == ("medical", "rule")
    assert evidence["scores"]["medical"] >= route.RULE_THRESHOLD
    assert "document_routed" in audit_actions(db, state["document_id"])
    # The run started undecided and took the pack the route chose.
    row = run_row(db, state["document_id"])
    assert row["pack"] == "medical"
    assert row["pack_version"] == domains.get("medical").version
    assert row["schema_hash"] == versions.output_schema_hash("medical")
    # No routing signal for a domain decided by rule.
    assert not {"LC-30", "LC-31", "LC-33"} & {h.signal for h in final["signals"]}
    assert len(model_client.calls) == len(key("d02").pages) + 2


def test_a_letter_the_rules_cannot_place_waits_for_a_person(db, document, model_client):
    state = letter(document)
    # The router model is not installed: the document waits for a person.
    model_client.embeddings = [ollama.ResponseError("model not found", 404)]
    model_client.replies[PRIMARY] = routing_pages("r11")

    final = pipeline_graph.run_document(state)

    row = run_row(db, state["document_id"])
    assert steps(db, row["id"]) == [
        "open", "transcribe", "route", "validate", "render", "finish",
    ]  # fmt: skip
    [(outcome, by, _, _)] = decisions(db, state["document_id"])
    assert (outcome, by) == ("undecided", "rule")
    assert final["end_state"] == "needs_review"
    assert [h.signal for h in final["signals"]] == ["LC-33"]
    record = domains.load_record(saved(db, state["document_id"]))
    assert isinstance(record, PagesOnlyRecord) and record.domain == "undecided"
    assert record.document.provenance.status is ItemStatus.LOW_CONFIDENCE
    assert "could not be decided" in final["insight_html"]
    assert "LC-33" in final["insight_html"]
    assert row["pack"] == "undecided"
    # Transcription only: nothing is classified or parsed.
    assert len(model_client.calls) == len(routing_pages("r11"))


def test_pages_of_different_domains_wait_as_mixed(
    db, document, model_client, monkeypatch
):
    real = route.decide

    def mixed(read, **kw):
        found = real(read, **kw)
        return route.RouteDecision(MIXED, route.RULE, found.evidence)

    monkeypatch.setattr(route, "decide", mixed)
    state = letter(document)
    # The router model is not installed: the document waits for a person.
    model_client.embeddings = [ollama.ResponseError("model not found", 404)]
    model_client.replies[PRIMARY] = routing_pages("r11")

    final = pipeline_graph.run_document(state)

    [(outcome, by, _, _)] = decisions(db, state["document_id"])
    assert (outcome, by) == ("mixed", "rule")
    assert final["domain"] == "undecided"
    assert [h.signal for h in final["signals"]] == ["LC-31"]
    assert final["end_state"] == "needs_review"


def test_a_domain_the_embedding_model_chose_is_confirmed_by_a_person(
    db, document, model_client, monkeypatch
):
    chosen = route.RouteDecision(
        "other",
        route.MODEL,
        Evidence(model="router-test", margin=0.2, margin_threshold=0.1),
    )
    monkeypatch.setattr(route, "embedder", lambda: lambda text: chosen)
    state = letter(document)
    model_client.replies[PRIMARY] = routing_pages("r11")

    final = pipeline_graph.run_document(state)

    [(outcome, by, evidence, _)] = decisions(db, state["document_id"])
    assert (outcome, by, evidence["model"]) == ("other", "model", "router-test")
    assert "document_routed" in audit_actions(db, state["document_id"])
    assert final["domain"] == "other"
    assert [h.signal for h in final["signals"]] == ["LC-30"]
    assert final["end_state"] == "needs_review"


# -------------------------------------------------------------------
# The pieces
# -------------------------------------------------------------------
def test_route_hits_follow_the_route():
    def hits(outcome, by):
        found = route.Routed(outcome=outcome, decided_by=by)
        return [h.signal for h in signals.route_hits(found)]

    assert signals.route_hits(None) == []
    assert hits("medical", "rule") == []
    assert hits("finance", "user") == []
    assert hits("other", "rule") == []
    assert hits("medical", "model") == ["LC-30"]
    assert hits("mixed", "rule") == ["LC-31"]
    assert hits("undecided", "rule") == ["LC-33"]
    assert hits("undecided", "model") == ["LC-33"]
    assert all(signals.SIGNALS[s].routes for s in ("LC-30", "LC-31", "LC-33"))


def test_the_state_s_domain_after_routing():
    assert route.state_domain("medical") == "medical"
    assert route.state_domain("finance") == "finance"
    assert route.state_domain("other") == "other"
    assert route.state_domain("mixed") == "undecided"
    assert route.state_domain("undecided") == "undecided"


def _pages_only(domain: str, lines: list[str]) -> PagesOnlyRecord:
    return PagesOnlyRecord(
        domain=domain,
        document=PagesOnlySource(
            document_id="d",
            page_count=1,
            has_text_layer=False,
            provenance=Provenance(node="finish", run_id="r"),
        ),  # fmt: skip
        pages=[PageTranscription(page=1, lines=lines)],
    )


def test_the_stand_in_shows_numbered_escaped_lines_and_why_it_waits():
    stand_in = domains.get("undecided")
    record = _pages_only("undecided", ["<b>Dear</b> parents", ""])
    stand_in.apply_signals(record, [signals.SignalHit(signal="LC-33")])

    html = stand_in.render(record, parsed=False)

    assert "&lt;b&gt;Dear&lt;/b&gt; parents" in html and "<b>Dear" not in html
    assert '<span class="muted">1</span>' in html
    assert '<span class="muted">2</span>' in html
    assert "LC-33: The domain could not be decided; choose it." in html
    assert record.document.provenance.status is ItemStatus.LOW_CONFIDENCE
    assert list(record.items()) == []


def test_the_stand_in_s_signals_are_the_page_hits_alone():
    stand_in = domains.get("other")
    hits = stand_in.collect_signals(
        capped_pages=[1], empty_pages=[2], truncated_pages=[], marker_pages=[3],
        classify_disagree=True, repairs=2, breaker_switches=[],
    )  # fmt: skip
    assert [h.signal for h in hits] == ["LC-02", "LC-02", "LC-21"]


def test_the_stand_in_masks_whatever_any_pack_would():
    state = {"uploaded_by": "Dr Test", "expected_patient": expected_patient("d02")}
    stand_in = domains.get("undecided")
    found = set(stand_in.expected_identifiers(state))
    for pack in domains.packs().values():
        assert set(pack.expected_identifiers(state)) <= found


def test_a_pages_only_record_must_number_its_pages():
    with pytest.raises(ValueError):
        PagesOnlyRecord(
            domain="other",
            document=PagesOnlySource(
                document_id="d", page_count=1, has_text_layer=False
            ),
            pages=[PageTranscription(page=2, lines=[])],
        )
