"""
A folder's summary page, built by code from the computed facts
(summary/facts.py), and its print layout. Only the overview is
model-written, and it is shown only when it passed its check
(summary/overview.py); it is escaped like every other value.
See docs/adr/0001-extract-and-display.md.

Layout:
  header      invoices included, dates, what is flagged or left out
  totals      every invoice total added up, and how much of it is possible
              duplicates; then by vendor, by month and by tax head, each
              sum with the lines it was worked out from
  invoices    every invoice in date order, with its state
  overview    the checked model-written sentences
  footer      that amounts are as printed, and this is not advice

Every amount cites where it is printed: document number (D1, D2, ... in
date order, as the invoice list numbers them), page and lines.
"""

import re
from datetime import datetime

from domains.finance.summary.facts import Facts, Group, Source, money
from domains.finance.summary.overview import Overview
from domains.finance.views import STATE
from views.html import esc, page

TEXT = {
    "title": "Folder summary",
    "included": "Invoices and receipts included",
    "others": "Other documents (not invoices or receipts)",
    "dated": "Dated",
    "to": "to",
    "undated": "Undated invoices (left out of the totals by month)",
    "generated": "Generated",
    "flagged": "Awaiting review (flagged)",
    "duplicates": "Possible duplicates flagged",
    "not_included": "Documents not included: still processing, stopped, failed, or not read yet",
    "no_total": "Invoices whose total wasn't read as a number (left out of every sum)",
    "totals": "Totals",
    "all": "All invoice totals",
    "repeated_one": "Includes {amount} from 1 possible duplicate of another "
    "invoice here. Spend leaves it out.",
    "repeated_many": "Includes {amount} from {count} possible duplicates of other "
    "invoices here. Spend leaves them out.",
    "by_vendor": "By vendor",
    "by_month": "By month",
    "by_tax": "By tax head",
    "vendor": "Vendor",
    "month": "Month",
    "tax": "Tax",
    "count": "Invoices",
    "amount": "Amount",
    "sources": "Worked out from",
    "none": "No invoice total was read as a number.",
    "invoices": "Invoices",
    "doc": "",
    "date": "Date",
    "number": "Number",
    "total": "Total",
    "type": "Type",
    "state": "State",
    "file": "File",
    "duplicate": "possible duplicate",
    "undated_cell": "undated",
    "overview": "Overview",
    "overview_note": "Written by a language model from the facts above, and "
    "checked by code: every number and name in it is one of the facts.",
    "overview_left_out": "The overview was left out: the model's text named "
    "something that isn't in the facts.",
    "overview_no_model": "The overview was left out: the model was not available.",
    "derived": "derived",
    "footer": "Amounts are the invoices' printed amounts, read as numbers by "
    "code; every sum was worked out by code and cites each line it used. "
    "Not tax, legal or financial advice.",
    "print_printed": "Printed",
    "print_version": "IntelliDocs",
    "print_states": "Each document's state when printed",
    "print_sources": "Each amount cites its document (D1, D2, ... as listed "
    "under Invoices in date order), page and lines.",
    "gone": "no longer in the app",
}

TYPE_WORDS = {"tax_invoice": "Tax invoice", "receipt": "Receipt", "other": "Other"}


def _t(key: str) -> str:
    return esc(TEXT[key])


def _cite(s: Source) -> str:
    # data-document-id lets the app open the document at these lines; it is
    # an id, not case data.
    return (
        f'<cite data-doc="D{s.doc}" data-document-id="{esc(s.document_id)}" '
        f'data-page="{s.page}" data-lines="{s.lines}">{esc(s.text())}</cite>'
    )


def _sources(group: Group) -> str:
    return ", ".join(_cite(s) for s in group.sources)


def _group_table(facts: Facts, key: str, label_key: str, groups: list[Group]) -> str:
    rows = "".join(
        f'<tr data-group="{esc(g.label)}"><td>{esc(g.label)}</td><td>{g.count}</td>'
        f'<td class="v">{esc(facts.display(g))}</td>'
        f'<td class="src">{_sources(g)}</td></tr>'
        for g in groups
    )
    return (
        f'<h3>{_t(key)}</h3><table data-section="{esc(key)}"><thead><tr>'
        f"<th>{_t(label_key)}</th><th>{_t('count')}</th><th>{_t('amount')}</th>"
        f"<th>{_t('sources')}</th></tr></thead><tbody>{rows}</tbody></table>"
    )


def _header(facts: Facts, generated_at: datetime) -> str:
    rows = [(TEXT["included"], str(len(facts.invoices)))]
    if facts.others:
        rows.append((TEXT["others"], str(facts.others)))
    if facts.first is not None:
        rows.append(
            (
                TEXT["dated"],
                f"{facts.first.isoformat()} {TEXT['to']} {facts.last.isoformat()}",
            )
        )
    if facts.undated:
        rows.append((TEXT["undated"], str(facts.undated)))
    rows.append((TEXT["flagged"], str(facts.awaiting)))
    rows.append((TEXT["duplicates"], str(facts.duplicates)))
    if facts.no_total:
        rows.append((TEXT["no_total"], str(facts.no_total)))
    if facts.not_included:
        rows.append((TEXT["not_included"], str(facts.not_included)))
    rows.append((TEXT["generated"], generated_at.strftime("%Y-%m-%d %H:%M UTC")))
    body = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in rows)
    return f'<section data-section="header"><dl>{body}</dl></section>'


