"""
The chat's answer-check fault check (evals/chat_faultcheck.py): correct
answers built from the answer keys pass, and the injected faults are
stopped at least as often as the committed baseline says. No model.
"""

import json

from chat.check import check
from domains.medical.chat import REFUSAL
from evals import chat_faultcheck as cf


def test_the_gate_passes_against_the_committed_baseline():
    result = cf.run()
    baseline = json.loads(cf.BASELINE.read_text(encoding="utf-8"))
    assert result.clean > 100
    assert cf.gate(result, baseline) == []
    assert set(baseline) == set(cf.FAULTS)


# A changed digit, or a line number given as the value, passes only when
# the cited line prints that number too (a range bound): the known blind spot.
BLIND = {"invented_number", "changed_number", "line_number_as_value"}


def test_every_fault_but_a_number_the_line_prints_is_always_caught():
    result = cf.run()
    for fault in cf.FAULTS:
        if fault not in BLIND:
            assert result.caught[fault] == result.injected[fault], fault


def test_a_line_number_given_as_the_value_passes_only_when_its_line_prints_it():
    scopes = cf.scopes()
    for case in cf.cases(scopes):
        v = cf.line_number_value(case.value, [case.cite])
        if v is None:
            continue
        reply = cf.FAULTS["line_number_as_value"](case, scopes)
        if check(case.question, reply, case.session, refusal=REFUSAL).ok:
            cited = [t for q, t, _ in case.session.entries if q.text() == case.cite]
            assert any(v in cf.numbers(t) for t in cited), case.cite


def test_a_page_and_line_in_words_within_the_returned_citation_passes():
    scopes = cf.scopes()
    case = next(cf.cases(scopes))
    (q,) = cf.citations_in(case.cite)
    for phrase in (
        f"on line {q.first} of page {q.page}",
        f"page {q.page}, line {q.first}",
    ):
        reply = case.answer(extra=f", {phrase}")
        assert check(case.question, reply, case.session, refusal=REFUSAL).ok, reply


def test_every_pack_catches_a_line_named_outside_the_citation():
    from evals import finance_chat_faultcheck as finance
    from evals import mixed_chat_faultcheck as mixed

    for result in (cf.run(), finance.run(), mixed.run()):
        n = result.injected["line_outside_citation"]
        assert n > 0 and result.caught["line_outside_citation"] == n


def test_a_drop_below_the_baseline_fails_the_gate():
    result = cf.Result(clean=1)
    for fault in cf.FAULTS:
        result.injected[fault], result.caught[fault] = 10, 10
    result.caught["missing_citation"] = 9
    base = {f: {"injected": 10, "caught": 10} for f in cf.FAULTS}
    assert cf.gate(result, base) == ["missing_citation: caught 9/10, baseline 10/10"]
    assert "no baseline" in cf.gate(result, {})[0]


def test_a_clean_answer_that_fails_fails_the_gate():
    result = cf.Result(clean=1, clean_failed=["d01 obs-1: no_citation"])
    base = {f: {"injected": 0, "caught": 0} for f in cf.FAULTS}
    assert cf.gate(result, base) == ["clean answer failed: d01 obs-1: no_citation"]


def test_the_faults_are_built_from_what_the_tool_returned():
    scopes = cf.scopes()
    case = next(cf.cases(scopes))
    assert (
        check(case.question, case.answer(), case.session, refusal=REFUSAL).kind
        == "answered"
    )
    other = cf.FAULTS["other_patient_document"](case, scopes)
    own = {d.document_id for d in scopes[case.patient].documents}
    assert not any(doc in other for doc in own)
    assert case.cite not in cf.FAULTS["missing_citation"](case, scopes)


def test_a_fault_class_with_no_injections_fails_the_gate():
    # 0/0 must not count as matching a baseline that injected faults.
    result = cf.Result(clean=1)
    base = {f: {"injected": 10, "caught": 10} for f in cf.FAULTS}
    failures = cf.gate(result, base)
    assert failures == [f"{f}: no faults injected, baseline 10/10" for f in cf.FAULTS]


def test_a_baselined_fault_class_the_run_does_not_know_fails_the_gate():
    result = cf.Result(clean=1)
    for fault in cf.FAULTS:
        result.injected[fault], result.caught[fault] = 10, 10
    base = {f: {"injected": 10, "caught": 10} for f in cf.FAULTS}
    base["retired_fault"] = {"injected": 5, "caught": 5}
    assert cf.gate(result, base) == ["retired_fault: no faults injected, baseline 5/5"]


def test_the_mixed_gate_passes_against_its_committed_baseline():
    from evals import mixed_chat_faultcheck as mixed

    result = mixed.run()
    baseline = json.loads(mixed.BASELINE.read_text(encoding="utf-8"))
    assert result.clean > 100 and not result.clean_failed
    assert cf.gate(result, baseline, mixed.FAULT_NAMES) == []
    assert set(baseline) == set(mixed.FAULT_NAMES)
    # Every fault but a number the cited line prints is always caught.
    for fault in mixed.FAULT_NAMES:
        if fault not in BLIND:
            assert result.caught[fault] == result.injected[fault], fault
