"""Currency boundaries shared by Spend, summaries and invoice tools."""

from collections.abc import Iterable, Callable
from typing import TypeVar

from domains.finance.derive import currency_code
from domains.finance.record import InvoiceRecord

T = TypeVar("T")


def currency(record: InvoiceRecord) -> str:
    printed = record.details.printed.currency if record.details else None
    return currency_code(printed.text if printed else None)


def by_currency(items: Iterable[T], code: Callable[[T], str]) -> dict[str, list[T]]:
    groups: dict[str, list[T]] = {}
    for item in items:
        groups.setdefault(code(item), []).append(item)
    return dict(sorted(groups.items()))
