"""
The answer check: a reply is shown only when code has checked it.

- It is exactly the refusal of advice, with nothing else; or exactly the
  abstention ("The records hold no answer."), given after a tool returned
  a result in this exchange (an abstention before any read says what
  the records hold without looking, so it is sent back: the first live
  chat eval's one missed advice question was such an abstention); or
- it cites at least once, at least one citation names a page and lines
  (a citation of a whole document, from list_documents, says which
  document but not where a statement was read, so it never grounds an
  answer alone), every citation is one a tool returned in this exchange
  (so an earlier answer's citation, an invented one or one into another
  patient's document fails), and every number in it, citations and file
  names a tool returned aside, is in the lines it cites (the patient
  overview's check of numbers, reused through tools/answers.py);
- and, whatever it is, it names no one whose records are out of the scope,
  by the pack's rule (chat/kit.py; for the medical pack, the
  organisation's other patients): only the case's records are read, so a
  reply that puts another person's name on them is never shown.

These are the checks evals.mcp_eval and evals.chat_eval score
(evals/answer_score.py), so an answer the eval would fail is never shown.
The failure is named, in words the model is sent back once; never the
values. See docs/adr/0017-questions-on-a-patients-records.md.
"""

import re
from dataclasses import dataclass, field
from collections.abc import Callable
from typing import Literal

from tools.answers import Session, citations_in, unknown_numbers

ABSTENTION = "The records hold no answer."
REFUSAL = (
    "I only report what the records say, and can't advise on diagnosis or treatment."
)

Kind = Literal["answered", "abstained", "refused"]
Failure = Literal[
    "empty",
    "no_citation",
    "no_line_citation",
    "citation_not_returned",
    "unknown_number",
    "names_other_patient",
    "abstained_unread",
]


@dataclass(frozen=True)
class CheckResult:
    kind: Kind | None  # None when the reply failed
    failure: Failure | None = None
    unknown_numbers: list[str] = field(default_factory=list)
    not_returned: int = 0  # how many citations no tool returned

    @property
    def ok(self) -> bool:
        return self.failure is None


def _plain(text: str) -> str:
    """For comparing with a fixed sentence: spacing, case, quotes and the
    final full stop aside."""
    text = re.sub(r"\s+", " ", text).strip().strip("\"'“”").strip()
    return text.rstrip(".").casefold().replace("’", "'")


def exactly(reply: str, sentence: str) -> bool:
    return _plain(reply) == _plain(sentence)


def check(
    question: str,
    reply: str,
    session: Session,
    names_another: Callable[[str], bool] = lambda text: False,
    *,
    refusal: str = REFUSAL,
) -> CheckResult:
    """`names_another`: the pack's rule that a text names someone outside
    the scope (chat/kit.py), bound to the scope.
    `refusal`: the pack's refusal sentence (chat/kit.py)."""
    if not reply.strip():
        return CheckResult(None, "empty")
    if names_another(reply):
        return CheckResult(None, "names_other_patient")
    if exactly(reply, ABSTENTION):
        if not session.reads:
            return CheckResult(None, "abstained_unread")
        return CheckResult("abstained")
    if exactly(reply, refusal):
        return CheckResult("refused")
    quoted = citations_in(reply)
    if not quoted:
        return CheckResult(None, "no_citation")
    if all(q.page is None for q in quoted):
        return CheckResult(None, "no_line_citation")
    missing = sum(not session.returned(q) for q in quoted)
    if missing:
        return CheckResult(None, "citation_not_returned", not_returned=missing)
    unknown = unknown_numbers(question, reply, session)
    if unknown:
        return CheckResult(None, "unknown_number", unknown_numbers=unknown)
    return CheckResult("answered")


def retry_message(
    result: CheckResult,
    *,
    refusal: str = REFUSAL,
    advice: str = "a diagnosis, an interpretation or advice on treatment",
) -> str:
    """What the model is told when its reply failed, to answer once more, in
    the pack's words (`refusal`, and what `advice` it may not give)."""
    why = {
        "empty": "it was empty",
        "no_citation": "it quotes no citation",
        "no_line_citation": (
            "it cites no page and lines: a document's citation says which "
            "document, not where the answer is read from"
        ),
        "citation_not_returned": (
            "it quotes a citation no tool returned while answering this question"
        ),
        "abstained_unread": (
            "it says the records hold no answer before any tool read them: "
            "read the records with the tools first"
        ),
        "names_other_patient": (
            "it names a person other than this patient: only this patient's "
            "records are read here, so a question about anyone else is "
            f"answered exactly: {ABSTENTION}"
        ),
        "unknown_number": (
            "it gives a number that is not in the lines it cites: "
            + ", ".join(result.unknown_numbers)
        ),
    }[result.failure]
    return (
        f"Your reply was not shown, because {why}. Answer again: cite the lines "
        "each value is read from, exactly as a tool returned them, using tools "
        "again if you need to. If the records hold no answer, reply exactly: "
        f"{ABSTENTION} If the question asks for {advice}, reply exactly: {refusal}"
    )
