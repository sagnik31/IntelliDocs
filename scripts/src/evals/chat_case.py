"""
Turn a stored chat conversation into a regression case for evals.chat_eval.
Development only: it refuses unless INTELLIDOCS_ENV=dev here and the API itself
reports dev, so only synthetic records ever become eval data; a person's
real conversations never do.

    python -m evals.chat_case <conversation_id> [--seq N] [--expect STATUS]

It reads the conversation through the API, as the account in
scripts/mcp.env.local (the MCP server's settings), so the read is scoped
to that account's organisation and audited like any other. The patient must
be one of the synthetic dataset's (by MRN) and every document one of its
files (by name), else it refuses. The case keeps the question (by default
the last one; `--seq` picks another), the earlier questions and what was
shown for them, the page it was asked on, and the outcome. `--expect`
records what the outcome should have been when it was wrong (an answer
that should have been the abstention, say); an answered case keeps the
lines it cited, which a replay must cite again.

Document ids are rewritten to the ids chat_eval gives the dataset's files,
and the case is added to scripts/evals/chat_cases.json, replacing one of
the same id. See docs/adr/0017-questions-on-a-patients-records.md.
"""

import argparse
import asyncio
import json
import sys

import domains
from pathlib import Path

from chat.engine import fixed
from dataset.build import DATASET_DIR
from evals.chat_faultcheck import document_uuid
from evals.keys import documents, manifest
from intellidocs_mcp.api import ApiClient, ApiError, ConfigError, credentials
from intellidocs_mcp.server import ENV_FILE, NotDevApi, require_dev_api, settings
from tools.answers import CITATION

CASES = DATASET_DIR.parent / "chat_cases.json"
OUTCOMES = ("answered", "abstained", "refused")


class Refused(RuntimeError):
    """The conversation can't become a case; the message says why."""


async def fetch(api: ApiClient, conversation_id: str) -> tuple[dict, dict, list]:
    """The conversation with its questions, its patient's folder and the
    documents filed in it."""
    await require_dev_api(api)
    conv = await api.get(f"/chat/{conversation_id}", tool="")
    if not conv.get("folder_id"):
        raise Refused("the conversation is not about one patient's folder")
    patient = await api.get(f"/folders/{conv['folder_id']}", tool="")
    page = await api.get(f"/folders/{conv['folder_id']}/documents", tool="")
    return conv, patient, page["documents"]


def case_of(
    conv: dict,
    patient: dict,
    docs: list[dict],
    *,
    seq: int | None = None,
    expect: str | None = None,
) -> dict:
    """The regression case for one question of `conv`; raises Refused."""
    by_mrn = {p["mrn"]: p["key"] for p in manifest()["patients"]}
    key = by_mrn.get(patient.get("mrn"))
    if key is None:
        raise Refused("the patient is not one of the synthetic dataset's")
    by_file = {Path(e["file"]).name: d for d, e in documents().items()}
    ids = {}
    for d in docs:
        doc_id = by_file.get(d["original_name"])
        if doc_id is None:
            raise Refused("a document is not one of the synthetic dataset's files")
        ids[d["id"].lower()] = document_uuid(doc_id)

    def remap(text: str | None) -> str | None:
        if text is None:
            return None
        for old, new in ids.items():
            text = text.replace(old, new).replace(old.upper(), new)
        return text

    turns = [t for t in conv["turns"] if t.get("ended_at")]
    if seq is not None:
        turns = [t for t in turns if t["seq"] <= seq]
    if not turns or (seq is not None and turns[-1]["seq"] != seq):
        raise Refused("no finished question with that number")
    turn, earlier = turns[-1], turns[:-1]
    # Every document the case names must still be listed (one deleted since
    # the conversation is not), or the case would point at no document.
    named = [turn.get("document_id")] + [
        m[2]
        for t in [*earlier, turn]
        for text in (t["question"], shown_of(t), *(c["cite"] for c in t["citations"]))
        for m in CITATION.finditer(text or "")
        if m[1] == "document"
    ]
    if any(d and d.lower() not in ids for d in named):
        raise Refused(
            "a document the conversation opened or cites is no longer listed "
            "(deleted since)"
        )
    status = expect or turn["status"]
    if status not in OUTCOMES:
        raise Refused(
            f"the question ended {turn['status']}; give --expect with what it "
            "should have been (answered, abstained or refused)"
        )
    if status == "answered" and turn["status"] != "answered":
        raise Refused("an expected answer needs the lines it cites; ask again")
    open_doc = turn.get("document_id")
    return {
        "id": f"{key}-{conv['id'][:8]}-{turn['seq']}",
        "patient": key,
        "question": remap(turn["question"]),
        "open_document": ids[open_doc.lower()] if open_doc else None,
        "earlier": [
            {"question": remap(t["question"]), "shown": remap(shown_of(t))}
            for t in earlier
        ],
        "expect": status,
        "cites": [remap(c["cite"]) for c in turn["citations"]]
        if status == "answered"
        else [],
    }


def shown_of(turn: dict) -> str:
    """What was shown for an earlier question, as the engine keeps it."""
    if turn["status"] == "answered":
        return turn["answer"]
    return fixed(turn["status"], domains.get("medical").chat)


def add_case(case: dict, path: Path = CASES) -> None:
    cases = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    cases = [c for c in cases if c["id"] != case["id"]] + [case]
    path.write_text(json.dumps(cases, indent=2) + "\n", encoding="utf-8")


def main(argv=None, environ=None, env_file: Path = ENV_FILE) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.chat_case")
    parser.add_argument("conversation_id")
    parser.add_argument("--seq", type=int)
    parser.add_argument("--expect", choices=OUTCOMES)
    args = parser.parse_args(argv)
    values = settings(environ, env_file)
    if values.get("INTELLIDOCS_ENV") != "dev":
        print(
            "evals.chat_case runs only with INTELLIDOCS_ENV=dev: only synthetic "
            "records may become eval data.",
            file=sys.stderr,
        )
        return 2
    try:
        api = ApiClient(credentials(values))
    except ConfigError as e:
        print(str(e), file=sys.stderr)
        return 2

    async def run():
        try:
            return await fetch(api, args.conversation_id)
        finally:
            await api.aclose()

    try:
        conv, patient, docs = asyncio.run(run())
        case = case_of(conv, patient, docs, seq=args.seq, expect=args.expect)
    except NotDevApi as e:
        print(f"evals.chat_case reads only a development API: {e}", file=sys.stderr)
        return 2
    except (ApiError, Refused) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    add_case(case)
    print(f"added {case['id']} to {CASES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
