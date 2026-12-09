"""
Filing an invoice or receipt by its vendor: the printed vendor name and its
match key. The key is the name folded for case and width (NFKC), "&" read
as "and", punctuation as spaces, and a trailing company suffix dropped
("Pvt. Ltd.", "Private Limited", "LLP" and the others in SUFFIXES), so the
ways one firm prints its name file together. Two firms whose names differ
only by such a suffix file together too, until a person splits them. A name
that is only a suffix, or has an unreadable part, has no key.
See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

from __future__ import annotations

import re
import unicodedata

from domains.finance.record import InvoiceRecord
from pipeline.signals import UNREADABLE
from record.common import PrintedText

# Company suffixes as words, once punctuation is read as spaces; the longest
# is dropped first, and the next one after it ("OPC Private Limited").
SUFFIXES = tuple(
    tuple(s.split())
    for s in sorted(
        [
            "private limited", "pvt ltd", "pvt limited", "private ltd", "p ltd",
            "pvt", "private", "limited", "ltd", "llp", "l l p", "opc", "inc",
            "incorporated", "corporation", "corp", "plc", "pte ltd", "gmbh",
        ],
        key=lambda s: -len(s.split()),
    )
)  # fmt: skip


def _drop_suffix(words: list[str]) -> list[str]:
    for suffix in SUFFIXES:
        if len(words) > len(suffix) and tuple(words[-len(suffix) :]) == suffix:
            return words[: -len(suffix)]
    return words


class VendorFiling:
    entity = "vendor"
    # The "for patient X" hint is a medical rule: an invoice is filed by its
    # vendor's printed name.
    takes_hint = False

    def printed_name(self, record: InvoiceRecord) -> PrintedText | None:
        vendor = record.vendor
        return vendor.printed.name if vendor is not None else None

    def match_key(self, name: str) -> str | None:
        if UNREADABLE in name.lower():
            return None
        text = unicodedata.normalize("NFKC", name).casefold().replace("&", " and ")
        words = re.sub(r"[^\w]+", " ", text).split()
        if tuple(words) in SUFFIXES:  # only a suffix: no name to file by
            return None
        words = _drop_suffix(_drop_suffix(words))
        return " ".join(words) or None


FILING = VendorFiling()
