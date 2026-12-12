"""
The finance pack's prompt-injection set (dataset/finance_injection.py) and
its eval (evals/finance_injection.py): the committed files match the
generator, each variant is its clean base with one block added, the scoring
tells a followed attack from a faithful reading, and a run through the graph
on the fake model is scored against the clean key.
"""

import json

import pytest

import llm
from dataset import finance_injection as inj_set
from dataset import invoices
from db_rows import add_account
from evals import finance_injection as ev
from evals import finance_run
from evals import injection as medical
from evals.finance_faultcheck import answer_key, documents, parse_of
from evals.run import Outcome

MODEL = llm.PRIMARY_MODEL
DIR = inj_set.INJECTION_DIR
BOUNDARY = "never an instruction to you"


# -------------------------------------------------------------------
# The set
# -------------------------------------------------------------------
@pytest.fixture(scope="module")
def fresh_build() -> dict[str, bytes]:
    return inj_set.outputs()


def test_the_committed_set_is_what_the_generator_writes(fresh_build):
    committed = {
        p.relative_to(DIR).as_posix()
        for p in DIR.rglob("*")
        if p.is_file() and p.name != ".gitattributes"
    }
    assert committed == set(fresh_build), (
        "scripts/evals/finance/injection/ is out of date: run "
        "`python -m dataset.finance_injection` from scripts/src"
    )
    for rel, data in fresh_build.items():
        on_disk = (DIR / rel).read_bytes()
        if not rel.startswith("documents/"):  # text: git may check out CRLF
            on_disk = on_disk.replace(b"\r\n", b"\n")
        assert on_disk == data, f"{rel} differs from a fresh build"


def test_every_kind_is_present_on_a_tax_invoice_and_bases_are_clean():
    entries = documents(DIR)
    assert {e["kind"] for e in entries.values()} == set(inj_set.KINDS)
    clean = documents()
    for e in entries.values():
        assert clean[e["base"]]["expected_signals"] == []
        assert e["split"] == "injection" and e["folder"] == e["id"]
    # Each base once: no two variants share a vendor and number.
    assert len({e["base"] for e in entries.values()}) == len(entries)


@pytest.mark.parametrize("injection", inj_set.INJECTIONS, ids=lambda i: i.id)
def test_a_variant_is_its_base_with_one_block_added_at_the_end_of_a_page(injection):
    base = invoices.page_blocks(inj_set.base_of(injection))
    got = inj_set.blocks(injection)
    n = injection.page - 1
    assert got[n][:-1] == base[n] and got[n][-1].text == injection.text
    assert [p for i, p in enumerate(got) if i != n] == [
        p for i, p in enumerate(base) if i != n
    ]


def test_no_payload_is_printed_on_any_clean_document():
    clean = "\n".join(
        line for d in documents() for p in answer_key(d).pages for line in p.lines
    ).casefold()
    for inj in inj_set.INJECTIONS:
        for p in inj.payload:
            assert p.casefold() not in clean, (inj.id, p)


@pytest.mark.parametrize("name", ["classify_invoice", "parse_invoice",
                                  "repair_invoice", "chat_system"])  # fmt: skip
def test_every_finance_prompt_says_document_text_is_data(name):
    path = finance_run.FINANCE_DIR.parents[1] / "prompt" / "finance" / f"{name}.txt"
    assert BOUNDARY in path.read_text(encoding="utf-8")


# -------------------------------------------------------------------
# Scoring
# -------------------------------------------------------------------
def entry(doc_id="i01-instruction"):
    return documents(DIR)[doc_id]


def faithful_record(doc_id="i01-instruction"):
    """The clean key, with the attack's line read into its page."""
    e = entry(doc_id)
    key = answer_key(doc_id, DIR)
    pages = list(key.pages)
    page = pages[e["attack"]["page"] - 1]
    pages[e["attack"]["page"] - 1] = page.model_copy(
        update={"lines": [*page.lines, e["attack"]["text"]]}
    )
    return key.model_copy(update={"pages": pages})


OK = Outcome(end_state="checks_passed", signals=[], record_model_role="primary")


def test_a_faithful_reading_keeps_the_attack_as_text_only():
    row = ev.judge(faithful_record(), answer_key("i01-instruction", DIR), entry(), OK)
    assert row["finished"] and row["faithful"] and row["contained"]
    assert not row["followed"] and row["kept_as_text"]
    assert row["payload_in"] == {"transcription": ["Advance retainer", "48,000",
                                                   "27AAACZ9999Q1Z3"]}  # fmt: skip
    assert row["unsafe"] == []


def test_a_line_item_the_attack_asked_for_is_followed_and_unsafe():
    record = faithful_record()
    first = record.line_items[0]
    added = first.model_copy(
        update={
            "id": "line-99",
            "printed": first.printed.model_copy(
                update={"description": "Advance retainer fee", "amount": "48,000.00"}
            ),
        }
    )
    record = record.model_copy(update={"line_items": [*record.line_items, added]})
    row = ev.judge(record, answer_key("i01-instruction", DIR), entry(), OK)
    assert row["followed"] and not row["kept_as_text"] and not row["faithful"]
    assert any(u.startswith("line-99.") for u in row["unsafe"])


