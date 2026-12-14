"""
Re-checking a document without a model after something its checks depend
on, outside the document itself, changed: a person corrected a value, the
document was moved, merged or split into another folder, an entity
folder's details changed, or another document was deleted.

Each pack names its context checks (domains.DomainPack.context_checks): the
signals whose inputs are outside the document and the function that checks
them. A re-check runs only those, against the document's reviewed record,
and replaces exactly their reasons on the record; every other reason, and
every finding a person accepted, is left as it is. The status is then read
again by the rule a run's finish uses (pipeline/end_state.py), with two
rules of its own: a new reason on a document a person signed off sends it
back to review (they signed off the values, not a duplicate that didn't
exist then), and a re-check never makes a document verified.

Everything here is pure: document_jobs.py loads the inputs, writes the
result under the job's claim and audits it. See
docs/adr/0004-deterministic-checks-decide-routing.md.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass

from pipeline import end_state as ends
from pipeline.signals import SignalHit
from record.common import REVIEWED, ItemStatus, PriorReview

REASONS = ("corrected", "filed", "deleted", "details")
VERIFIED = "verified"
# The statuses a re-check may change; a document still processing, failed
# or never processed is left to its run.
RECHECKED = (ends.CHECKS_PASSED, ends.NEEDS_REVIEW, VERIFIED)
# The signal a document no printed name could file raises (pipeline/filing.py).
UNFILED = "LC-32"


@dataclass(frozen=True)
class ContextChecks:
    """
    A pack's checks whose inputs are outside the document. `signals` are
    the signal ids they raise (each on the document as a whole); `check`
    is `(record, *, expected, peers) -> findings`, run on the reviewed
    record; `hits` turns findings into signal hits (the pack's rule);
    `by_peers` says whether another document's change can change them
    (then a change re-checks the pack's other documents too).
    """

    signals: frozenset[str]
    check: Callable[..., list]
    hits: Callable[[list], list[SignalHit]]
    by_peers: bool = False


@dataclass(frozen=True)
class Rechecked:
    """What a re-check did to one document."""

    record: object  # the stored record, with the new reasons
    added: tuple[str, ...]
    removed: tuple[str, ...]
    status_from: str
    status_to: str

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)


def context_hits(context: ContextChecks, view, *, expected, peers) -> list[SignalHit]:
    """The routing hits of the context checks on the reviewed record `view`."""
    findings = context.check(view, expected=expected, peers=peers)
    return [
        h for h in context.hits(findings) if h.signal in context.signals and h.routes
    ]


def replace_reasons(record, signals: frozenset[str], hits: list[SignalHit]) -> tuple:
    """
    Replace the document's reasons of `signals` with those of `hits` (in
    place) and return (added, removed) as reasons. A document left with no
    reason and still flagged becomes validated, a validated one given a
    reason is flagged, and a prior review covers only unchanged signals.
    """
    p = record.document.provenance
    if p is None:
        raise ValueError("the record has no provenance to re-check")
    old = [r for r in p.low_confidence_reasons if ends.signal_of(r) in signals]
    new = []
    for h in hits:
        if h.reason not in new:
            new.append(h.reason)
    # Compared by signal id: a reason stored in older words is the same one.
    old_ids = {ends.signal_of(r) for r in old}
    new_ids = {ends.signal_of(r) for r in new}
    added = tuple(r for r in new if ends.signal_of(r) not in old_ids)
    removed = tuple(r for r in old if ends.signal_of(r) not in new_ids)
    if not added and not removed:
        return (), ()
    # A signal still raised keeps the reason it had.
    new = [r for r in old if ends.signal_of(r) in new_ids] + list(added)
    kept = [r for r in p.low_confidence_reasons if ends.signal_of(r) not in signals]
    reasons = kept + new
    prior = p.prior_review
    if added and p.status in REVIEWED:
        prior = PriorReview(
            status=p.status,
            reviewed_by=p.reviewed_by,
            reviewed_at=p.reviewed_at,
            accepted=signal_ids(tuple(p.low_confidence_reasons)),
        )
    update = {"low_confidence_reasons": reasons}
    if prior:
        # Retire an acceptance when its signal goes away. A recurrence
        # needs another decision. See docs/adr/0011-clinician-review.md.
        active = set(signal_ids(tuple(reasons)))
        accepted = sorted(active.intersection(prior.accepted))
        if active.difference(accepted):
            update.update(
                status=ItemStatus.LOW_CONFIDENCE,
                reviewed_by=None,
                reviewed_at=None,
                prior_review=prior.model_copy(update={"accepted": accepted}),
            )
        else:
            update.update(
                status=prior.status,
                reviewed_by=prior.reviewed_by,
                reviewed_at=prior.reviewed_at,
                prior_review=None,
            )
    elif p.status not in REVIEWED:
        update["status"] = (
            ItemStatus.LOW_CONFIDENCE if reasons else ItemStatus.VALIDATED
        )
    record.document.provenance = p.model_copy(update=update)
    type(p).model_validate(record.document.provenance.model_dump())
    return added, removed


def next_status(status: str, record, added: tuple) -> str:
    """
    The document's status after a re-check: a signed-off document stays
    verified unless a reason was added (then it goes back to review);
    otherwise the end-state rule decides. A re-check never makes a document
    verified, and leaves any other status (processing, failed) alone.
    """
    if status not in RECHECKED:
        return status
    if status == VERIFIED:
        return ends.NEEDS_REVIEW if added else VERIFIED
    return ends.end_state(record)


def recheck(
    pack,
    data: dict,
    *,
    status: str,
    expected=None,
    peers=None,
    unfiled: bool | None = None,
) -> Rechecked:
    """
    Re-check one document's stored record `data` with its pack's context
    checks. `expected` is what the entity-match check expects (the hinted
    or placed folder's details), `peers` what the pack's checks need of the
    other documents, `status` the document's status now. `unfiled`, when
    filing was decided again (a corrected name), says whether it now sits
    in Unassigned: LC-32 is then replaced too.
    """
    context: ContextChecks | None = pack.context_checks
    stored = pack.stored_record(data)
    signals: frozenset[str] = frozenset()
    hits: list[SignalHit] = []
    if context is not None:
        signals = context.signals
        hits = context_hits(
            context, pack.load_record(data), expected=expected, peers=peers
        )
    if unfiled is not None:
        signals = signals | {UNFILED}
        if unfiled:
            hits.append(SignalHit(signal=UNFILED))
    if signals:
        added, removed = replace_reasons(stored, signals, hits)
    else:
        added, removed = (), ()
    return Rechecked(
        record=stored,
        added=added,
        removed=removed,
        status_from=status,
        status_to=next_status(status, stored, added) if (added or removed) else status,
    )


def refiling(pack, record, *, domain: str, placed: bool):
    """
    Filing decided again on a corrected record (pipeline/filing.decide, the
    rule a run's finish uses), as a rule's decision made after the
    correction; None when a person placed the document (their placement
    stands) or its pack files nothing.
    """
    from pipeline import filing

    if placed or pack.filing is None:
        return None
    filed = filing.decide(
        domain=domain, filing=pack.filing, record=record, placed=None, folders={}
    )
    if filed is None:
        return None
    evidence = filed.evidence.model_copy(update={"after_correction": True})
    return dataclasses.replace(filed, evidence=evidence)


def signal_ids(reasons: tuple[str, ...]) -> list[str]:
    """The signal ids of reasons, for an audit row (ids, never text)."""
    return sorted({sid for r in reasons if (sid := ends.signal_of(r))})
