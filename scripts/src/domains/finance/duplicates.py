"""
Which invoices repeat an earlier one. The duplicate check (LC-48: same
vendor, same number) can flag both invoices of a pair, so the flag alone
doesn't say which to leave out. Spend leaves the later uploads out, and the
folder summary says how much of its total they are; both ask here, so the
two always agree. See docs/finance.md#spend.
"""

from collections.abc import Iterable

from domains.finance.currency import currency
from domains.finance.record import InvoiceRecord
from domains.finance.validators import InvoicePeer, _key, peer_of, same_vendor
from record.review import signal_ids

DUPLICATE_SIGNAL = "LC-48"


def flagged(record: InvoiceRecord) -> bool:
    """Whether the duplicate check flagged this invoice."""
    p = record.document.provenance
    return p is not None and DUPLICATE_SIGNAL in signal_ids(p.low_confidence_reasons)


def _same_invoice(a: InvoicePeer, b: InvoicePeer) -> bool:
    number = _key(a.invoice_number)
    return (
        number is not None
        and number == _key(b.invoice_number)
        and same_vendor(a.vendor_gstin, a.vendor_name, b.vendor_gstin, b.vendor_name)
    )


def later_duplicates(invoices: Iterable[tuple[str, InvoiceRecord]]) -> dict[str, str]:
    """
    Of invoices given in upload order as (document id, record), each flagged
    one that repeats an earlier one, with the id of the one it repeats. The
    earlier one is never itself in the answer's keys: of three copies, the
    second and third both repeat the first. A flagged invoice whose twin
    isn't among those given repeats nothing here.
    """
    kept: dict[str, list[tuple[str, InvoicePeer]]] = {}
    later: dict[str, str] = {}
    for document_id, record in invoices:
        peers = kept.setdefault(currency(record), [])
        me = peer_of(record)
        if flagged(record):
            earlier = next((i for i, peer in peers if _same_invoice(me, peer)), None)
            if earlier is not None:
                later[document_id] = earlier
                continue
        peers.append((document_id, me))
    return later