def _repeated(facts: Facts, group: Group) -> str:
    """What the total holds that Spend leaves out; nothing when they agree."""
    if not group.amounts:
        return ""
    text = TEXT["repeated_one" if group.count == 1 else "repeated_many"]
    text = text.format(amount=facts.display(group), count=group.count)
    return (
        f'<p data-item="repeated">{esc(text)} '
        f'<span class="src">{_sources(group)}</span></p>'
    )


def _totals(facts: Facts) -> str:
    if not facts.total.amounts:
        return f'<section data-section="totals"><h2>{_t("totals")}</h2><p>{_t("none")}</p></section>'
    repeats = {g.currency: g for g in facts.repeated.split()}
    parts = [
        f'<section data-section="totals"><h2>{_t("totals")}</h2>',
        "".join(
            f'<p data-item="all">{_t("all")}: <span class="derived"><span class="v">'
            f'{esc(facts.display(t))}</span> <span class="tag">{_t("derived")}</span>'
            f"</span> ({t.count} {_t('invoices').lower()}) "
            f'<span class="src">{_sources(t)}</span></p>'
            + _repeated(facts, repeats.get(t.currency, Group("")))
            for t in facts.totals
        ),
        _group_table(facts, "by_vendor", "vendor", facts.by_vendor),
    ]
    if facts.by_month:
        parts.append(_group_table(facts, "by_month", "month", facts.by_month))
    if facts.by_tax:
        parts.append(_group_table(facts, "by_tax", "tax", facts.by_tax))
    parts.append("</section>")
    return "".join(parts)


def _invoices(facts: Facts) -> str:
    rows = []
    for d in facts.documents:
        total = (
            f'<span class="v">{esc((d.total.currency + " " if facts.explicit_currency else "") + money(d.total.value))}</span> '
            f"{_cite(d.total.source)}"
            if d.total
            else ""
        )
        state = STATE.get(d.status, d.status)
        if d.duplicate:
            state += f"; {TEXT['duplicate']}"
        rows.append(
            f'<tr data-doc="D{d.number}" data-document-id="{esc(d.document_id)}">'
            f"<td>D{d.number}</td>"
            f"<td>{esc(d.date.isoformat() if d.date else TEXT['undated_cell'])}</td>"
            f"<td>{esc(TYPE_WORDS.get(d.type.value, d.type.value))}</td>"
            f"<td>{esc(d.vendor or '')}</td><td>{esc(d.invoice_number or '')}</td>"
            f"<td>{total}</td><td>{esc(state)}</td><td>{esc(d.name)}</td></tr>"
        )
    head = "".join(
        f"<th>{_t(k)}</th>"
        for k in ("doc", "date", "type", "vendor", "number", "total", "state", "file")
    )
    return (
        f'<section data-section="invoices"><h2>{_t("invoices")}</h2>'
        f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody>"
        "</table></section>"
    )


def _overview(overview: Overview) -> str:
    if overview.outcome == "shown":
        inner = f'<p class="overview">{esc(overview.text)}</p><p class="muted">{_t("overview_note")}</p>'
    elif overview.outcome == "no_model":
        inner = f'<p class="muted">{_t("overview_no_model")}</p>'
    else:
        inner = f'<p class="muted">{_t("overview_left_out")}</p>'
    return (
        f'<section data-section="overview"><h2>{_t("overview")}</h2>{inner}</section>'
    )


def summary_html(facts: Facts, overview: Overview, *, generated_at: datetime) -> str:
    body = "\n".join(
        [
            f"<h1>{_t('title')}</h1>",
            _header(facts, generated_at),
            _overview(overview),
            _totals(facts),
            _invoices(facts),
            f"<footer>{_t('footer')}</footer>",
        ]
    )
    return page(TEXT["title"], body)


_DOC_ROW = re.compile(r'<tr data-doc="D(\d+)" data-document-id="([^"]+)">')


def summary_print_html(
    summary_html: str,
    *,
    statuses: dict[str, str],
    version: str,
    printed_at: datetime,
) -> str:
    """
    The stored folder summary in its print layout: a header first in its
    body, with each listed document's state now (`statuses`, by id, of the
    folder's live documents; one not there was deleted since).
    """
    if "<body>\n" not in summary_html:
        raise ValueError("not a page built by the folder summary")
    items = "".join(
        f"<li>D{esc(n)}: {esc(STATE.get(statuses[i], statuses[i]) if i in statuses else TEXT['gone'])}</li>"
        for n, i in _DOC_ROW.findall(summary_html)
    )
    header = (
        '<div class="print-header" data-section="print-header">'
        f"<p><strong>{_t('print_version')} {esc(version)}</strong> · "
        f"{_t('print_printed')} {esc(printed_at.strftime('%Y-%m-%d %H:%M'))}</p>"
        + (f"<p>{_t('print_states')}:</p><ul>{items}</ul>" if items else "")
        + f'<p class="muted">{_t("print_sources")}</p></div>'
    )
    return summary_html.replace("<body>\n", "<body>\n" + header + "\n", 1)
