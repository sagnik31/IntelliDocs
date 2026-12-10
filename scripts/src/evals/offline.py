"""
Offline model replies for a development walk of the app, with no model
running: INTELLIDOCS_OFFLINE_REPLIES=1, and only with INTELLIDOCS_ENV=dev,
never in desktop mode (`offline_requested` refuses otherwise).

The client stands where llm.py keeps its client, so the breaker, the model
call rows and the graph run as they do live. It answers a chat request

1. from the recorded cassettes, when one holds the very same request (the
   medical dataset's documents, as `python -m demo` replays them);
2. else from the synthetic datasets' answer keys, when the request is about
   a known synthetic document: a page image of one of its pages gets that
   page's transcription, its text sent to the classifier gets its type, a
   part of it sent to the parse gets the printed values the key holds for
   that part;
3. else it refuses the call with a 404, a request error: it falls back
   like any error and switches no model off, and the document ends failed.

An embedding request is always refused, so routing falls to the rules or
to a person. Only synthetic documents are known; a real one never is.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace

import ollama

import domains
import providers
from evals.cassettes import Cassette, _chunks, request_key
from pipeline.parts import part_text

OFFLINE_ENV = providers.OFFLINE_REPLIES_ENV
EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
CASSETTE_DIRS = (EVALS_DIR / "cassettes", EVALS_DIR / "finance" / "cassettes")
OFFLINE_DIGEST = "offline"
OfflineRefused = providers.OfflineRefused
offline_requested = providers.offline_replies


def _refused(what: str) -> ollama.ResponseError:
    return ollama.ResponseError(
        f"offline: no recorded or synthetic reply for {what}", 404
    )


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# -------------------------------------------------------------------
# What the answer keys say
# -------------------------------------------------------------------
@dataclass
class KnownDocument:
    """One synthetic document: its pages' images and its key's replies."""

    domain: str
    doc_id: str
    page_lines: list[list[str]]
    doc_type: str
    # Each parse part's text, as the parse call sends it, and its reply.
    parts: dict[str, str] = field(default_factory=dict)

    @cached_property
    def text(self) -> str:
        return "\n\n".join("\n".join(lines) for lines in self.page_lines)


def _keep_page(value, page: int):
    """The parse's values cited on `page` (others None, list items dropped)."""
    if isinstance(value, dict):
        cite = value.get("citation")
        if isinstance(cite, dict) and "page" in cite and cite["page"] != page:
            return None
        return {k: _keep_page(v, page) for k, v in value.items()}
    if isinstance(value, list):
        kept = [_keep_page(v, page) for v in value]
        return [v for v in kept if v is not None]
    return value


def _medical(dataset_dir: Path) -> list[tuple[KnownDocument, Path]]:
    from domains.medical import parts
    from evals import keys
    from record.pages import PageTranscription

    out = []
    for doc_id, entry in keys.documents(dataset_dir).items():
        key = keys.answer_key(doc_id, dataset_dir)
        pages = [PageTranscription(page=p.page, lines=p.lines) for p in key.pages]
        known = KnownDocument(
            domains.MEDICAL,
            doc_id,
            [p.lines for p in key.pages],
            key.document.type.value,
        )
        parse = keys.parse_of(key)
        if parse is not None:
            plan = parts.plan(pages, key.document.type)
            for part, reply in zip(plan, keys.split_parse(parse, plan)):
                known.parts[part_text(pages, part)] = reply.model_dump_json()
        out.append((known, dataset_dir / entry["file"]))
    return out


def _finance(dataset_dir: Path) -> list[tuple[KnownDocument, Path]]:
    from domains.finance import parts
    from domains.finance.record import InvoiceParse
    from evals import finance_faultcheck as fin
    from record.pages import PageTranscription

    out = []
    for doc_id, entry in fin.documents(dataset_dir).items():
        key = fin.answer_key(doc_id, dataset_dir)
        pages = [PageTranscription(page=p.page, lines=p.lines) for p in key.pages]
        known = KnownDocument(
            "finance", doc_id, [p.lines for p in key.pages], key.document.type.value
        )
        parse = fin.parse_of(key)
        if parse is not None:
            whole = parse.model_dump(mode="json")
            plan = parts.plan(pages)
            for part in plan:
                kept = whole if len(plan) == 1 else _keep_page(whole, part.page)
                reply = InvoiceParse.model_validate(kept).model_dump_json()
                known.parts[part_text(pages, part)] = reply
        out.append((known, dataset_dir / entry["file"]))
    return out


def _md_pages(text: str) -> list[list[str]]:
    """An expected transcription's pages: the lines after each page marker."""
    pages: list[list[str]] = []
    for line in text.splitlines():
        if re.fullmatch(r"<!-- page \d+ -->", line.strip()):
            pages.append([])
        elif pages:
            pages[-1].append(line)
    return [_trim(p) for p in pages]


def _trim(lines: list[str]) -> list[str]:
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    while lines and not lines[0].strip():
        lines = lines[1:]
    return lines


def _routing(evals_dir: Path = EVALS_DIR) -> list[tuple[KnownDocument, Path]]:
    """The routing set's own documents (letters, contracts, bills and the
    rest written for the router): their pages only, so a walk can upload a
    document no pack reads and see it wait for a person's choice."""
    manifest = json.loads((evals_dir / "routing" / "manifest.json").read_text("utf-8"))
    out = []
    for d in manifest["documents"]:
        if d.get("source") != "routing" or not d.get("transcription"):
            continue
        md = (evals_dir / d["transcription"]).read_text(encoding="utf-8")
        known = KnownDocument(d["domain"], d["id"], _md_pages(md), "other")
        out.append((known, evals_dir / d["file"]))
    return out


