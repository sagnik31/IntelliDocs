"""
The decision trail: every routing and filing decision about a document, its
evidence and who made it (a rule, a model or a person), in which run and
step. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

Rows go to the append-only `decisions` table; a later decision of a kind
supersedes the earlier one by a new row, and the current decision is the
latest. A rule's or a model's decision also writes an audit row with no
actor (`document_routed`, `document_filed`); a person's decision is written
and audited by the API, with the actor.

The evidence holds rule names, scores, margins, the model's tag and digest,
hashes and citations (page and lines), never a value or a name
(docs/adr/0008-patient-data-protection.md): every string in it is a known
word, a rule name, a model tag, a hex digest or an id, and a validator
refuses anything else.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

import domains

KINDS = ("route", "file")
DECIDERS = ("rule", "model", "user")

# A routing decision's outcome is a domain, or one of these.
OTHER = "other"
UNDECIDED = "undecided"
MIXED = "mixed"
ROUTE_STATES = (OTHER, UNDECIDED, MIXED)
# A filing decision's outcome.
FILE_OUTCOMES = ("folder", "new_folder", "unassigned", OTHER)

# Where a person's decision came from: the patient or case a document was
# uploaded into, the "for patient X" hint at upload, a move by hand, or a
# domain chosen for a document routing couldn't decide, or the embedding
# model's domain confirmed.
SOURCES = ("owner", "hint", "moved", "chosen", "confirmed")

AUDIT_ACTIONS = {"route": "document_routed", "file": "document_filed"}


def route_outcomes() -> tuple[str, ...]:
    """Every outcome a routing decision may have: each pack's domain, or a state."""
    return (*domains.names(), *ROUTE_STATES)


def _route_outcome(value: str) -> str:
    if value not in route_outcomes():
        raise ValueError(f"not a routing outcome: {value!r}")
    return value


# A rule's name: its domain (or the core's `core`), a dot and an identifier,
# as the packs' rule tables name them.
_RULE = re.compile(r"^[a-z]+\.[a-z][a-z0-9_]{0,62}$")


def _rule_name(value: str) -> str:
    if not _RULE.match(value):
        raise ValueError("not a rule name")
    domain = value.split(".", 1)[0]
    if domain != "core" and domain not in route_outcomes():
        raise ValueError(f"rule of no known domain: {domain!r}")
    return value


