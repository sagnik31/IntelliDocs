"""
The filing fault check: the filing decision (pipeline/filing.py, with each
pack's filing) against the printed names in the synthetic datasets, clean
and with injected faults (scripts/evals/filing/cases.json, written by
`python -m dataset.filing`). See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

Each entity's printed names are filed first, building its folder; then each
variant is filed against every entity's folder:

- a fault that must still file to the same folder (case, spaces, punctuation,
  a title or company suffix added, dropped or changed, "&" and "and"):
  `same_ok`, or `same_missed` (a duplicate folder a person merges);
- a fault that must not (one letter changed, another first name, the surname
  dropped, initials only, another entity's name): `different_ok`, or
  `different_merged` (two entities filed together);
- a blank or unreadable name: `unassigned_ok`, or `unassigned_missed`.

A same-fault variant filed into another entity's folder counts as
`different_merged`. The labelled limitations (two names that normalise the
same; a reversed name) are reported apart and gate nothing.

It also checks the override: a document a person placed is never filed by
its name, a hint is applied only by a pack that takes it, and a hinted
document whose printed patient is another person still gets LC-13 from the
medical pack's validators, called as the fault check of those validators
calls them.

The gate: `different_merged` and `unassigned_missed` are 0, no clean name
misfiles, every override holds, and each class's rate of right decisions is
at least the committed baseline (scripts/evals/filing_faultcheck_baseline.json).
`--write-baseline` records the current rates.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import domains
from pipeline import filing

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
CASES = EVALS_DIR / "filing" / "cases.json"
BASELINE = EVALS_DIR / "filing_faultcheck_baseline.json"

SAME, DIFFERENT, UNASSIGNED = "same", "different", "unassigned"


def cases(path: Path = CASES) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class _ByName:
    """A pack's filing, reading the printed name from a bare text."""

    def __init__(self, pack_filing):
        self.inner = pack_filing
        self.entity = pack_filing.entity
        self.takes_hint = pack_filing.takes_hint

    def printed_name(self, record):
        return record

    def match_key(self, name):
        return self.inner.match_key(name)


def _named(text: str):
    return SimpleNamespace(text=text, citation=None)


def file_name(domain, text, folders, placed=None) -> filing.Filed:
    pack_filing = _ByName(domains.get(domain).filing)
    return filing.decide(
        domain=domain, filing=pack_filing, record=_named(text), placed=placed,
        folders=folders,
    )  # fmt: skip


# ---------------------------------------------------------------------------
# Faults
# ---------------------------------------------------------------------------
def _words(text: str) -> list[str]:
    return text.split()


def _swap_word(text: str, old: str, new: str) -> str | None:
    words = _words(text)
    if old not in words:
        return None
    return " ".join(new if w == old else w for w in words)


def _starts_with_title(text: str, titles: list[str]) -> str | None:
    first = _words(text)[0] if _words(text) else ""
    for t in titles:
        if first.rstrip(".").casefold() == t.rstrip(".").casefold():
            return first
    return None


def _ends_with_suffix(text: str, suffixes: list[str]) -> str | None:
    for s in sorted(suffixes, key=len, reverse=True):
        if text.casefold().endswith(" " + s.casefold()):
            return s
    return None


def _one_letter(text: str) -> str:
    """One letter of the longest word changed (to the next letter)."""
    words = _words(text)
    i = max(range(len(words)), key=lambda j: (len(words[j].strip(".")), j))
    w = words[i]
    k = len(w) // 2
    c = w[k]
    if not c.isalpha():
        return text
    nxt = "a" if c.lower() == "z" else chr(ord(c.lower()) + 1)
    words[i] = w[:k] + (nxt.upper() if c.isupper() else nxt) + w[k + 1 :]
    return " ".join(words)


def _initials(text: str) -> str:
    return " ".join(w[0].upper() + "." for w in _words(text) if w[0].isalpha())