def _page_hashes(path: Path) -> list[str]:
    from pipeline import pages as page_files

    n = page_files.page_count(str(path))
    return [_sha(page_files.page_png(str(path), i)) for i in range(1, n + 1)]


class SyntheticIndex:
    """The synthetic datasets' documents, found by page image or by text."""

    def __init__(self, sources: list[tuple[KnownDocument, Path]]):
        self.documents = [d for d, _ in sources]
        self.pages: dict[str, tuple[KnownDocument, int]] = {}
        for doc, path in sources:
            for n, sha in enumerate(_page_hashes(path), start=1):
                if n <= len(doc.page_lines):
                    self.pages.setdefault(sha, (doc, n))
        self.parts = {
            text: reply for d in self.documents for text, reply in d.parts.items()
        }

    @classmethod
    def from_datasets(cls) -> SyntheticIndex:
        from dataset.build import DATASET_DIR
        from dataset.invoices import DATASET_DIR as FINANCE_DIR

        return cls([*_medical(DATASET_DIR), *_finance(FINANCE_DIR), *_routing()])

    def by_text(self, text: str) -> KnownDocument | None:
        """The document whose text begins with `text` (the classifier's input)."""
        if not text.strip():
            return None
        return next((d for d in self.documents if d.text.startswith(text)), None)


# -------------------------------------------------------------------
# The client
# -------------------------------------------------------------------
def _primary_first(path: Path) -> tuple:
    import llm

    slug = llm.PRIMARY_MODEL.replace(":", "_").replace("/", "_")
    return (slug not in path.parts, str(path))


def _cassette_entries(dirs=CASSETTE_DIRS) -> dict[str, list]:
    """
    Each request's recorded replies, from the first cassette that holds it,
    in the order recorded. The primary model's runs come first: they hold
    their fallback calls in the order made, which the fallback model's own
    runs may answer differently (and a repair then quotes another reply).
    """
    by_request: dict[str, list] = {}
    paths = [p for root in dirs for p in Path(root).rglob("*.json")]
    for path in sorted(paths, key=_primary_first):
        try:
            cassette = Cassette.load(path)
        except (ValueError, KeyError, TypeError):
            continue  # not a cassette (a report, a baseline)
        mine: dict[str, list] = {}
        for e in cassette.entries:
            if e.embeddings is None and e.error is None:
                mine.setdefault(e.request, []).append(e)
        for request, entries in mine.items():
            by_request.setdefault(request, entries)
    return by_request


def _images(messages) -> list[bytes]:
    return [
        i
        for m in messages
        for i in (m.get("images") or [])
        if isinstance(i, bytes | bytearray)
    ]


def _texts(messages, role: str) -> list[str]:
    return [m.get("content") or "" for m in messages if m.get("role") == role]


class OfflineClient:
    """Answers like ollama.Client from cassettes, then the answer keys."""

    def __init__(self, models: Mapping[str, str], *, cassettes=None, index=None):
        self.models = dict(models)
        self._cassettes = cassettes
        self._index = index
        self._used: dict[str, int] = {}

    @property
    def cassettes(self) -> dict[str, list]:
        if self._cassettes is None:
            self._cassettes = _cassette_entries()
        return self._cassettes

    @property
    def index(self) -> SyntheticIndex:
        if self._index is None:
            self._index = SyntheticIndex.from_datasets()
        return self._index

    def list(self):
        return SimpleNamespace(
            models=[
                SimpleNamespace(model=m, digest=OFFLINE_DIGEST)
                for m in self.models.values()
            ]
        )

    def embed(self, *, model, input, truncate=True, **kwargs):
        raise _refused("an embedding")

    def chat(self, *, model, messages, stream, think, options, format=None, tools=None):
        key = request_key(
            model=model, messages=messages, options=options, format=format, tools=tools
        )
        recorded = self.cassettes.get(key.request)
        if recorded:
            n = self._used.get(key.request, 0)
            self._used[key.request] = n + 1
            e = recorded[n % len(recorded)]
            return _chunks(e.reply, e.done_reason, e.done, e.tool_calls)
        reply = self._from_keys(messages, format)
        if reply is None:
            raise _refused("this request")
        return _chunks(reply, "stop", {})

    def _from_keys(self, messages, format) -> str | None:
        images = _images(messages)
        if images:
            found = self.index.pages.get(_sha(bytes(images[0])))
            if found is None or len(images) != 1:
                return None
            doc, page = found
            return "\n".join(doc.page_lines[page - 1])
        users = _texts(messages, "user")
        user = "\n".join(users)
        if user in self.index.parts:
            return self.index.parts[user]
        if users and users[0] in self.index.parts and _texts(messages, "assistant"):
            # A repair of a part: the key holds what is printed, so the same
            # values are given again and the checks decide.
            return self.index.parts[users[0]]
        doc = self.index.by_text(user)
        if doc is not None and _is_classifier(format):
            return json.dumps({"document_type": doc.doc_type})
        return None


def _is_classifier(format) -> bool:
    if not isinstance(format, dict):
        return False
    return any(
        format == domains.get(name).classifier_schema() for name in domains.names()
    )
