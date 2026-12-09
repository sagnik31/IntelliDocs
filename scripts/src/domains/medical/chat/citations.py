"""
The chips code builds for an answer's citations: which document and lines
each one points at, the item there and its review state, and, on a
document page, a label on any citation from another document ("From
another document: lab report, 12 Oct 2026"), so another document's value
is never read as the open one's. The model writes none of this.

Review states, from the record as reviewed (docs/adr/0011-clinician-review.md):

    corrected   corrected by a clinician
    confirmed   confirmed by a clinician
    awaiting    flagged by the checks and awaiting review
    signed_off  in a document a clinician signed off
    unread      read by no person

An item in a document awaiting review because it is printed for another
patient (LC-13) is awaiting, whatever its own state. A citation that
covers several items shows the least reviewed of their states (in the
order above, read from the bottom: unread, then awaiting first), so one
item's review never vouches for its neighbours; its item is that one.

A stored chip is checked against the record as it is now when the answer
is shown again (the API, by the review rows since the answer).
See docs/adr/0017-questions-on-a-patients-records.md.
"""

from domains.medical.chat.scope import Scope, ScopeDocument
from tools.answers import Cite, citations_in
from domains.medical.record.review import wrong_patient

ITEM_GROUPS = (
    "observations",
    "medications",
    "conditions",
    "remarks",
    "vitals",
    "allergies",
    "procedures",
    "encounters",
    "imaging_findings",
)


def items_at(doc: ScopeDocument, cite: Cite) -> list:
    """The record's items whose citations overlap the cited lines."""
    if cite.page is None or cite.layer:
        return []
    return [
        item
        for item in doc.record.items()
        if (c := item.printed.citation).page == cite.page
        and c.first_line <= cite.last
        and cite.first <= c.last_line
    ]


# Least reviewed first: what a chip covering several items shows.
REVIEW_ORDER = ("awaiting", "unread", "signed_off", "confirmed", "corrected")


def _least_reviewed(doc: ScopeDocument, items: list):
    """The item of `items` least far through review, and its state."""
    if not items:
        return None, review_state(doc, None)
    states = [(REVIEW_ORDER.index(review_state(doc, i)), n, i) for n, i in
              enumerate(items)]  # fmt: skip
    rank, _, item = min(states)
    return item, REVIEW_ORDER[rank]


def review_state(doc: ScopeDocument, item) -> str:
    if wrong_patient(doc.record):
        return "awaiting"
    status = item.provenance.status.value if item and item.provenance else None
    if status == "clinician_corrected" or (item and item.corrections):
        return "corrected"
    if status == "clinician_confirmed":
        return "confirmed"
    if status == "low_confidence":
        return "awaiting"
    if doc.status == "verified":
        return "signed_off"
    return "unread"


def chips(answer: str, scope: Scope) -> list[dict]:
    """One chip per distinct citation in the answer, in the order quoted."""
    out, seen = [], set()
    for cite in citations_in(answer):
        text = cite.text()
        if text in seen:
            continue
        seen.add(text)
        doc = scope.document(cite.target) if cite.kind == "document" else None
        if doc is None:
            continue  # the check let no such citation through
        item, review = _least_reviewed(doc, items_at(doc, cite))
        other = (
            scope.open_document_id is not None
            and doc.document_id != scope.open_document_id
        )
        out.append(
            {
                "cite": text,
                "document_id": doc.document_id,
                "page": cite.page,
                "first_line": cite.first,
                "last_line": cite.last,
                "text_layer": cite.layer,
                "item_id": item.id if item is not None else None,
                "review": review,
                "document": doc.describe(),
                "other_document": other,
            }
        )
    return out
