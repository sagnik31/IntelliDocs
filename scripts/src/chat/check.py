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
- over a scope of more than one patient or vendor (chat/mixed.py), every
  sentence that cites lines names the patient or vendor of the cited
  document, or the heading line above it does, so a value is never put
  under the wrong person or under none;
- and, whatever it is, it names no one whose records are out of the scope,
  by the pack's rule (chat/kit.py; for a pack whose cases are people,
  the organisation's other cases): only the case's records are read, so a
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

from chat.kit import ChatKit
from tools.answers import Session, citations_in, unknown_numbers

ABSTENTION = "The records hold no answer."

Kind = Literal["answered", "abstained", "refused"]
Failure = Literal[
    "empty",
    "no_citation",
    "no_line_citation",
    "citation_not_returned",
    "unknown_number",
    "names_outside_scope",
    "abstained_unread",
    "entity_not_named",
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
    refusal: str,
    entity_of: Callable[[str], str | None] | None = None,
) -> CheckResult:
    """`names_another`: the pack's rule that a text names someone outside
    the scope (chat/kit.py), bound to the scope.
    `refusal`: the pack's refusal sentence (chat/kit.py).
    `entity_of`: over a mixed scope, the patient or vendor of a document."""
    if not reply.strip():
        return CheckResult(None, "empty")
    if names_another(reply):
        return CheckResult(None, "names_outside_scope")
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
    if entity_of is not None and _entity_unnamed(reply, entity_of):
        return CheckResult(None, "entity_not_named")
    unknown = unknown_numbers(question, reply, session)
    if unknown:
        return CheckResult(None, "unknown_number", unknown_numbers=unknown)
    return CheckResult("answered")


# A sentence ends at a full stop, question or exclamation mark before a
# space ("6.2%" or "p2:7" don't end one).
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _entity_unnamed(reply: str, entity_of: Callable[[str], str | None]) -> bool:
    """Whether a sentence cites lines of a document without naming its
    patient or vendor, itself or in the last line above with no citation."""
    from chat.scope import names

    heading = ""
    for line in reply.splitlines():
        if not citations_in(line):
            if line.strip():
                heading = line
            continue
        for sentence in _SENTENCE_END.split(line):
            for q in citations_in(sentence):
                if q.kind != "document" or q.page is None:
                    continue
                entity = entity_of(q.target)
                if entity and not (names(sentence, entity) or names(heading, entity)):
                    return True
    return False


def retry_message(result: CheckResult, kit: ChatKit) -> str:
    """What the model is told when its reply failed, to answer once more, in
    the pack's words (chat/kit.py): its refusal, the advice it may not
    give, and whom a reply may not name."""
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
        "names_outside_scope": (
            f"it names {kit.outside_words}, so a question about anyone else is "
            f"answered exactly: {ABSTENTION}"
        ),
        "entity_not_named": (
            "a value it cites is not said to be whose it is: name the patient "
            "or vendor of the cited document in the same sentence"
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
        f"{ABSTENTION} If the question asks for {kit.advice_words}, reply exactly: "
        f"{kit.refusal}"
    )
