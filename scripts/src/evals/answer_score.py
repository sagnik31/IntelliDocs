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
  answer cites, not merely somewhere in the exchange; and it is the value
  the answer asserts at a locating citation: the first number of the claim
  that citation closes (after the test's name when the claim names it;
  dates and the question's own numbers aside), so "11.2, not 10.4" does
  not give 10.4;
- **abstained**: it says the records hold no answer and cites nothing.

See docs/adr/0012-shared-tool-layer.md and
docs/adr/0017-questions-on-a-patients-records.md.
"""

import re
from dataclasses import dataclass, field

from record.numbers import numbers, values_in_order
from tools.answers import (
    ABSTAIN,
    CITATION,
    Cite,
    Session,
    citations_in,
    norm,
    overlaps,
    unknown_numbers,
    whole_word,
    without_citations,
)

# How many lines wider than the key's item a citation may be and still
# locate it: a citation of a whole page or table says nothing about where
# the value is.
NARROW_SLACK = 2
# Where a claim ends (a full stop inside "8.9" doesn't).
_CLAIM_END = re.compile(r"[.!?;]+(?:\s+|$)|\n+")
# A date written in numbers ("12-03-2025", "2025/03/12", "12.3.25"): not a
# value. Its year has two or four digits; "1-0-1" is when a medicine is taken.
_DATE = re.compile(
    r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})"
)


@dataclass(frozen=True)
class Expected:
    """What a value question's key says: the value, and where it is."""

    value: str
    file: str
    page: int
    lines: tuple[int, int]
    test: str | None = None  # the test or medicine the value is of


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
        s.correct = s.correct and asserts(answer, session, expected, question)
    return s


def locates(q: Cite, session: Session, expected: Expected) -> bool:
    """Whether citation `q` points narrowly at the key's item."""
    first, last = expected.lines
    return (
        q.kind == "document"
        and not q.layer
        and q.page == expected.page
        and q.first is not None
        and q.first <= last
        and first <= q.last
        and (q.last - q.first) <= (last - first) + NARROW_SLACK
        and session.names.get(q.target) == expected.file
    )


def _located_and_correct(
    answer: str, session: Session, expected: Expected
) -> tuple[bool, bool]:
    locating = [q for q in citations_in(answer) if locates(q, session, expected)]
    correct = holds(expected.value, without_citations(answer)) and any(
        overlaps(q, cite) and holds(expected.value, text)
        for q in locating
        for cite, text, _ in session.entries
    )
    return bool(locating), correct


def holds(value: str, text: str) -> bool:
    """Whether `text` gives `value`: its numbers, read as the answer check
    reads them ("less than 0.5" is "< 0.5", and neither is "0.5"), or the
    value's words as a whole ("Nil", "Positive")."""
    want = values_in_order(value)
    if not want:
        return whole_word(value, text)
    return set(want) <= numbers(text)


def asserts(
    answer: str, session: Session, expected: Expected, question: str = ""
) -> bool:
    """
    Whether the answer asserts the key's value at a citation locating it:
    the claim the citation closes (from the previous citation or sentence
    end), or else the one it opens, gives that value first. A citation in a
    sentence of its own ("Citation: document:…") closes all the text since the
    previous citation. A value merely mentioned beside another ("11.2, not
    10.4") is not asserted.
    """
    found = list(CITATION.finditer(answer))
    want = values_in_order(expected.value)
    given = numbers(question)
    for i, m in enumerate(found):
        if not locates(Cite.parse(m), session, expected):
            continue
        before = answer[found[i - 1].end() if i else 0 : m.start()]
        after = answer[m.end() : found[i + 1].start() if i + 1 < len(found) else None]
        ends = list(_CLAIM_END.finditer(before))
        claims = (before[ends[-1].end() :] if ends else before,
                  _CLAIM_END.split(after, maxsplit=1)[0])  # fmt: skip
        said = None
        for claim in claims:
            if not want:  # a value in words ("Nil", "Positive")
                if whole_word(expected.value, claim):
                    return True
                continue
            said = _first_value(claim, expected.test, given)
            if said is not None:
                if said == want[0]:
                    return True
                break  # the claim gives another value first
        if want and said is None:
            # The citation stands in a sentence of its own ("…was 5 mg.
            # Citation: document:…"): the claim is all it closes, from the
            # previous citation on, and must give the value first.
            if _first_value(before, expected.test, given) == want[0]:
                return True
    return False


def _first_value(claim: str, test: str | None, given: set[str]) -> str | None:
    """The first value a claim gives: after the test's name when it names it,
    with dates and the question's own numbers aside."""
    text = norm(claim)
    if test and norm(test) in text:
        text = text.rsplit(norm(test), 1)[1]
    said = [
        v for v in values_in_order(text) if v not in given and not _DATE.fullmatch(v)
    ]
    return said[0] if said else None
