"""
The graph's routing functions (pipeline/routing.py), one test per branch.
They are pure functions of the state, so no run, model or database.
"""

import pytest

from pipeline import routing
from pipeline.parts import PartResult
from pipeline.routing import MAX_PARSE_ATTEMPTS
from pipeline.state import PageImage
from domains.medical.record.document import PageTranscription
from domains.medical.record.printed import DocumentType
from domains.medical.validators import Finding, Severity, Validator

LAB, RX, OTHER = DocumentType.LAB_REPORT, DocumentType.PRESCRIPTION, DocumentType.OTHER


def image(n: int) -> PageImage:
    return PageImage(page=n, sha256="0" * 64, size_bytes=1, width=1, height=1)


def page(n: int) -> PageTranscription:
    return PageTranscription(page=n, lines=["x"])


def finding(severity: Severity) -> Finding:
    return Finding(validator=Validator.SOURCE_TEXT, severity=severity, message="m")


# -------------------------------------------------------------------
# transcribe and classify
# -------------------------------------------------------------------
def test_transcribe_again_while_a_page_is_left():
    state = {"pages": [image(1), image(2)], "transcriptions": [page(1)]}
    assert routing.after_transcribe(state) == "transcribe"


def test_route_once_every_page_is_transcribed():
    state = {"pages": [image(1), image(2)], "transcriptions": [page(2), page(1)]}
    assert routing.after_transcribe(state) == "route"


@pytest.mark.parametrize(
    "domain, expected",
    [("medical", "classify"), ("finance", "classify"), ("other", "validate"),
     ("undecided", "validate")],
)  # fmt: skip
def test_a_pack_s_document_is_classified_and_one_no_pack_reads_keeps_its_pages(
    domain, expected
):
    assert routing.after_route({"domain": domain}) == expected


@pytest.mark.parametrize("doc_type, expected",
                         [(LAB, "parse"), (RX, "parse"), (OTHER, "validate")])  # fmt: skip
def test_parsed_types_are_parsed_and_other_is_not(doc_type, expected):
    assert (
        routing.after_classify({"domain": "medical", "doc_type": doc_type}) == expected
    )


# -------------------------------------------------------------------
# after parse or repair
# -------------------------------------------------------------------
def answered(**state) -> dict:
    """A one-page lab report whose one part has a reply, plus `state`."""
    return {"domain": "medical", "doc_type": LAB, "transcriptions": [page(1)],
            "part_results": [PartResult(index=0)], **state}  # fmt: skip


def test_a_part_without_a_reply_is_parsed_next():
    state = {"domain": "medical", "doc_type": LAB, "transcriptions": [page(1), page(2)],
             "part_results": [PartResult(index=0)], "parse": None,
             "parse_attempts": 1}  # fmt: skip
    assert routing.after_parse(state) == "parse"


def test_a_parse_that_fit_is_validated():
    state = answered(parse=object(), parse_attempts=1)
    assert routing.after_parse(state) == "validate"


@pytest.mark.parametrize("attempts", range(1, MAX_PARSE_ATTEMPTS))
def test_a_failed_parse_is_repaired_while_attempts_are_left(attempts):
    state = answered(parse=None, parse_attempts=attempts, model_role="primary")
    assert routing.after_parse(state) == "repair"


def test_the_primary_s_last_failed_attempt_goes_to_the_fallback():
    state = answered(parse=None, parse_attempts=MAX_PARSE_ATTEMPTS,
                     model_role="primary")  # fmt: skip
    assert routing.after_parse(state) == "fallback"


def test_the_fallback_is_repaired_with_a_budget_of_its_own():
    state = answered(parse=None, parse_attempts=1, model_role="fallback")
    assert routing.after_parse(state) == "repair"


def test_giving_up_keeps_an_earlier_record():
    state = answered(parse=None, parse_attempts=MAX_PARSE_ATTEMPTS,
                     model_role="fallback", record_parsed=True)  # fmt: skip
    assert routing.after_parse(state) == "render"


def test_giving_up_without_any_record_builds_one_of_the_pages():
    state = answered(parse=None, parse_attempts=MAX_PARSE_ATTEMPTS,
                     model_role="fallback")  # fmt: skip
    assert routing.after_parse(state) == "validate"


# -------------------------------------------------------------------
# after validate
# -------------------------------------------------------------------
@pytest.mark.parametrize("severity", [Severity.FLAG, Severity.INFO])
def test_flags_and_info_go_on_without_a_repair(severity):
    state = {"record_parsed": True, "findings": [finding(severity)],
             "parse_attempts": 1, "model_role": "primary"}  # fmt: skip
    assert routing.after_validate(state) == "render"


def test_no_findings_go_on():
    assert routing.after_validate({"record_parsed": True, "findings": []}) == "render"


def test_an_error_is_repaired():
    state = {"record_parsed": True, "findings": [finding(Severity.ERROR)],
             "parse_attempts": 1, "model_role": "primary"}  # fmt: skip
    assert routing.after_validate(state) == "repair"


def test_an_error_left_by_the_primary_goes_to_the_fallback():
    state = {"record_parsed": True, "findings": [finding(Severity.ERROR)],
             "parse_attempts": MAX_PARSE_ATTEMPTS, "model_role": "primary"}  # fmt: skip
    assert routing.after_validate(state) == "fallback"


def test_an_error_left_by_the_fallback_goes_to_review_with_its_record():
    state = {"record_parsed": True, "findings": [finding(Severity.ERROR)],
             "parse_attempts": MAX_PARSE_ATTEMPTS, "model_role": "fallback"}  # fmt: skip
    assert routing.after_validate(state) == "render"


def test_a_record_of_pages_alone_is_never_sent_back():
    # Type other, or every parse failed: there is no parse to repair.
    state = {"record_parsed": False, "findings": [finding(Severity.ERROR)],
             "parse_attempts": 1, "model_role": "primary"}  # fmt: skip
    assert routing.after_validate(state) == "render"


def test_the_budget_is_the_first_parse_and_two_repairs():
    assert MAX_PARSE_ATTEMPTS == 3


def test_no_fallback_round_when_it_already_answered_every_attempt():
    # The primary was down throughout, so the fallback stood in for it.
    state = {"parse_attempts": MAX_PARSE_ATTEMPTS, "record_parsed": False}
    assert routing.retry(state) == "fallback"
    assert routing.retry({**state, "fallback_attempts": 2}) == "fallback"
    used_up = {**state, "fallback_attempts": MAX_PARSE_ATTEMPTS}
    assert routing.retry(used_up) == "validate"
    assert routing.retry({**used_up, "record_parsed": True}) == "render"
