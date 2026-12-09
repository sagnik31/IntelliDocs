"""
The routing eval set (dataset/routing.py): the committed files match the
generator, every entry has its files and a domain the router knows, and no
text is shared with the labelled examples the embedding step compares with.
"""

import json
from pathlib import Path

import pytest

import domains
from dataset import routing
from evals import routing_faultcheck as fc

DIR = routing.ROUTING_DIR
EVALS = routing.EVALS_DIR
EXAMPLES = Path(__file__).resolve().parents[1] / "routing"


@pytest.fixture(scope="module")
def fresh_build() -> dict[str, bytes]:
    return routing.outputs()


def test_the_committed_set_is_what_the_generator_writes(fresh_build):
    committed = {
        p.relative_to(DIR).as_posix()
        for p in DIR.rglob("*")
        if p.is_file() and p.name != ".gitattributes"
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


def test_the_router_reads_every_page():
    for doc in fc.load():
        assert doc.pages and all(p.text().strip() for p in doc.pages), doc.id