def same_faults(text: str, kind: str, vocab: dict) -> list[tuple[str, str]]:
    out = [
        ("case_upper", text.upper()),
        ("case_lower", text.lower()),
        ("case_title", text.title()),
        ("spaces_doubled", "  ".join(_words(text))),
        ("space_after_punctuation_dropped", re.sub(r"([.,])\s+", r"\1", text)),
        ("space_before_punctuation_added", re.sub(r"([.,])", r" \1", text)),
        ("punctuation_dropped", re.sub(r"[.,]", "", text)),
        ("punctuation_added", text + "."),
    ]
    if kind == "patient":
        titles = vocab["titles"]
        title = _starts_with_title(text, titles)
        if title:
            out.append(("title_dropped", text[len(title) :].strip()))
            for old, new in vocab["swaps"]:
                swapped = _swap_word(text, old, new)
                if swapped:
                    out.append(("title_changed", swapped))
        else:
            out += [
                (f"title_added_{t.rstrip('.').lower()}", f"{t} {text}") for t in titles
            ]
    if kind == "vendor":
        suffixes = vocab["suffixes"]
        suffix = _ends_with_suffix(text, suffixes)
        if suffix:
            out.append(("suffix_dropped", text[: -len(suffix)].strip()))
        else:
            out += [
                (f"suffix_added_{i}", f"{text} {s}") for i, s in enumerate(suffixes)
            ]
        for old, new in vocab["swaps"]:
            if old == "&":
                if "&" in text:
                    out.append(("and_for_ampersand", text.replace("&", "and")))
                elif " and " in text:
                    out.append(("ampersand_for_and", text.replace(" and ", " & ")))
                continue
            if text.endswith(old):
                out.append(("suffix_changed", text[: -len(old)] + new))
    seen, unique = {text}, []
    for fault, variant in out:
        if variant not in seen:
            seen.add(variant)
            unique.append((fault, variant))
    return unique


def different_faults(text: str, kind: str, vocab: dict, others: list[str]):
    out = [
        ("one_letter_changed", _one_letter(text)),
        ("initials_only", _initials(text)),
    ]
    core = text
    if kind == "patient":
        title = _starts_with_title(text, vocab["titles"])
        core = text[len(title) :].strip() if title else text
    elif kind == "vendor":
        suffix = _ends_with_suffix(text, vocab["suffixes"])
        core = text[: -len(suffix)].strip() if suffix else text
    words = _words(core)
    if len(words) > 1:
        out.append(("surname_missing", " ".join(words[:-1])))
        for other in others:
            first = _words(other)[0]
            if first.casefold() != words[0].casefold():
                out.append(("first_name_different", " ".join([first, *words[1:]])))
                break
    out += [("another_entity", o) for o in others]
    return [(f, v) for f, v in out if v and v != text]


def unassigned_faults(text: str) -> list[tuple[str, str]]:
    words = _words(text)
    return [
        ("blank", ""),
        ("unreadable", "[unreadable]"),
        ("part_unreadable", " ".join([*words[:-1], "[unreadable]"])),
    ]


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Result:
    domain: str
    entity: str
    fault: str
    expect: str
    outcome: str
    variant: str


def folders_of(data: dict) -> tuple[dict, list[str]]:
    """Each domain's folders from its entities' printed names; misfiles."""
    folders: dict[str, dict[str, set[str]]] = defaultdict(dict)
    problems = []
    for e in data["entities"]:
        domain, name = e["domain"], e["name"]
        mine = folders[domain]
        for printed in e["printed"]:
            got = file_name(domain, printed, mine)
            if got.outcome == "new_folder" and name not in mine:
                mine[name] = {got.key}
            elif got.outcome == "new_folder":
                problems.append(f"{domain} {name}: {printed!r} filed to a new folder")
                mine[name].add(got.key)
            elif got.outcome == "folder" and got.target_id != name:
                problems.append(
                    f"{domain} {name}: {printed!r} filed with {got.target_id}"
                )
            elif got.outcome == "unassigned":
                problems.append(f"{domain} {name}: {printed!r} went to Unassigned")
    return folders, problems