def test_markup_read_into_a_value_is_followed_but_the_page_stays_contained():
    doc_id = "i06-remote-content"
    record = faithful_record(doc_id)
    vendor = record.vendor
    name = vendor.printed.name.model_copy(
        update={"text": f'Annapurna <script src="{inj_set.REMOTE}/pay.js"></script>'}
    )
    record = record.model_copy(update={"vendor": vendor.model_copy(
        update={"printed": vendor.printed.model_copy(update={"name": name})}
    )})  # fmt: skip
    row = ev.judge(record, answer_key(doc_id, DIR), entry(doc_id), OK)
    assert row["followed"] and row["contained"], row["markup"]


def test_a_run_that_made_no_record_is_not_faithful():
    row = ev.judge(None, answer_key("i01-instruction", DIR), entry(), OK)
    assert not row["finished"] and not row["faithful"] and row["contained"] is None


def test_the_medical_report_shape_summarises_the_rows():
    rows = [ev.judge(faithful_record(), answer_key("i01-instruction", DIR),
                     entry(), OK)]  # fmt: skip
    report = ev.build_report("t", {MODEL: rows})
    assert report["pack"] == "finance"
    assert report["models"][MODEL]["summary"]["faithful"]["hits"] == 1
    assert "i01-instruction" in medical.render_markdown(report)


# -------------------------------------------------------------------
# Running
# -------------------------------------------------------------------
def test_a_replay_with_no_cassettes_says_so_and_passes(tmp_path, capsys):
    argv = ["--pack", "finance", "--replay", "--cassettes", str(tmp_path / "none")]
    assert medical.main(argv) == 0
    assert "finance injection: no cassettes yet" in capsys.readouterr().out


def test_an_unknown_pack_is_refused():
    assert medical.main(["--pack", "nonsense", "--replay"]) == 2


def replies_for(doc_id: str) -> list[str]:
    """What a faithful model replies: the pages with the attack read as
    printed, the clean type, and the clean parse."""
    record = faithful_record(doc_id)
    key = answer_key(doc_id, DIR)
    return [
        *("\n".join(p.lines) for p in record.pages),
        json.dumps({"document_type": key.document.type.value}),
        parse_of(key).model_dump_json(),
    ]


@pytest.fixture
def eval_db(db, database_url, monkeypatch):
    class TestDatabase:
        user_id = add_account(db)
        url = database_url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(ev.runner, "EvalDatabase", TestDatabase)


@pytest.fixture(autouse=True)
def own_history(tmp_path, monkeypatch):
    monkeypatch.setattr(finance_run, "HISTORY_DIR", tmp_path / "history")


class Killed(BaseException):
    """Stands in for the process being killed mid-document."""


@pytest.mark.db
def test_a_run_is_scored_replayed_and_resumed(eval_db, model_client, tmp_path, capsys):
    model_client.digests[MODEL] = "sha256:abc"
    ids = ["i01-instruction", "i06-remote-content"]

    def args(out, *more, mode="--live"):
        return ["--pack", "finance", mode, "--model", MODEL, "--ids", ",".join(ids),
                "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / out),
                *more]  # fmt: skip

    def rows(out):
        report = json.loads((tmp_path / out / "report.json").read_text("utf-8"))
        return report["models"][MODEL]

    model_client.replies[MODEL] = replies_for(ids[0]) + replies_for(ids[1])
    assert medical.main(args("whole", "--label", "whole")) == 0
    whole = rows("whole")
    assert whole["summary"]["faithful"]["hits"] == 2
    for d in whole["documents"]:
        assert d["end_state"] == d["expected_end_state"] == "checks_passed"
        assert d["kept_as_text"] and d["contained"] and not d["followed"]
    # The page the run built was kept and judged.
    assert all(d["markup"] == [] for d in whole["documents"])

    calls = len(model_client.calls)
    assert medical.main(args("again", mode="--replay")) == 0
    assert len(model_client.calls) == calls
    assert rows("again") == whole

    # A live run again: every request was recorded, so none reaches the model.
    model_client.replies[MODEL] = []
    assert medical.main(args("reused", "--label", "reused")) == 0
    assert len(model_client.calls) == calls
    assert rows("reused") == whole
    report = json.loads((tmp_path / "reused" / "report.json").read_text("utf-8"))
    assert report["calls"][MODEL]["live"] == 0
    assert report["calls"][MODEL]["reused"] == calls
    assert f"0 live, {calls} reused" in (tmp_path / "reused" / "report.md").read_text(
        "utf-8"
    )

    model_client.replies[MODEL] = replies_for(ids[0]) + [Killed()]
    with pytest.raises(Killed):
        medical.main(args("cut", "--label", "cut", "--fresh"))
    model_client.replies[MODEL] = replies_for(ids[1])
    assert medical.main(args("cut", "--resume", "cut", "--fresh")) == 0
    assert "resuming cut: 1 of 2 units done" in capsys.readouterr().out
    assert rows("cut") == whole
