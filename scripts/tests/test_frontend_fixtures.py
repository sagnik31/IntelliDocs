"""
The frontend's tests run on synthetic records (frontend/src/record/fixtures):
a medical document's and an invoice's. These checks keep each a valid
stored record of its pack, so the frontend's tests follow the real schema:
a change to a record's shape fails here until the fixture, and what the
document page shows, are updated with it.
"""

import json
from pathlib import Path

import pytest

import domains
from domains.finance.record import InvoiceRecord
from domains.medical.record.document import DocumentRecord

FIXTURES = (
    Path(__file__).resolve().parents[2] / "frontend" / "src" / "record" / "fixtures"
)


def fixture_files():
    return sorted(FIXTURES.glob("*.json"))


def test_there_is_a_fixture_of_each_pack():
    packs = {
        json.loads(p.read_text("utf-8")).get("domain", domains.MEDICAL)
        for p in fixture_files()
    }
    assert packs == {domains.MEDICAL, domains.FINANCE}, f"fixtures in {FIXTURES}"


def _citations(record):
    if isinstance(record, DocumentRecord):
        return [item.printed.citation for item in record.items()]
    out = [i.printed.citation for i in record.line_items]
    for _, holder in record.holders():
        printed = getattr(holder, "printed", None)
        for name in type(printed).model_fields if printed is not None else ():
            value = getattr(printed, name)
            if hasattr(value, "citation") and hasattr(value, "text"):
                out.append(value.citation)
    return out


@pytest.mark.parametrize("path", fixture_files(), ids=lambda p: p.name)
def test_each_fixture_is_a_valid_record(path):
    data = json.loads(path.read_text("utf-8"))
    model = InvoiceRecord if data.get("domain") == domains.FINANCE else DocumentRecord
    record = model.model_validate(data)
    # Every citation's quote is the text of its lines, as the pipeline stores it.
    for c in _citations(record):
        assert record.pages[c.page - 1].quote(c.first_line, c.last_line) == c.quote


def test_the_invoice_fixture_is_its_own_reviewed_view():
    path = FIXTURES / "invoice.json"
    data = json.loads(path.read_text("utf-8"))
    view = domains.get(domains.FINANCE).load_record(data)
    assert view.model_dump(mode="json") == data
