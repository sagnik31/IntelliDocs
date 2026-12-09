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

import hashlib
import json
import logging
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Literal

import config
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
    """The embedding step the route node uses: the router model's."""
    return ModelEmbedder()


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
            # What the rules found stays beside the model's scores.
            evidence = answer.evidence.model_copy(
                update={"rules": matched, "pages": tuple(pages),
                        "rules_outcome": UNDECIDED}
            )  # fmt: skip
            return RouteDecision(answer.outcome, answer.decided_by, evidence)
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


# -------------------------------------------------------------------
# The embedding step
# -------------------------------------------------------------------
logger = logging.getLogger("intellidocs.route")

# The core owns the examples of documents no pack reads; each pack names
# its own folder (DomainPack.routing_examples). Shipped like prompt/.
OTHER_EXAMPLES = Path(config.RESOURCE_DIR) / "routing" / OTHER
# Characters of the document the router model reads: the first page or so
# says what a document is, and a short input keeps the call cheap.
EMBED_CHARS = 2000
# A domain's score is the mean cosine similarity of its TOP_K examples
# nearest the document.
TOP_K = 3
# The task prefix a model was trained to expect, by model name.
TASK_PREFIXES = {"nomic-embed-text": "classification: "}


@dataclass(frozen=True)
class Thresholds:
    """What a model's best score must reach, and lead the second by."""

    floor: float
    margin: float


# Each router model's floor and margin, measured on the routing eval set
# (scripts/evals/routing/), every single-domain document clean and faulted
# (399 runs), the model reading the first EMBED_CHARS characters, with the
# examples in scripts/routing/. all-minilm: every wrong first choice leads
# the next domain by at most 0.078 (a letter with a lab result line added);
# a margin of 0.10 leaves about a quarter more than that, makes no wrong
# decision and decides 10 of the 66 runs the rules leave. The floor of 0.20
# changes nothing on the set; it keeps a document like none of the
# examples from being placed by a lead alone. nomic-embed-text, measured
# the same way with the same room, also decides 10 of the 66, at six times
# the size and a tenth of the speed. A model not listed here is asked, and
# its scores kept as evidence, but it never decides: the document waits
# for a person.
THRESHOLDS = {"all-minilm": Thresholds(floor=0.20, margin=0.10)}


def example_folders() -> dict[str, Path]:
    """Each domain's folder of labelled examples: every pack's, and other's."""
    found = {
        name: pack.routing_examples
        for name, pack in domains.packs().items()
        if pack.routing_examples is not None
    }
    found[OTHER] = OTHER_EXAMPLES
    return found


@cache
def load_examples() -> dict[str, tuple[str, ...]]:
    """Every domain's example texts, in file-name order; read once."""
    return {
        domain: tuple(
            text
            for path in sorted(folder.glob("*.txt"))
            if (text := path.read_text(encoding="utf-8").strip())
        )
        for domain, folder in sorted(example_folders().items())
    }


def task_prefix(model: str) -> str:
    return TASK_PREFIXES.get(model.split(":", 1)[0].strip().lower(), "")


def examples_hash(examples: Mapping[str, tuple[str, ...]], prefix: str) -> str:
    """What the router model is given besides the document, as one hash."""
    data = json.dumps({"prefix": prefix, "examples": examples}, sort_keys=True)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def domain_scores(
    vector: list[float], examples: Mapping[str, list[list[float]]], k: int = TOP_K
) -> dict[str, float]:
    """Each domain's score: the mean similarity of its k nearest examples."""
    scores = {}
    for domain, vectors in examples.items():
        nearest = sorted((_cosine(vector, v) for v in vectors), reverse=True)[:k]
        scores[domain] = sum(nearest) / len(nearest) if nearest else 0.0
    return scores


def thresholds_for(model: str) -> Thresholds | None:
    """The model's measured floor and margin; None when it was never measured."""
    return THRESHOLDS.get(model.split(":", 1)[0].strip().lower())


def by_embedding(
    scores: Mapping[str, float], *, floor: float, margin: float
) -> tuple[str | None, float]:
    """
    The domain the scores decide on (the best, when it reaches the floor
    and leads the second by the margin), or None; and its lead.
    """
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked:
        return None, 0.0
    best, top = ranked[0]
    lead = top - ranked[1][1] if len(ranked) > 1 else top
    return (best if top >= floor and lead >= margin else None), lead


def _hex_digest(digest: str | None) -> str | None:
    value = (digest or "").removeprefix("sha256:").lower()
    return value if re.fullmatch(r"[0-9a-f]{16,128}", value) else None


# The examples' vectors, by (model, digest, examples hash): computed once
# per process in one batched call, again only when the model's weights or
# the examples change.
_VECTORS: dict[tuple, dict[str, list[list[float]]]] = {}


class ModelEmbedder:
    """
    The router model's answer for a document's text: a domain when the
    scores clear the floor and the margin, else `undecided` with the
    scores as evidence. None when the model can't answer (missing, down,
    or refused), so the document waits for a person; routing never fails
    a run. A replay with no recorded embedding raises: that is a test of
    the rules, not a model outage.
    """

    def __call__(self, text: str) -> RouteDecision | None:
        import llm

        model = config.ROUTER_MODEL
        prefix = task_prefix(model)
        examples = load_examples()
        hashed = examples_hash(examples, prefix)
        try:
            digest = llm.model_digest(model)
            key = (model, digest, hashed)
            if key not in _VECTORS:
                flat = [(d, t) for d, texts in examples.items() for t in texts]
                found = llm.embed([prefix + t for _, t in flat], prompt_hash=hashed)
                grouped: dict[str, list[list[float]]] = {}
                for (domain, _), vector in zip(flat, found):
                    grouped.setdefault(domain, []).append(vector)
                _VECTORS[key] = grouped
            [vector] = llm.embed([prefix + text[:EMBED_CHARS]], prompt_hash=hashed)
        except (llm.ModelOutputError, llm.ModelHostError) as e:
            logger.warning(
                "the router model gave no answer: %s",
                type(e).__name__,
                extra={"obs": {"event": "router_model_unanswered",
                               "error_type": type(e).__name__}},
            )  # fmt: skip
            return None
        scores = domain_scores(vector, _VECTORS[key])
        held = thresholds_for(model)
        if held is None:  # never measured: its scores are evidence only
            best, lead = None, by_embedding(scores, floor=0.0, margin=0.0)[1]
        else:
            best, lead = by_embedding(scores, floor=held.floor, margin=held.margin)
        evidence = Evidence(
            scores={d: round(v, 4) for d, v in scores.items()},
            margin=round(lead, 4),
            margin_threshold=held.margin if held else None,
            floor=held.floor if held else None,
            model=model,
            model_digest=_hex_digest(digest),
            examples_hash=hashed,
        )
        if best is None:
            return RouteDecision(UNDECIDED, None, evidence)
        return RouteDecision(best, MODEL, evidence)
