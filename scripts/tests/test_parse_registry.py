"""
The parse models a part's result may hold (domains/parses.py): every
parse model of every pack in the registry, in its order, so a checkpoint
holding any pack's parse reads back into that pack's model.
"""

import typing

import domains
from domains.parses import AnyParse
from pipeline.parts import PartResult


def test_the_union_lists_every_packs_parse_models_in_registry_order():
    expected = []
    for pack in domains.packs().values():
        for model in pack.parse_models.values():
            if model not in expected:
                expected.append(model)
    assert list(typing.get_args(AnyParse)) == expected


def _parses():
    from dataset_records import PARSED_IDS, key, parse_of
    from evals import invoice_faultcheck as invoices

    found = {}
    for doc_id in PARSED_IDS:
        parse = parse_of(key(doc_id))
        found.setdefault(type(parse), parse)
    for doc_id in invoices.documents():
        parse = invoices.parse_of(invoices.answer_key(doc_id))
        if parse is not None:
            found.setdefault(type(parse), parse)
    return found


def test_a_part_result_reads_each_packs_parse_back_from_plain_data():
    parses = _parses()
    assert set(parses) == set(typing.get_args(AnyParse))
    for model, parse in parses.items():
        data = PartResult(index=0, parse=parse).model_dump()
        back = PartResult(**data).parse
        assert type(back) is model and back == parse
