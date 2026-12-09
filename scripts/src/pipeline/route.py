"""
Routing: which domain's pack reads a document, decided by a cascade with no
LLM in it. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

1. Rules. Each pack scores the document's text with its own rules; a
   domain is decided by rule when its score clears the threshold and no
   other domain's comes near. Pages are scored one by one too: two pages
   decided for different domains make the document `mixed`.
2. Embeddings, only when the rules don't decide: an embedding model's
   vectors compared with labelled examples of each domain, with a margin.
3. You: below the margin, or with no embedding answer, the outcome is
   `undecided` and a person chooses. Routing never fails a run.

The text of a page is its PDF text layer when it has one, else its
transcription's lines. `decide` is pure: it reads only what it is given.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Literal

import domains
from observability.decisions import MIXED, OTHER, UNDECIDED, Evidence, PageOutcome
from record.common import Strict

RULE, MODEL = "rule", "model"

# A domain is decided by rule when its score is at least RULE_THRESHOLD and
# every other domain's is at most RULE_RATIO times it. Measured on the
# routing eval set (scripts/evals/routing/), clean and faulted: every
# clean lab report, prescription, clinical document and bill scores 7 or
# more for its own domain and 2 or less for the other, and so does every
# transcription in the recorded replays (both models; the lowest is an
# X-ray report at 8 against 0). The highest score a document reaches for a
# domain not its own is 4: one "Total amount paid: Rs. ..." line added to a
# letter or a lab report (a total and a currency, 3 + 1). A threshold of 5
# leaves the letter to the embedding step or a person; a ratio of a half
# keeps the lab report (10 or more for its own domain, 4 for the bill's)
# decided by rule as its own.
RULE_THRESHOLD = 5.0
RULE_RATIO = 0.5


@dataclass(frozen=True)
class PageText:
    """One page as the router reads it."""

    lines: tuple[str, ...] = ()
    text_layer: str | None = None

    def text(self) -> str:
        if self.text_layer is not None and self.text_layer.strip():
            return self.text_layer
        return "\n".join(self.lines)


@dataclass(frozen=True)
class RouteInput:
    pages: tuple[PageText, ...]

    def text(self) -> str:
        return "\n".join(p.text() for p in self.pages)


def input_of(transcriptions) -> RouteInput:
    """What the router reads of a document's transcribed pages."""
    return RouteInput(
        tuple(PageText(tuple(p.lines), p.text_layer) for p in transcriptions)
    )


@dataclass(frozen=True)
class RuleEvidence:
    """What one pack's rules found in a text: the rules matched and a score."""

    rules: tuple[str, ...] = ()
    score: float = 0.0


# A pack's rules: the text in, its evidence out.
RuleFn = Callable[[str], RuleEvidence]


@dataclass(frozen=True)
class Rule:
    """
    One routing rule of a pack: its name (`<domain>.<rule>`, as the decision
    trail records it), a pattern and the weight it adds when the pattern is
    found, or `check`, a function of the text, in its place.
    """

    name: str
    pattern: str = ""
    weight: float = 1.0
    case_sensitive: bool = False
    check: Callable[[str], bool] | None = None

    def matches(self, text: str) -> bool:
        if self.check is not None:
            return self.check(text)
        return _compiled(self.pattern, self.case_sensitive).search(text) is not None


@cache
def _compiled(pattern: str, case_sensitive: bool) -> re.Pattern:
    flags = re.MULTILINE | (0 if case_sensitive else re.IGNORECASE)
    return re.compile(pattern, flags)


def score(text: str, rules: tuple[Rule, ...]) -> RuleEvidence:
    """A pack's evidence from its rule table: the rules found, their weights summed."""
    found = tuple(r for r in rules if r.matches(text))
    return RuleEvidence(
        tuple(r.name for r in found), float(sum(r.weight for r in found))
    )


@dataclass(frozen=True)
class RouteDecision:
    """
    The cascade's answer: a domain, `mixed` or `undecided`; who decided
    (`rule`, `model`, or None when it waits for a person); and the evidence.
    """

    outcome: str
    decided_by: str | None
    evidence: Evidence = field(default_factory=Evidence)

    @property
    def deferred(self) -> bool:
        """Not decided by a rule: left to the embedding step or to a person."""
        return self.decided_by != RULE


# The embedding step: the document's text in, a decision or None (no
# answer: the model is missing, down, or below its margin).
Embedder = Callable[[str], "RouteDecision | None"]


def embedder() -> Embedder | None:
    """
    The embedding step the route node uses, or None when there is none:
    the cascade then goes from the rules straight to a person.
    """
    return None


def pack_rules() -> dict[str, RuleFn]:
    """Each pack's routing rules, by domain (DomainPack.routing_rules)."""
    return {name: pack.routing_rules for name, pack in domains.packs().items()}


def _scores(text: str, rules: Mapping[str, RuleFn]) -> dict[str, RuleEvidence]:
    return {domain: fn(text) for domain, fn in rules.items()}


def by_rule(found: Mapping[str, RuleEvidence]) -> str | None:
    """The domain the rules decide on, or None."""
    if not found:
        return None
    best = max(found, key=lambda d: found[d].score)
    top = found[best].score
    if top < RULE_THRESHOLD:
        return None
    if any(e.score > top * RULE_RATIO for d, e in found.items() if d != best):
        return None
    return best


def decide(
    route_input: RouteInput,
    *,
    rules: Mapping[str, RuleFn] | None = None,
    embed: Embedder | None = None,
) -> RouteDecision:
    """Route a document: rules, then the embedding step, then a person."""
    rules = pack_rules() if rules is None else rules
    pages = []
    page_domains = set()
    for n, page in enumerate(route_input.pages, start=1):
        found = _scores(page.text(), rules)
        outcome = by_rule(found)
        if outcome is not None:
            page_domains.add(outcome)
        pages.append(
            PageOutcome(
                page=n,
                outcome=outcome or UNDECIDED,
                rules=tuple(r for e in found.values() for r in e.rules),
            )
        )
    found = _scores(route_input.text(), rules)
    matched = tuple(dict.fromkeys(r for e in found.values() for r in e.rules))
    scores = {d: e.score for d, e in found.items()}
    outcome = by_rule(found)
    if len(page_domains) > 1:
        return RouteDecision(
            MIXED,
            RULE,
            Evidence(rules=matched, scores=scores, pages=tuple(pages)),
        )
    if outcome is not None:
        return RouteDecision(
            outcome,
            RULE,
            Evidence(rules=matched, scores=scores, pages=tuple(pages)),
        )
    rules_outcome = Evidence(rules=matched, scores=scores, pages=tuple(pages))
    if embed is not None:
        answer = embed(route_input.text())
        if answer is not None:
            return answer
    return RouteDecision(UNDECIDED, None, rules_outcome)


class Routed(Strict):
    """
    The route a graph state holds once its route step has run: the outcome
    (a domain, `other`, `mixed` or `undecided`), who decided, and the
    evidence, as the decision trail has them.
    """

    outcome: str
    decided_by: Literal["rule", "model", "user"]
    evidence: Evidence = Evidence()


def state_domain(outcome: str) -> str:
    """
    The domain a state names after routing: a pack's, or the stand-in that
    keeps a document no pack reads (`other`, or `undecided`, which a
    `mixed` document waits as too).
    """
    if outcome in domains.names() or outcome == OTHER:
        return outcome
    return UNDECIDED