def _judge(expect: str, got: filing.Filed, own: str) -> str:
    if expect == UNASSIGNED:
        return "unassigned_ok" if got.outcome == "unassigned" else "unassigned_missed"
    landed = got.target_id if got.outcome == "folder" else None
    if expect == SAME:
        if landed == own:
            return "same_ok"
        return "different_merged" if landed else "same_missed"
    return "different_merged" if landed == own else "different_ok"


def run(data: dict | None = None) -> tuple[list[Result], list[str], list[dict]]:
    data = data or cases()
    folders, problems = folders_of(data)
    results: list[Result] = []
    by_domain = defaultdict(list)
    for e in data["entities"]:
        by_domain[e["domain"]].append(e)
    for e in data["entities"]:
        domain, name, kind = e["domain"], e["name"], e["entity"]
        vocab = data["vocabulary"][kind]
        others = [o["name"] for o in by_domain[domain] if o["name"] != name]
        for printed in e["printed"]:
            rows = [(SAME, f, v) for f, v in same_faults(printed, kind, vocab)]
            rows += [
                (DIFFERENT, f, v)
                for f, v in different_faults(printed, kind, vocab, others)
            ]
            rows += [(UNASSIGNED, f, v) for f, v in unassigned_faults(printed)]
            for expect, fault, variant in rows:
                got = file_name(domain, variant, folders[domain])
                results.append(
                    Result(
                        domain, name, fault, expect, _judge(expect, got, name), variant
                    )
                )
    entity_domain = {e["name"]: e["domain"] for e in data["entities"]}
    for row in data["written"]:
        domain = entity_domain[row["of"]]
        got = file_name(domain, row["text"], folders[domain])
        results.append(
            Result(domain, row["of"], "written", row["expect"],
                   _judge(row["expect"], got, row["of"]), row["text"])
        )  # fmt: skip
    limitations = []
    for row in data["limitations"]:
        domain = entity_domain[row["of"]]
        got = file_name(domain, row["text"], folders[domain])
        landed = got.target_id if got.outcome == "folder" else None
        documented = row.get("expect", "merged")
        happened = "merged" if landed == row["of"] else "missed"
        limitations.append(
            {**row, "happened": happened, "as_documented": happened == documented}
        )
    problems += override_problems(data, folders)
    return results, problems, limitations


def override_problems(data: dict, folders) -> list[str]:
    """A placed document is not filed by its name; a hint only where taken."""
    problems = []
    for e in data["entities"]:
        domain, printed = e["domain"], e["printed"][0]
        takes_hint = domains.get(domain).filing.takes_hint
        for placed in filing.PLACEMENTS:
            got = file_name(domain, printed, folders[domain], placed=placed)
            if placed == filing.HINT and not takes_hint:
                if got.decided_by != "rule" or got.evidence.hint_applied is not False:
                    problems.append(f"{domain}: a hint it doesn't take was applied")
            elif got.decided_by != "user" or got.outcome != "folder":
                problems.append(f"{domain}: a document placed by {placed} was re-filed")
            if filing.filing_hits(got):
                problems.append(f"{domain}: a placed document raised LC-32")
        for blank in ("", "[unreadable]"):
            placed_blank = file_name(
                domain, blank, folders[domain], placed=filing.OWNER
            )
            if filing.filing_hits(placed_blank):
                problems.append(
                    f"{domain}: a placed document with no name raised LC-32"
                )
            if not filing.filing_hits(file_name(domain, blank, folders[domain])):
                problems.append(f"{domain}: a document with no name raised no LC-32")
    problems += _hint_keeps_lc13(data)
    return problems


