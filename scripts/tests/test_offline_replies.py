"""
Offline replies for a development walk (evals/offline.py): refused outside
development and in desktop mode; a recorded reply first, then the answer
keys of the synthetic datasets, else a refused call.
"""

import json

import ollama
import pytest

import domains
import providers
from domains.finance import parts as finance_parts
from domains.finance.record import InvoiceParse
from domains.medical import parts as medical_parts
from evals import finance_faultcheck as fin
from evals import keys
from evals.cassettes import Entry, request_key
from evals.offline import OfflineClient, SyntheticIndex
from pipeline import pages as page_files
from pipeline.nodes import plain_text
from pipeline.parts import part_text
from pipeline.prompts import transcription_messages
from record.pages import PageTranscription

MODELS = {"primary": "qwen3.5:4b", "fallback": "gemma4:e2b"}


def _reply(stream) -> str:
    return "".join(c.message.content or "" for c in stream)


def _chat(client, messages, format=None):
    return _reply(
        client.chat(model="qwen3.5:4b", messages=messages, stream=True,
                    think=False, options={"temperature": 0}, format=format)
    )  # fmt: skip


@pytest.mark.parametrize(
    "env, on",
    [
        ({}, False),
        ({"INTELLIDOCS_OFFLINE_REPLIES": "0", "INTELLIDOCS_ENV": "dev"}, False),
        ({"INTELLIDOCS_OFFLINE_REPLIES": "1", "INTELLIDOCS_ENV": "dev"}, True),
    ],
)
def test_offline_replies_are_on_only_when_asked_for(env, on):
    assert providers.offline_replies(env) is on


@pytest.mark.parametrize(
    "env",
    [
        {"INTELLIDOCS_OFFLINE_REPLIES": "1"},
        {"INTELLIDOCS_OFFLINE_REPLIES": "1", "INTELLIDOCS_ENV": "production"},
        {"INTELLIDOCS_OFFLINE_REPLIES": "1", "INTELLIDOCS_ENV": "dev",
         "INTELLIDOCS_MODE": "desktop"},
    ],
)  # fmt: skip
def test_offline_replies_are_refused_outside_development_and_on_the_desktop(env):
    with pytest.raises(providers.OfflineRefused):
        providers.offline_replies(env)


def test_a_recorded_reply_comes_first():
    messages = [{"role": "user", "content": "anything"}]
    key = request_key(model="qwen3.5:4b", messages=messages,
                      options={"temperature": 0}, format=None)  # fmt: skip
    entry = Entry(model="qwen3.5:4b", digest=None, request=key.request,
                  prompt=key.prompt, input=key.input, options=key.options,
                  reply="recorded", done_reason="stop")  # fmt: skip
    client = OfflineClient(MODELS, cassettes={key.request: [entry]},
                           index=SyntheticIndex([]))  # fmt: skip
    assert _chat(client, messages) == "recorded"
    assert _chat(client, messages) == "recorded"  # replayed again
    assert {m.digest for m in client.list().models} == {"offline"}


@pytest.fixture(scope="module")
def index():
    return SyntheticIndex.from_datasets()


@pytest.fixture
def client(index):
    return OfflineClient(MODELS, cassettes={}, index=index)


def test_a_synthetic_invoice_is_read_from_its_answer_key(client):
    doc_id = "i04"  # two pages, so two parts
    entry = fin.documents()[doc_id]
    key = fin.answer_key(doc_id)
    path = fin.DATASET_DIR / entry["file"]
    pages = []
    for n in range(1, page_files.page_count(path) + 1):
        text = _chat(client, transcription_messages(page_files.page_png(path, n), "x"))
        assert text == "\n".join(key.pages[n - 1].lines)
        pages.append(PageTranscription(page=n, lines=text.split("\n")))
    pack = domains.get("finance")
    label = _chat(client, [{"role": "system", "content": "c"},
                           {"role": "user", "content": plain_text(pages)[:4000]}],
                  format=pack.classifier_schema())  # fmt: skip
    assert json.loads(label) == {"document_type": key.document.type.value}
    plan = finance_parts.plan(pages)
    assert len(plan) == 2
    replies = [
        InvoiceParse.model_validate_json(
            _chat(client, [{"role": "user", "content": part_text(pages, p)}],
                  format=pack.parse_output_schema(key.document.type))
        )
        for p in plan
    ]  # fmt: skip
    assert finance_parts.merge(replies) == fin.parse_of(key)


def test_a_synthetic_medical_part_is_answered_from_its_key(client):
    record = keys.answer_key("d02")
    pages = [PageTranscription(page=p.page, lines=p.lines) for p in record.pages]
    plan = medical_parts.plan(pages, record.document.type)
    want = keys.split_parse(keys.parse_of(record), plan)
    for part, expected in zip(plan, want):
        got = _chat(client, [{"role": "user",
                              "content": part_text(pages, part)}])  # fmt: skip
        assert got == expected.model_dump_json()


def test_anything_else_is_refused_as_a_request_error(client):
    with pytest.raises(ollama.ResponseError) as e:
        _chat(client, transcription_messages(b"not a known page", "x"))
    assert e.value.status_code == 404
    with pytest.raises(ollama.ResponseError):
        _chat(client, [{"role": "user", "content": "a real document's text"}],
              format=domains.get("finance").classifier_schema())  # fmt: skip
    with pytest.raises(ollama.ResponseError):
        client.embed(model="all-minilm", input=["text"])


def test_a_repair_of_a_part_gets_the_keys_values_again(client):
    key = fin.answer_key("i07")
    pages = [PageTranscription(page=p.page, lines=p.lines) for p in key.pages]
    [part] = finance_parts.plan(pages)
    text = part_text(pages, part)
    first = _chat(client, [{"role": "user", "content": text}])
    again = _chat(client, [{"role": "user", "content": text},
                           {"role": "assistant", "content": first},
                           {"role": "user", "content": "Fix these problems: ..."}])  # fmt: skip
    assert again == first


def test_the_primary_models_recordings_answer_first(tmp_path):
    from evals.cassettes import Cassette
    from evals.offline import _cassette_entries

    messages = [{"role": "user", "content": "same"}]
    key = request_key(model="m", messages=messages, options={}, format=None)
    for folder, reply in (
        ("gemma4_e2b", "fallback's own"),
        ("qwen3.5_4b", "primary's"),
    ):
        e = Entry(model="m", digest=None, request=key.request, prompt=key.prompt,
                  input=key.input, options=key.options, reply=reply, done_reason="stop")  # fmt: skip
        Cassette([e]).save(tmp_path / folder / "d01.json")
    assert [e.reply for e in _cassette_entries([tmp_path])[key.request]] == [
        "primary's"
    ]


def test_a_routing_set_letter_is_transcribed_and_nothing_more(client):
    from evals.offline import EVALS_DIR, _md_pages

    path = EVALS_DIR / "routing" / "documents" / "r11_letter.pdf"
    md = (EVALS_DIR / "routing" / "transcriptions" / "r11.md").read_text(
        encoding="utf-8"
    )
    text = _chat(client, transcription_messages(page_files.page_png(path, 1), "x"))
    assert text.split("\n") == _md_pages(md)[0]
    assert text.startswith("# Vidya Niketan")
    # Chosen as medical, a letter reads as a type the pack doesn't parse.
    label = _chat(client, [{"role": "user", "content": text}],
                  format=domains.get("medical").classifier_schema())  # fmt: skip
    assert json.loads(label) == {"document_type": "other"}
