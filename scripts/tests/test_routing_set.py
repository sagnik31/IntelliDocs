"""
The routing eval set (dataset/routing.py): the committed files match the
generator, every entry has its files and a domain the router knows, and no
text is shared with the labelled examples the embedding step compares with.
The held-out set (dataset/routing_heldout.py) shares no text with either.
"""

import json
from collections import Counter
from pathlib import Path

import pytest

import domains
from dataset import routing, routing_heldout
from evals import routing_faultcheck as fc

DIR = routing.ROUTING_DIR
EVALS = routing.EVALS_DIR
# Beside the generator's files: the held-out set, with its own generator,
# and what the routing eval writes (evals/routing_eval.py).
HELDOUT = "heldout.json"
EVAL_OUTPUTS = ("cassettes", "reports")
EXAMPLES = Path(__file__).resolve().parents[1] / "routing"


@pytest.fixture(scope="module")
def fresh_build() -> dict[str, bytes]:
    return routing.outputs()


def test_the_committed_set_is_what_the_generator_writes(fresh_build):
    committed = {
        p.relative_to(DIR).as_posix()
        for p in DIR.rglob("*")
        if p.is_file()
        and p.name not in (".gitattributes", HELDOUT)
        and p.relative_to(DIR).parts[0] not in EVAL_OUTPUTS
    }
    assert committed == set(fresh_build), (
        "scripts/evals/routing/ is out of date: run `python -m dataset.routing`"
        " from scripts/src"
    )
    for rel, data in fresh_build.items():
        on_disk = (DIR / rel).read_bytes()
        if not rel.startswith("documents/"):  # text: git may check out CRLF
            on_disk = on_disk.replace(b"\r\n", b"\n")
        assert on_disk == data, f"{rel} differs from a fresh build"


def entries() -> list[dict]:
    return json.loads((DIR / "manifest.json").read_text(encoding="utf-8"))["documents"]


def test_every_entry_has_its_files_and_a_known_domain():
    known = {*domains.names(), "other"}
    ids = [e["id"] for e in entries()]
    assert len(ids) == len(set(ids))
    for e in entries():
        assert e["domain"] in known, e["id"]
        for path in (e["file"], e["transcription"], e["key"]):
            if path is not None:
                assert (EVALS / path).is_file(), f"{e['id']}: {path}"


def test_the_set_holds_what_it_is_for():
    by_kind: dict[str, list[dict]] = {}
    for e in entries():
        by_kind.setdefault(e["kind"], []).append(e)
    for kind in ("pharmacy_bill", "hospital_invoice", "lab_bill",
                 "discharge_summary", "letter", "contract"):  # fmt: skip
        found = by_kind[kind]
        assert len(found) >= 2, kind
        # One with a text layer, one without.
        assert {e["has_text_layer"] for e in found} == {True, False}, kind
    photos = by_kind["phone_photo_lab_report"]
    assert len(photos) >= 2 and not any(e["has_text_layer"] for e in photos)
    # The documents behind the recorded replays: 25 end to end, 6 injection.
    recorded = [e for e in entries() if e["recorded"]]
    assert len(recorded) == 31
    assert {e["source"] for e in recorded} == {"dataset", "injection"}


def test_the_photos_transcriptions_misread_their_header():
    for e in entries():
        if e["kind"] == "phone_photo_lab_report":
            text = (EVALS / e["transcription"]).read_text(encoding="utf-8")
            assert "LAB0RAT0RY" in text and "Ref. Rang3" in text
            assert "LABORATORY" not in text


def test_no_text_is_shared_with_the_embedding_examples():
    """
    Every example line of the embedding step (scripts/routing/<domain>/*.txt)
    is absent from the set's transcriptions. There may be no examples yet.
    """
    texts = "\n".join(
        (EVALS / e["transcription"]).read_text(encoding="utf-8") for e in entries()
    ).lower()
    for example in sorted(EXAMPLES.glob("*/*.txt")):
        for line in example.read_text(encoding="utf-8").splitlines():
            line = line.strip().lower()
            if len(line) >= 20:
                assert line not in texts, f"{example.name}: {line!r}"


def heldout() -> list[dict]:
    return json.loads((DIR / HELDOUT).read_text(encoding="utf-8"))["documents"]


def test_the_committed_held_out_set_is_what_its_generator_writes():
    on_disk = (DIR / HELDOUT).read_bytes().replace(b"\r\n", b"\n")
    assert on_disk == routing_heldout.output()


def test_the_held_out_set_holds_ten_documents_of_each_domain():
    documents = heldout()
    ids = [d["id"] for d in documents]
    assert len(set(ids)) == 30 and not set(ids) & {e["id"] for e in entries()}
    domain_of = {d["kind"]: d["domain"] for d in documents}
    assert Counter(d["domain"] for d in documents) == dict.fromkeys(
        (*domains.names(), "other"), 10
    )
    # Two of each kind, worded differently.
    assert Counter(d["kind"] for d in documents) == dict.fromkeys(domain_of, 2)
    lines = [
        {
            line.strip().lower()
            for p in d["pages"]
            for line in p
            if len(line) >= 20 and set(line) - set("|- ")
        }
        for d in documents
    ]
    assert len(set().union(*lines)) == sum(map(len, lines))


def test_no_text_is_shared_with_the_held_out_set():
    """No line of it is in the routing set or in the embedding examples, and
    no line of theirs is in it."""
    others = [
        (EVALS / e["transcription"]).read_text(encoding="utf-8") for e in entries()
    ]
    others += [p.read_text(encoding="utf-8") for p in EXAMPLES.glob("*/*.txt")]
    others += [line for lines in routing.DISTRACTORS.values() for line in lines]
    theirs = "\n".join(others).lower()
    ours = "\n".join("\n".join(p) for d in heldout() for p in d["pages"]).lower()
    for text, where in ((ours, theirs), (theirs, ours)):
        for line in text.splitlines():
            line = line.strip()
            if len(line) >= 20 and set(line) - set("|- "):
                assert line not in where, line


def test_the_router_reads_every_page():
    for doc in fc.load():
        assert doc.pages and all(p.text().strip() for p in doc.pages), doc.id