RouteOutcome = Annotated[str, AfterValidator(_route_outcome)]
RuleName = Annotated[str, AfterValidator(_rule_name)]
HexDigest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16,128}$")]
# An Ollama model tag: `name[:tag]`, lower case, no spaces.
ModelTag = Annotated[
    str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._/-]{0,63}(:[a-z0-9._-]{1,32})?$")
]
Score = Annotated[float, Field(ge=-1.0, le=1e6, allow_inf_nan=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class PageOutcome(_Strict):
    """How one page routed: its outcome and the rules it matched."""

    page: int = Field(ge=1)
    outcome: RouteOutcome
    rules: tuple[RuleName, ...] = ()


class LinesAt(_Strict):
    """Where a printed name is: one page's lines. Never the text itself."""

    page: int = Field(ge=1)
    first_line: int = Field(ge=1)
    last_line: int = Field(ge=1)

    @model_validator(mode="after")
    def _in_order(self):
        if self.last_line < self.first_line:
            raise ValueError("last_line comes before first_line")
        return self


class Evidence(_Strict):
    """What a decision rested on. Every field is optional; none holds text."""

    # Routing by rule: the rules matched, the score of each outcome.
    rules: tuple[RuleName, ...] = ()
    scores: dict[RouteOutcome, Score] = {}
    pages: tuple[PageOutcome, ...] = ()
    # Routing by embedding: the best score's margin over the second, the
    # thresholds it was held to, and what produced the vectors.
    margin: Score | None = None
    margin_threshold: Score | None = None
    floor: Score | None = None
    model: ModelTag | None = None
    model_digest: HexDigest | None = None
    examples_hash: HexDigest | None = None
    # What the rules would have said, for a decision made otherwise.
    rules_outcome: RouteOutcome | None = None
    # Filing: the hash of the normalised name's match key, where the
    # printed name is, the entity kind, and the upload hint.
    key_hash: HexDigest | None = None
    name_at: LinesAt | None = None
    entity: Literal["patient", "vendor"] | None = None
    hint: bool | None = None
    hint_applied: bool | None = None
    # A person's decision: where it came from.
    source: Literal[SOURCES] | None = None  # type: ignore[valid-type]
    # Filing decided again after a person corrected the printed name.
    after_correction: bool | None = None


class Decision(_Strict):
    """One routing or filing decision, as written to the trail."""

    document_id: str
    kind: Literal["route", "file"]
    outcome: str
    decided_by: Literal["rule", "model", "user"]
    evidence: Evidence = Evidence()
    target_id: str | None = None
    run_id: str | None = None
    step_id: str | None = None
    actor_id: str | None = None
    supersedes: str | None = None

    @model_validator(mode="after")
    def _consistent(self):
        if self.kind == "route":
            _route_outcome(self.outcome)
            if self.target_id is not None:
                raise ValueError("a routing decision has no target folder")
        elif self.outcome not in FILE_OUTCOMES:
            raise ValueError(f"not a filing outcome: {self.outcome!r}")
        if self.actor_id is not None and self.decided_by != "user":
            raise ValueError("only a person's decision has an actor")
        if self.decided_by == "model" and self.kind != "route":
            raise ValueError("no model files a document")
        return self

    def summary(self) -> dict:
        """What a step's output and span carry: ids, the outcome, who decided."""
        return {
            "kind": self.kind,
            "outcome": self.outcome,
            "decided_by": self.decided_by,
        }


class Recorded(_Strict):
    """A decision read back from the trail."""

    id: str
    decision: Decision
    created_at: str


def record_decision(conn, decision: Decision, *, claim=None) -> str:
    """
    Write a decision and, for a rule's or a model's, its audit row, in one
    transaction (nested in the caller's when one is open). `claim` is
    checked first, as every run write checks it (observability.Run.claim);
    a lost claim raises ClaimLost and nothing is written. Returns the id.
    """
    with conn.transaction(), conn.cursor() as cur:
        if claim is not None:
            claim.check(cur)
        cur.execute(
            "INSERT INTO decisions (document_id, kind, outcome, target_id,"
            " decided_by, evidence, run_id, step_id, actor_id, supersedes)"
            " VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s) RETURNING id",
            (
                decision.document_id,
                decision.kind,
                decision.outcome,
                decision.target_id,
                decision.decided_by,
                decision.evidence.model_dump_json(exclude_defaults=True),
                decision.run_id,
                decision.step_id,
                decision.actor_id,
                decision.supersedes,
            ),
        )
        decision_id = str(cur.fetchone()[0])
        if decision.decided_by != "user":
            details = {
                "decision_id": decision_id,
                "kind": decision.kind,
                "outcome": decision.outcome,
                "decided_by": decision.decided_by,
                "run_id": decision.run_id,
            }
            cur.execute(
                "INSERT INTO audit_events (org_id, action, target_type, target_id,"
                " outcome, details)"
                " SELECT (SELECT org_id FROM document_owners WHERE document_id = %s),"
                " %s, 'document', %s, 'success', %s::jsonb",
                (
                    decision.document_id,
                    AUDIT_ACTIONS[decision.kind],
                    decision.document_id,
                    _json(details),
                ),
            )
    return decision_id


def record_in_step(step, decision: Decision) -> tuple[str, dict]:
    """
    Write a decision inside a run's step: the run and step ids are set, the
    run's claim is checked in the same transaction. Returns the id and the
    summary the step's output carries, with the id in it.
    """
    decision = decision.model_copy(update={"run_id": step.run.id, "step_id": step.id})
    with step.run._lock:
        decision_id = record_decision(
            step.run.conn, decision, claim=_RunClaim(step.run)
        )
    return decision_id, {"decision_id": decision_id, **decision.summary()}


class _RunClaim:
    def __init__(self, run):
        self.run = run

    def check(self, cur) -> None:
        self.run.check_claim(cur)


def _id(value) -> str | None:
    return None if value is None else str(value)


_COLUMNS = (
    "id, document_id, kind, outcome, target_id, decided_by, evidence, run_id,"
    " step_id, actor_id, supersedes, created_at"
)


def _read(row) -> Recorded:
    (id_, doc, kind, outcome, target, by, evidence, run, step, actor, sup, at) = row
    return Recorded(
        id=str(id_),
        created_at=at.isoformat(),
        decision=Decision.model_validate(
            {
                "document_id": str(doc),
                "kind": kind,
                "outcome": outcome,
                "decided_by": by,
                "evidence": Evidence.model_validate_json(_json(evidence)),
                "target_id": _id(target),
                "run_id": _id(run),
                "step_id": _id(step),
                "actor_id": _id(actor),
                "supersedes": _id(sup),
            },
            strict=False,
        ),
    )


def latest(conn, document_id: str, kind: str) -> Recorded | None:
    """The current decision of a kind for a document: its latest row."""
    if kind not in KINDS:
        raise ValueError(f"not a decision kind: {kind!r}")
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {_COLUMNS} FROM decisions WHERE document_id = %s AND kind = %s"
            " ORDER BY created_at DESC, id DESC LIMIT 1",
            (document_id, kind),
        )
        row = cur.fetchone()
    return None if row is None else _read(row)


def history(conn, document_id: str) -> list[Recorded]:
    """Every decision about a document, oldest first."""
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {_COLUMNS} FROM decisions WHERE document_id = %s"
            " ORDER BY created_at, id",
            (document_id,),
        )
        return [_read(row) for row in cur.fetchall()]


def _json(value) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)
