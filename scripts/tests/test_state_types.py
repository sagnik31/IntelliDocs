"""
Every pack's types the graph state holds (domains/state_types.py): each
union lists every pack's model of its kind, in the registry's order, so a
checkpoint holding any pack's parse, record, findings or type reads back
into that pack's model, and the core's state names no pack.
"""

import ast
import typing
from pathlib import Path

import domains
from domains.state_types import AnyDocType, AnyFinding, AnyParse, AnyRecord
from pipeline.parts import PartResult
from record.pages_only import PagesOnlyRecord, PagesOnlyType

SRC = Path(__file__).resolve().parents[1] / "src"


def test_the_union_lists_every_packs_parse_models_in_registry_order():
    expected = []
    for pack in domains.packs().values():
        for model in pack.parse_models.values():
            if model not in expected:
                expected.append(model)
    assert list(typing.get_args(AnyParse)) == expected


def _parses():
    from dataset_records import PARSED_IDS, key, parse_of
    from evals import finance_faultcheck as invoices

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


def test_the_record_finding_and_type_unions_have_one_per_pack_in_registry_order():
    """Then, for the record and the type, the stand-in's for documents no
    pack reads (the same model under both of its names)."""
    names = list(domains.packs())
    packs = [m.__module__.split(".")[1] for m in typing.get_args(AnyFinding)]
    assert packs == names
    records = typing.get_args(AnyRecord)
    assert [m.__module__.split(".")[1] for m in records[:-1]] == names
    assert records[-1] is PagesOnlyRecord
    types = [pack.document_types for pack in domains.packs().values()]
    stand_in = {s.document_types for s in domains.stand_ins().values()}
    assert stand_in == {PagesOnlyType}
    assert list(typing.get_args(AnyDocType)) == [*types, PagesOnlyType]


def test_the_pipeline_imports_no_pack():
    """The core's pipeline names packs only through the registry and its
    state types."""
    allowed = {"domains", "domains.state_types"}
    for path in sorted((SRC / "pipeline").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            elif isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            else:
                continue
            for module in modules:
                if module.startswith("domains"):
                    assert module in allowed, f"{path.name} imports {module}"
