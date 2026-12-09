"""
The product is IntelliDocs: no tracked file names the old product in any
spelling, except the few kept on purpose below, each with its reason. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Built from pieces, so this file does not match itself.
_OLD = "|".join(["med" + sep + "sum" for sep in ("-", "_", "")])
OLD_NAME = re.compile(_OLD, re.IGNORECASE)

# Each entry: a path prefix, and why it may still hold the old name.
ALLOWED = {
    "db/migrations/": (
        "released migrations are never edited (their SHA-256 is checked); "
        "the fresh migration baseline replaces them"
    ),
    "db/upgrade-fixtures/": (
        "the upgrade fixtures are released databases; they restart with the "
        "fresh migration baseline"
    ),
    "docs/adr/0019-intellidocs-routing-filing-and-folders.md": (
        "the sentence recording the rename"
    ),
}

# The MCP server's instructions are text a client model reads, and they
# change only with the folder tools: this one line may keep the name.
ALLOWED_LINES = {
    "scripts/src/intellidocs_mcp/tools.py": re.compile(r"holds hospital staff's"),
}


def tracked_files():
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True
    ).stdout.decode("utf-8")
    return [f for f in out.split("\0") if f]


def offending_lines(rel, text):
    keep = ALLOWED_LINES.get(rel)
    for n, line in enumerate(text.splitlines(), 1):
        if OLD_NAME.search(line) and not (keep and keep.search(line)):
            yield n, line.strip()[:120]


def test_no_tracked_file_names_the_old_product():
    found = []
    for rel in tracked_files():
        if rel.startswith(tuple(ALLOWED)):
            continue
        if OLD_NAME.search(rel):
            found.append(f"{rel}: the path")
        path = REPO / rel
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            if OLD_NAME.search(raw.decode("latin-1")):
                found.append(f"{rel}: binary content")
            continue
        text = raw.decode("utf-8", errors="replace")
        found.extend(f"{rel}:{n}: {line}" for n, line in offending_lines(rel, text))
    assert not found, "the old product name is still here:\n" + "\n".join(found)


def test_every_allowed_entry_still_holds_the_name():
    # An entry that no longer matches is stale and comes out of the list.
    files = tracked_files()
    for prefix in ALLOWED:
        hits = [
            f
            for f in files
            if f.startswith(prefix)
            and OLD_NAME.search(
                (REPO / f).read_text(encoding="utf-8", errors="replace")
            )
        ]
        assert hits, f"{prefix} no longer holds the old name: drop it from ALLOWED"
    for rel, keep in ALLOWED_LINES.items():
        text = (REPO / rel).read_text(encoding="utf-8")
        assert any(
            OLD_NAME.search(line) and keep.search(line) for line in text.splitlines()
        ), f"{rel}: the allowed line is gone: drop it from ALLOWED_LINES"


def test_the_pattern_matches_every_spelling():
    m, s = "med", "sum"
    for word in (
        f"{m.title()}-{s.title()}",
        f"{m}{s}_ENV".upper(),
        f"{m}_{s}_test_py",
        f"{m}{s}ctl",
        f"{m.title()}{s.title()}",
    ):
        assert OLD_NAME.search(word)
    assert not OLD_NAME.search("medium summary")
