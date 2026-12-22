"""
The architecture decision records keep the form docs/adr/README.md sets:
one page each, the same parts in the same order, no eval results and no
history, listed in the index under their own titles. And every record a
committed file cites exists, so merging or renaming one can't leave a
comment pointing at nothing.
"""

import re

import pytest

from test_no_plan_references import REPO, read_text, tracked_files

ADR = REPO / "docs" / "adr"
MAX_WORDS = 500
MAX_RULES = 7
RECORDS = sorted(ADR.glob("0*.md"))
SECTIONS = ["Context", "Decision", "Alternatives rejected", "Consequences"]

CITATION = re.compile(r"\b00\d\d-[a-z][a-z0-9-]*\.md\b")

# What a record must not hold: its history is in git, its numbers on the
# eval pages.
NOT_IN_A_RECORD = {
    "a dated change": re.compile(r"\b(amended|superseded)\b", re.IGNORECASE),
    "a date": re.compile(r"\b20\d\d-\d\d-\d\d\b"),
    "an eval score": re.compile(r"\b\d+/\d+\b|\b\d+ (of|in) \d+\b"),
    "a percentage": re.compile(r"\d\s?%"),
}

# Files that cite a record as it was: a released migration is never edited,
# and a published eval report says what was true when it ran.
FROZEN = (
    "db/migrations/",
    "scripts/evals/reports/20",
    "scripts/evals/finance/reports/20",
    "scripts/evals/routing/reports/20",
)


def problems(number: str, text: str) -> list[str]:
    """What breaks the form in one record."""
    found = []
    lines = text.splitlines()
    if not re.fullmatch(rf"# {number}\. \S.*[^.]", lines[0]):
        found.append(f"the first line isn't '# {number}. <the decision>'")
    if not re.fullmatch(r"Accepted 20\d\d-\d\d-\d\d\.", lines[2]):
        found.append("the third line isn't 'Accepted YYYY-MM-DD.'")
    if [line[3:] for line in lines if line.startswith("## ")] != SECTIONS:
        found.append(f"its sections aren't {', '.join(SECTIONS)}")
    words = len(text.split())
    if words > MAX_WORDS:
        found.append(f"it has {words} words; the limit is {MAX_WORDS}")
    decision = text.partition("## Decision")[2].partition("\n## ")[0]
    rules = re.findall(r"^\d+\. ", decision, re.MULTILINE)
    if not 1 <= len(rules) <= MAX_RULES:
        found.append(f"it has {len(rules)} numbered rules; 1 to {MAX_RULES} fit")
    if "- **Revisit when** " not in text.partition("## Consequences")[2]:
        found.append("its consequences don't say when to revisit it")
    if not lines[-1].startswith("More: ["):
        found.append("it doesn't end with 'More:' links")
    body = "\n".join(lines[3:])
    for what, pattern in NOT_IN_A_RECORD.items():
        if match := pattern.search(body):
            found.append(f"it holds {what}: {match.group()!r}")
    return found


@pytest.mark.parametrize("path", RECORDS, ids=lambda p: p.name[:4])
def test_a_record_keeps_to_one_page_and_the_same_parts(path):
    assert problems(path.name[:4], path.read_text(encoding="utf-8")) == []


def test_the_index_lists_every_record_under_its_own_title():
    index = (ADR / "README.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| \[(\d{4})\]\(([^)]+)\) \| (.+) \|$", index, re.MULTILINE)
    records = [
        (
            path.name[:4],
            path.name,
            path.read_text(encoding="utf-8").splitlines()[0].partition(". ")[2],
        )
        for path in RECORDS
    ]
    assert rows == records


def test_every_cited_record_exists():
    names = {path.name for path in RECORDS}
    missing = []
    for path in tracked_files():
        name = path.relative_to(REPO).as_posix()
        if name.startswith(FROZEN):
            continue
        for cited in sorted(set(CITATION.findall(read_text(path) or "")) - names):
            missing.append(f"{name}: {cited}")
    assert not missing, "These files cite a record that doesn't exist:\n" + "\n".join(
        missing
    )


GOOD = (
    "# 0099. Code decides\n\nAccepted 2026-11-07.\n\n## Context\n\nWhy.\n\n"
    "## Decision\n\n1. **A rule.**\n\n## Alternatives rejected\n\n- **Another.**\n\n"
    "## Consequences\n\n- **Revisit when** it changes.\n\nMore: [checks](../checks.md).\n"
)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("", ""),
        ("# 0099. ", "# 0098. "),
        ("Accepted 2026-11-07.", "Status: Accepted, 2026-11-07."),
        ("## Alternatives rejected", "## Options"),
        ("Why.", "word " * MAX_WORDS),
        ("1. **A rule.**", "- **A rule.**"),
        ("1. **A rule.**", "1. **A rule.**\n" * (MAX_RULES + 1)),
        ("**Revisit when** it changes.", "It costs time."),
        ("More: [checks](../checks.md).", ""),
        ("Why.", "Why (amended)."),
        ("Why.", "Why, since 2026-12-01."),
        ("Why.", "It got 1/204 wrong."),
        ("Why.", "It got 1 in 204 wrong."),
        ("Why.", "It got 0.5% wrong."),
    ],
)
def test_the_check_finds_each_way_to_break_the_form(old, new):
    found = problems("0099", GOOD.replace(old, new) if old else GOOD)
    assert len(found) == (1 if old else 0)
