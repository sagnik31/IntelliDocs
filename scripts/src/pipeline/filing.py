"""
Filing: which app-made folder a document belongs to, decided by code from
the printed name its pack reads (docs/adr/0019-intellidocs-routing-filing-
and-folders.md). The core names no pack: each pack offers its filing (the
entity it files by, the printed name, the name's match key) and this module
decides.

- A document **placed** by a person (uploaded into its case, moved by hand,
  or uploaded "for <entity> X" where the pack takes that hint) is not
  filed: the decision is the person's, and it raises nothing.
- A document of no pack's domain (`other`) is filed nowhere.
- A document whose domain isn't decided (`undecided`, `mixed`) isn't filed
  until a person chooses it.
- Otherwise its key files it into the folder that holds the key, or into a
  new folder named as printed; a document with no key goes to Unassigned
  and to review (LC-32).

The evidence holds the entity kind, a hash of the key and where the name is
printed, never the name (docs/adr/0008-patient-data-protection.md).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

from observability.decisions import (
    MIXED,
    OTHER,
    UNDECIDED,
    Decision,
    Evidence,
    LinesAt,
)
from pipeline.signals import SignalHit

# Where a person's placement came from, as the decision trail names it:
# uploaded into its case (every document until folders exist), the
# "for <entity> X" hint at upload, or a move by hand.
PLACEMENTS = ("owner", "hint", "moved")
OWNER = "owner"
HINT = "hint"

UNASSIGNED = "unassigned"


@dataclass(frozen=True)
class Filed:
    """A filing decision, before it is written to the trail."""

    outcome: str  # folder, new_folder, unassigned, other
    decided_by: str  # rule or user
    evidence: Evidence
    # The existing folder it files into (outcome folder).
    target_id: str | None = None
    # A new folder's name as printed and its key (outcome new_folder). Kept
    # for the folder's own row (stored later); never written to the trail.
    display_name: str | None = None
    key: str | None = None

    def decision(self, document_id: str) -> Decision:
        return Decision(
            document_id=str(document_id),
            kind="file",
            outcome=self.outcome,
            decided_by=self.decided_by,
            evidence=self.evidence,
            target_id=self.target_id,
        )


def key_hash(key: str) -> str:
    """The key's hash, as the trail keeps it in place of the name."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:32]


def _name_at(printed) -> LinesAt | None:
    citation = getattr(printed, "citation", None)
    if citation is None:
        return None
    return LinesAt(
        page=citation.page,
        first_line=citation.first_line,
        last_line=citation.last_line,
    )


def decide(
    *,
    domain: str,
    filing,
    record,
    placed: str | None,
    folders: Mapping[str, frozenset[str] | set[str]] | None = None,
) -> Filed | None:
    """
    The filing decision for a document of `domain` read into `record`.
    `filing` is the domain's pack filing (None for a stand-in), `placed`
    where a person's placement came from (PLACEMENTS) or None, and
    `folders` each existing folder's id and the keys it holds. None when
    the document isn't filed yet (its domain undecided or mixed).
    """
    if placed is not None and placed not in PLACEMENTS:
        raise ValueError(f"not a placement: {placed!r}")
    if domain in (UNDECIDED, MIXED):
        return None
    if domain == OTHER or filing is None:
        return Filed(OTHER, "rule", Evidence())
    hinted = placed == HINT
    if placed is not None and (not hinted or filing.takes_hint):
        evidence = Evidence(
            entity=filing.entity,
            source=placed,
            hint=hinted or None,
            hint_applied=True if hinted else None,
        )
        return Filed("folder", "user", evidence)
    printed = filing.printed_name(record)
    key = filing.match_key(printed.text) if printed is not None else None
    # A hint of an entity the pack doesn't file by is said and not applied.
    hint = {"hint": True, "hint_applied": False} if hinted else {}
    if key is None:
        evidence = Evidence(entity=filing.entity, name_at=_name_at(printed), **hint)
        return Filed(UNASSIGNED, "rule", evidence)
    evidence = Evidence(
        entity=filing.entity, key_hash=key_hash(key), name_at=_name_at(printed), **hint
    )
    for folder_id, keys in sorted((folders or {}).items()):
        if key in keys:
            return Filed("folder", "rule", evidence, target_id=str(folder_id))
    return Filed("new_folder", "rule", evidence, display_name=printed.text, key=key)


def filing_hits(filed: Filed | None) -> list[SignalHit]:
    """LC-32 for a document no name could file; nothing otherwise."""
    if filed is not None and filed.outcome == UNASSIGNED:
        return [SignalHit(signal="LC-32")]
    return []
