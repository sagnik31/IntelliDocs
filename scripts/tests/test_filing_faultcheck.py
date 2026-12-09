"""
The filing fault check (evals/filing_faultcheck.py) and its cases
(scripts/evals/filing/cases.json): the cases are in step with the answer
keys, the check passes at its committed baseline, and its gate fails on a
planted merge, a name filed with none, a re-filed placed document and a
drop below the baseline.
"""

import json

import pytest

import domains
from dataset import filing as filing_cases
from evals import filing_faultcheck as fc


def test_the_cases_are_in_step_with_the_answer_keys():
    assert fc.CASES.read_text(encoding="utf-8") == filing_cases.render(), (
        "scripts/evals/filing/cases.json is out of date: run `python -m dataset.filing`"
    )


def test_every_pack_with_filing_has_cases_and_a_document_without_a_name():
    data = fc.cases()
    assert {e["domain"] for e in data["entities"]} == set(domains.names())
    # d16 is uploaded to one patient and names another: an entity of its own.
    assert any(e["documents"] == ["d16"] for e in data["entities"])
    assert {"domain": "medical", "document": "d17"} in data["unnamed"]


def test_the_check_passes_at_its_baseline(capsys):
    assert fc.main([]) == 0
    out = capsys.readouterr().out
    assert "filing fault check: ok" in out


def test_every_clean_name_files_with_its_entity():
    _, problems = fc.folders_of(fc.cases())
    assert problems == []


def baseline():
    return json.loads(fc.BASELINE.read_text(encoding="utf-8"))


def test_the_gate_fails_on_a_planted_merge(monkeypatch):
    medical = domains.get("medical").filing
    # Every patient's key is the surname alone: Arjun Menon and others merge.
    monkeypatch.setattr(
        type(medical), "match_key", lambda self, name: (name.split() or [None])[-1]
    )
    results, problems, _ = fc.run()
    failures = fc.gate(results, problems, baseline())
    assert any(f.startswith("merged:") for f in failures)


def test_the_gate_fails_when_a_name_is_filed_with_none(monkeypatch):
    vendor = domains.get("finance").filing
    monkeypatch.setattr(type(vendor), "match_key", lambda self, name: name or "blank")
    results, problems, _ = fc.run()
    failures = fc.gate(results, problems, baseline())
    assert any(f.startswith("filed with no name:") for f in failures)


def test_the_gate_fails_when_a_placed_document_is_filed_by_its_name(monkeypatch):
    real = fc.filing.decide

    def ignores_placement(**kwargs):
        return real(**{**kwargs, "placed": None})

    monkeypatch.setattr(fc.filing, "decide", ignores_placement)
    results, problems, _ = fc.run()
    assert any("re-filed" in p for p in problems)
    assert fc.gate(results, problems, baseline())


def test_the_gate_fails_below_the_baseline():
    results, problems, _ = fc.run()
    raised = baseline()
    raised["classes"]["same"]["rate"] = 1.01
    failures = fc.gate(results, problems, raised)
    assert any("below the baseline" in f for f in failures)


@pytest.mark.parametrize("kind", ["patient", "vendor"])
def test_each_fault_class_makes_variants(kind):
    vocab = fc.cases()["vocabulary"][kind]
    name = "Mr. Meera Iyer" if kind == "patient" else "Kaveri Office Supplies Pvt. Ltd."
    same = dict(fc.same_faults(name, kind, vocab))
    assert {"case_upper", "spaces_doubled", "punctuation_dropped"} <= set(same)
    assert ("title_dropped" if kind == "patient" else "suffix_dropped") in same
    different = dict(fc.different_faults(name, kind, vocab, ["Rohan Kulkarni"]))
    assert {"one_letter_changed", "initials_only", "surname_missing"} <= set(different)
    assert dict(fc.unassigned_faults(name))["blank"] == ""
