"""
The domain packs' registry and protocol (docs/adr/0018-domain-packs.md).
"""

import pytest

import domains
from domains.base import DomainPack
from pipeline import prompts


def test_the_registry_is_fixed_and_has_no_default_pack():
    assert "medical" in domains.names()
    for missing in (None, "", "not-a-pack", "invoices"):
        with pytest.raises(KeyError):
            domains.get(missing)
    with pytest.raises(KeyError):
        domains.of_state({})


@pytest.mark.parametrize("name", domains.names())
def test_every_pack_implements_the_protocol(name):
    pack = domains.get(name)
    assert isinstance(pack, DomainPack)
    assert pack.name == name
    assert pack.version
    assert pack.other_type in pack.document_types
    assert pack.other_type not in pack.parse_models
    assert set(pack.parse_prompts) == set(pack.parse_models)
    for prompt_name in (
        pack.classify_prompt,
        pack.repair_prompt,
        *pack.parse_prompts.values(),
    ):
        assert prompt_name in pack.prompt_files
    for path in pack.prompt_files.values():
        assert path.is_file(), path


@pytest.mark.parametrize("name", ["other", "undecided"])
def test_the_stand_ins_implement_the_protocol_and_are_not_packs(name):
    stand_in = domains.get(name)
    assert isinstance(stand_in, DomainPack)
    assert stand_in.name == name
    assert stand_in.version
    assert name not in domains.names()
    assert stand_in.other_type in stand_in.document_types
    assert not stand_in.parse_models and not stand_in.parse_prompts
    assert not stand_in.signal_rows
    assert domains.of_state({"domain": name}) is stand_in


def test_prompt_names_never_clash_across_the_core_and_the_packs():
    seen = dict(prompts.FILES)
    for pack in domains.packs().values():
        for name in pack.prompt_files:
            assert name not in seen, name
            seen[name] = pack.prompt_files[name]
    assert prompts.all_files() == seen


def test_a_prompt_name_finds_its_pack():
    medical = domains.get("medical")
    assert prompts.pack_of_prompt("parse_lab_report") is medical
    assert prompts.pack_of_prompt("parse_lab_report+repair_parse+tools") is medical
    with pytest.raises(KeyError):
        prompts.pack_of_prompt("extract_page")


def test_every_state_names_its_pack():
    from pipeline.state import initial_state

    for name in domains.names():
        state = initial_state("doc-1", domain=name)
        assert state["domain"] == name
        assert domains.of_state(state) is domains.get(name)


def test_a_loaded_record_names_its_pack_and_a_medical_one_names_none():
    from types import SimpleNamespace

    assert domains.of_loaded(SimpleNamespace(domain="finance")).name == "finance"
    assert domains.of_loaded(SimpleNamespace()).name == "medical"


def test_each_pack_gives_the_tools_its_item_groups():
    assert domains.get("finance").item_groups == {"line_items": "line_item"}
    assert domains.get("medical").item_groups["observations"] == "lab_result"
    assert domains.get("finance").in_doubt(object()) is False