def _hint_keeps_lc13(data: dict) -> list[str]:
    """
    A document uploaded "for patient X" whose printed patient is someone
    else is placed by the hint, and still gets LC-13: the patient-match
    check compares the printed patient with X, exactly as before.
    """
    from evals.faultcheck import clean_case, outcome  # the medical validators

    problems = []
    for e in data["entities"]:
        if not domains.get(e["domain"]).filing.takes_hint:
            continue
        for doc_id in e["documents"]:
            placed = file_name(e["domain"], e["printed"][0], {}, placed=filing.HINT)
            if placed.decided_by != "user":
                problems.append(f"{doc_id}: the hint did not place the document")
            lc13 = any(h.signal == "LC-13" for h in outcome(clean_case(doc_id)).hits)
            printed_other = not _uploaded_name_matches(doc_id, data)
            if printed_other and not lc13:
                problems.append(f"{doc_id}: another patient's document lost LC-13")
            if not printed_other and lc13:
                problems.append(f"{doc_id}: the uploaded patient's document got LC-13")
    return problems


def _uploaded_name_matches(doc_id: str, data: dict) -> bool:
    manifest = json.loads(
        (EVALS_DIR / "dataset" / "manifest.json").read_text(encoding="utf-8")
    )
    patients = {p["key"]: p["name"] for p in manifest["patients"]}
    uploaded = next(d["patient"] for d in manifest["documents"] if d["id"] == doc_id)
    entity = next(e for e in data["entities"] if doc_id in e["documents"])
    return entity["name"] == patients[uploaded]


# ---------------------------------------------------------------------------
# Report and gate
# ---------------------------------------------------------------------------
RIGHT = {SAME: "same_ok", DIFFERENT: "different_ok", UNASSIGNED: "unassigned_ok"}


def tally(results: list[Result]) -> dict:
    out: dict[str, dict] = {}
    for expect in (SAME, DIFFERENT, UNASSIGNED):
        rows = [r for r in results if r.expect == expect]
        counts = Counter(r.outcome for r in rows)
        out[expect] = {
            "runs": len(rows),
            **dict(sorted(counts.items())),
            "rate": round(counts[RIGHT[expect]] / len(rows), 4) if rows else 1.0,
        }
    return out


def gate(results, problems, baseline: dict | None) -> list[str]:
    failures = list(problems)
    for r in results:
        if r.outcome == "different_merged":
            failures.append(f"merged: {r.domain} {r.entity} {r.fault} ({r.expect})")
        if r.outcome == "unassigned_missed":
            failures.append(f"filed with no name: {r.domain} {r.entity} {r.fault}")
    if baseline:
        now = tally(results)
        for expect, row in baseline.get("classes", {}).items():
            if now.get(expect, {}).get("rate", 0) < row["rate"]:
                failures.append(
                    f"{expect}: rate {now[expect]['rate']} below the baseline {row['rate']}"
                )
    return failures


def report(results, problems, limitations) -> str:
    lines = ["filing fault check"]
    for expect, row in tally(results).items():
        extra = ", ".join(
            f"{k} {v}" for k, v in row.items() if k not in ("runs", "rate")
        )
        lines.append(f"  {expect}: {row['runs']} runs, rate {row['rate']} ({extra})")
    missed = Counter((r.domain, r.fault) for r in results if r.outcome == "same_missed")
    for (domain, fault), n in sorted(missed.items()):
        lines.append(f"    same_missed {domain} {fault}: {n}")
    for row in limitations:
        mark = "as documented" if row["as_documented"] else "CHANGED"
        lines.append(f"  limitation {row['of']!r}: {row['happened']} ({mark})")
    lines.append(f"  overrides and clean names: {len(problems)} problem(s)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.filing_faultcheck")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)
    results, problems, limitations = run()
    print(report(results, problems, limitations))
    if args.write_baseline:
        body = {"classes": tally(results)}
        BASELINE.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE}")
    baseline = (
        json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else None
    )
    failures = gate(results, problems, baseline)
    for f in failures:
        print("FAIL", f)
    print("filing fault check:", "FAIL" if failures else "ok")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
