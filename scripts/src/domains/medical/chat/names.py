"""
The other-patient rule: the chat reads only the open patient's records, so
a question that names another patient of the organisation is answered with
the abstention before any model is asked, and a reply that names one is
never shown. A model may otherwise answer "Kabir Sethi's HbA1c was 6.2%"
from the open patient's own lines: every number and citation checks, and
the name is wrong.

A name is another patient's full name, matched as whole words, case,
spacing and punctuation aside ("kabir  sethi's" names Kabir Sethi). Only
the organisation's other patients' names are known, so a person who isn't
a patient here (a relative, a doctor) is not caught by this rule; their
records aren't in the scope either. A name that is part of the open
patient's own name is left out, so asking about "Arjun Menon Rao" never
trips on a patient named "Arjun Menon".

The names are compared in memory only: never sent to the model, logged,
stored or put in a failure (docs/adr/0008-patient-data-protection.md).
See docs/adr/0017-questions-on-a-patients-records.md.
"""

import re
from collections.abc import Iterable


def _words(text: str) -> str:
    """`text` as lower-case words split by single spaces, padded with one."""
    return " " + " ".join(re.findall(r"[^\W_]+", text.casefold())) + " "


def others_of(own: str, names: Iterable[str]) -> tuple[str, ...]:
    """The names the rule checks for on `own`'s page: every other name,
    less those that are empty or part of `own` (the same name included)."""
    mine = _words(own or "")
    kept = []
    for name in names:
        words = _words(name or "")
        if words.strip() and words not in mine:
            kept.append(name)
    return tuple(sorted(set(kept)))


def names_another(text: str, others: Iterable[str]) -> bool:
    """Whether `text` names any of `others` as whole words."""
    words = _words(text)
    return any((w := _words(n)).strip() and w in words for n in others)
