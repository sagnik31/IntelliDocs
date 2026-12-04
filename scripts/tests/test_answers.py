"""The shared answer checks of tools/answers.py and evals/answer_score.py."""

import pytest

from evals.answer_score import Expected, score
from tools.answers import Cite, Session, citations_in, unknown_numbers

DOC = "11111111-1111-1111-1111-111111111111"


@pytest.mark.parametrize(
    "text",
    [
        f"document:{DOC}",
        f"document:{DOC}#p2:7",
        f"document:{DOC}#p2:7-9",
        f"document:{DOC}#text-layer:p3:1-40",
        f"patient:{DOC}",
    ],
)
def test_a_citation_reads_back_as_written(text):
    (cite,) = citations_in(text)
    assert cite.text() == text


def _session() -> Session:
    s = Session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:4"],
            "result": {"items": [{"value": "13.2", "cite": f"document:{DOC}#p1:4"}]},
        },
        "raw",
    )
    return s


def test_a_citation_counts_as_returned_only_within_what_a_tool_returned():
    s = _session()
    assert s.returned(Cite("document", DOC, page=1, first=4, last=4))
    assert not s.returned(Cite("document", DOC, page=1, first=4, last=5))


def test_numbers_must_be_in_the_cited_lines():
    s = _session()
    assert unknown_numbers("q", f"Hb 13.2 (document:{DOC}#p1:4)", s) == []
    assert unknown_numbers("q", f"Hb 14.1 (document:{DOC}#p1:4)", s) == ["14.1"]


def test_a_value_answer_passes_when_located_and_correct():
    s = _session()
    s.names[DOC] = "cbc.pdf"
    got = score(
        "q", f"13.2 (document:{DOC}#p1:4)", s, Expected("13.2", "cbc.pdf", 1, (4, 4))
    )
    assert got.passed("value")


# -------------------------------------------------------------------
# A number's sign
# -------------------------------------------------------------------
@pytest.mark.parametrize(
    "text, expected",
    [
        ("Marker -5 U/L", {"-5"}),
        ("Marker −5 U/L", {"-5"}),  # Unicode minus
        ("Marker –5 U/L", {"-5"}),  # en dash used as a minus
        ("(-0.5)", {"-0.5"}),
        ("Base excess: -2", {"-2"}),
        ("-5 at the start", {"-5"}),
        ("Range 1-6", {"1-6"}),  # a range inside one token is unchanged
        ("Range 1 - 6", {"1", "6"}),
        ("Range 1 -6", {"1", "6"}),  # after a number, a dash is a range
        ("Range 3–5", {"3", "5"}),
        ("Dated 11-04-2025", {"11-04-2025"}),
    ],
)
def test_the_tokenizer_keeps_a_minus_sign_but_not_a_range_dash(text, expected):
    from summary.overview import numbers

    assert numbers(text) == expected


def _signed_session() -> Session:
    s = Session()
    s.add(
        {
            "citations": [f"document:{DOC}#p1:4"],
            "result": {"items": [{"value": "-5", "cite": f"document:{DOC}#p1:4"}]},
        },
        "raw",
    )
    return s


def test_a_dropped_or_added_sign_is_an_unknown_number():
    s = _signed_session()
    assert unknown_numbers("q", f"Marker 5 U/L (document:{DOC}#p1:4)", s) == ["5"]
    assert unknown_numbers("q", f"Marker -5 U/L (document:{DOC}#p1:4)", s) == []
    assert unknown_numbers("q", f"Marker −5 U/L (document:{DOC}#p1:4)", s) == []
    assert unknown_numbers("q", f"Hb -13.2 (document:{DOC}#p1:4)", _session()) == [
        "-13.2"
    ]
