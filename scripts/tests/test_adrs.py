"""
The architecture decision records keep the form docs/adr/README.md sets:
one page each, the same parts in the same order, no eval results and no
history, listed in the index under their own titles. A record may add a
Rationale after that page, with a limit and parts of its own, which may
quote the numbers that decided it. And every record a
committed file cites exists, so merging or renaming one can't leave a
comment pointing at nothing.
"""

import re

import pytest

from test_no_plan_references import REPO, read_text, tracked_files

ADR = REPO / "docs" / "adr"
MAX_WORDS = 500
MAX_RATIONALE_WORDS = 700
MAX_RULES = 7
RECORDS = sorted(ADR.glob("0*.md"))
SECTIONS = ["Context", "Decision", "Alternatives rejected", "Consequences"]
RATIONALE = [
    "What made it hard.",
    "Why the strongest alternative lost.",
    "The evidence.",
    "What changed along the way.",
    "What it gives up.",
]

CITATION = re.compile(r"\b00\d\d-[a-z][a-z0-9-]*\.md\b")

# What a record must not hold: its history is in git, its numbers on the
# eval pages. A Rationale may give dates and numbers, but no amendments.
DATED_CHANGE = re.compile(r"\b(amended|superseded)\b", re.IGNORECASE)
NOT_IN_A_RECORD = {
    "a dated change": DATED_CHANGE,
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


def split_rationale(text: str) -> tuple[str, str | None]:
    """The record without its Rationale, and the Rationale if it has one."""
    match = re.search(r"^## Rationale\n(.*?)(?=^## |^More: \[|\Z)", text, re.M | re.S)
    if match is None:
        return text, None
    before, after = text[: match.start()], text[match.end() :]
    if after.startswith("## "):  # not the last section: leave it for the order check
        return text, None
    return before + after, match.group(1)


def rationale_problems(rationale: str) -> list[str]:
    """What breaks the form in one record's Rationale."""
    found = []
    words = len(rationale.split())
    if words > MAX_RATIONALE_WORDS:
        found.append(
            f"its rationale has {words} words; the limit is {MAX_RATIONALE_WORDS}"
        )
    if re.findall(r"^\*\*([^*]+)\*\*", rationale, re.MULTILINE) != RATIONALE:
        found.append(f"its rationale's parts aren't {' '.join(RATIONALE)}")
    if match := DATED_CHANGE.search(rationale):
        found.append(f"its rationale holds a dated change: {match.group()!r}")
    return found


def problems(number: str, text: str) -> list[str]:
    """What breaks the form in one record."""
    found = []
    text, rationale = split_rationale(text)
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
    if rationale is not None:
        found += rationale_problems(rationale)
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


WHY = "\n\n".join(f"**{part}** It got 1 of 204 wrong (0.5%)." for part in RATIONALE)
GOOD_WITH_WHY = GOOD.replace("\nMore: [", f"\n## Rationale\n\n{WHY}\n\nMore: [")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("", ""),
        ("**The evidence.** ", ""),
        ("**What it gives up.** ", "**The cost.** "),
        ("**What made it hard.** ", "**What made it hard.** " + "word " * 700),
        ("**The evidence.** ", "**The evidence.** Amended. "),
        ("Why.", "It got 1 of 204 wrong."),
        ("## Rationale", "## Background"),
        ("\nMore: [", "\n## Notes\n\nMore: ["),
    ],
)
def test_a_rationale_keeps_its_own_form(old, new):
    text = GOOD_WITH_WHY.replace(old, new, 1) if old else GOOD_WITH_WHY
    assert bool(problems("0099", text)) == bool(old)
