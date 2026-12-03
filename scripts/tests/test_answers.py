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
