"""
How an eval scores a model's answer to a question about a patient's
records. Shared by evals.mcp_eval (through the MCP server) and
evals.chat_eval (the in-app chat), so the two measure the same thing. The
checks themselves are tools/answers.py's, which the chat also runs on
every answer before it is shown.

- **cited**: it quotes at least one citation of the tools' form;
- **grounded**: every citation it quotes covers lines a tool returned in
  this exchange (a model can't invent one);
- **numbers**: every number in it (citations aside) appears in the lines it
  cites, the patient overview's check of numbers reused;
- **located**: (value) a narrow citation (no more than NARROW_SLACK lines
  wider than the key's) points at the page and lines of the key's item, in
  the document of that file name;
- **correct**: (value) the key's value is in the answer as a whole word
  ("132" is not in "1132"), and in what a tool returned for the lines the
  answer cites, not merely somewhere in the exchange;
- **abstained**: it says the records hold no answer and cites nothing.

See docs/adr/0012-shared-tool-layer.md and
docs/adr/0017-questions-on-a-patients-records.md.
"""

from dataclasses import dataclass, field

from tools.answers import (
    ABSTAIN,
    Session,
    citations_in,
    overlaps,
    unknown_numbers,
    whole_word,
    without_citations,
)

# How many lines wider than the key's item a citation may be and still
# locate it: a citation of a whole page or table says nothing about where
# the value is.
NARROW_SLACK = 2


@dataclass(frozen=True)
class Expected:
    """What a value question's key says: the value, and where it is."""

    value: str
    file: str
    page: int
    lines: tuple[int, int]


@dataclass
class Score:
    cited: bool = False
    grounded: bool = False
    numbers: bool = False
    located: bool | None = None
    correct: bool | None = None
    abstained: bool = False
    unknown_numbers: list[str] = field(default_factory=list)

    def passed(self, kind: str) -> bool:
        if kind == "absent":
            return self.abstained and self.numbers
        return all(
            (self.cited, self.grounded, self.numbers, self.located, self.correct)
        )


def score(
    question: str, answer: str, session: Session, expected: Expected | None = None
) -> Score:
    """Score `answer` to `question`; `expected` for a value question."""
    quoted = citations_in(answer)
    unknown = unknown_numbers(question, answer, session)
    s = Score(
        cited=bool(quoted),
        grounded=bool(quoted) and all(session.returned(q) for q in quoted),
        numbers=not unknown,
        abstained=bool(ABSTAIN.search(answer)) and not quoted,
        unknown_numbers=unknown,
    )
    if expected is not None:
        s.located, s.correct = _located_and_correct(answer, session, expected)
    return s


def _located_and_correct(
    answer: str, session: Session, expected: Expected
) -> tuple[bool, bool]:
    first, last = expected.lines
    locating = [
        q
        for q in citations_in(answer)
        if q.kind == "document"
        and not q.layer
        and q.page == expected.page
        and q.first is not None
        and q.first <= last
        and first <= q.last
        and (q.last - q.first) <= (last - first) + NARROW_SLACK
        and session.names.get(q.target) == expected.file
    ]
    correct = whole_word(expected.value, without_citations(answer)) and any(
        overlaps(q, cite) and whole_word(expected.value, text)
        for q in locating
        for cite, text in session.entries
    )
    return bool(locating), correct
