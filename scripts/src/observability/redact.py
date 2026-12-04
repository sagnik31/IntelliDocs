"""
Masking patient identifiers in text that leaves the clinical stores:
validator findings and error text stored on telemetry rows (pipeline_steps,
pipeline_runs), job and summary errors, and log messages.

Two layers, strongest first:

1. Known values: the identifiers a run has seen (the expected patient's
   name and ID, and the name, ID and date of birth printed on the
   document). Each is removed whole, and a name's parts too, so "Mrs.
   Iyer" goes as well as "Meera Iyer".
2. Patterns for identifiers with a fixed shape: e-mail addresses, Indian
   mobile numbers, ABHA numbers, Aadhaar numbers, PAN, and hospital or
   laboratory IDs written as letters, a hyphen and digits (SH-100231,
   SD-25-092011).

Names inside free text that no run has seen are not caught: that would
take a named-entity model, and the clinical stores hold names on purpose.
The clinical stores are never redacted. See
docs/adr/0008-patient-data-protection.md.
"""

import re
from collections.abc import Iterable

# (label, pattern), applied in order: longer shapes before the shorter
# ones they contain (an ABHA number holds twelve digits in a row of four).
PATTERNS = (
    ("[EMAIL]", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("[ABHA]", re.compile(r"(?<![\w-])\d{2}-\d{4}-\d{4}-\d{4}(?![\w-])")),
    ("[AADHAAR]", re.compile(r"(?<![\w-])\d{4}[ -]?\d{4}[ -]?\d{4}(?![\w-])")),
    (
        "[PHONE]",
        re.compile(r"(?<![\w+-])(?:\+91[ -]?|0)?[6-9]\d{4}[ -]?\d{5}(?![\w-])"),
    ),
    ("[PAN]", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("[ID]", re.compile(r"\b[A-Z]{2,5}(?:-\d{2,4})*-\d{5,}\b")),
)
PATIENT = "[PATIENT]"
# Name parts shorter than this are left alone ("Md", initials).
MIN_NAME_PART = 3
_TITLES = {"mr", "mrs", "ms", "miss", "dr", "master", "baby", "smt", "shri"}


def _parts(value: str) -> list[str]:
    words = re.findall(r"[^\W\d_]+", value)
    return [w for w in words if len(w) >= MIN_NAME_PART and w.lower() not in _TITLES]


def known_patterns(values: Iterable[str]) -> list[re.Pattern]:
    """Patterns for known identifiers: each whole value, longest first, then its name parts."""
    wholes, parts = set(), set()
    for value in values:
        value = (value or "").strip()
        if len(value) < MIN_NAME_PART:
            continue
        wholes.add(value)
        parts.update(_parts(value))
    out = []
    for v in sorted(wholes, key=len, reverse=True):
        spaced = r"\s+".join(re.escape(w) for w in v.split())
        out.append(re.compile(rf"(?<!\w){spaced}(?!\w)", re.IGNORECASE))
    for p in sorted(parts, key=len, reverse=True):
        out.append(re.compile(rf"(?<!\w){re.escape(p)}(?!\w)", re.IGNORECASE))
    return out


def redact(text: str | None, known: Iterable[str] = ()) -> str | None:
    """`text` with known identifiers, then patterned ones, replaced by labels."""
    if not text:
        return text
    for pattern in known_patterns(known):
        text = pattern.sub(PATIENT, text)
    for label, pattern in PATTERNS:
        text = pattern.sub(label, text)
    return text


# The telemetry copy of a finding keeps its structure, not what was read:
# these fields are ids, names of fields, page and line numbers.
FINDING_FIELDS = ("validator", "severity", "item_id", "field", "page", "lines")
# Detail keys whose values are structural (an item id, the name of a part).
STRUCTURAL_DETAILS = frozenset({"same_as", "part"})
VALUE = "[value]"
# A quoted value, as a message prints it with !r: the quote must open after
# a non-word character, so "patient's" is not a quote.
_QUOTED = re.compile(r"""(?<!\w)(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')(?!\w)""")
# A number, with its sign, decimals and a range or date's separators; not
# one inside a word or an index ("o12", "reference_ranges[1]").
_NUMBER = re.compile(r"(?<![\w\[])[-+−]?\d[\d.,/:\-–]*(?![\w\]])")


def value_free(text: str | None, known: Iterable[str] = ()) -> str | None:
    """`text` with quoted values and numbers replaced, then identifiers masked."""
    if not text:
        return text
    text = _QUOTED.sub(VALUE, text)
    text = _NUMBER.sub(VALUE, text)
    return redact(text, known)


def redact_finding(finding: dict, known: Iterable[str] = ()) -> dict:
    """
    The telemetry copy of a finding (as stored): its structural fields as
    they are, its message without the values it quotes, and its details'
    keys with their values replaced (an item id or a part's name kept).
    The record keeps the finding whole for review; telemetry never holds
    what was read. See docs/adr/0008-patient-data-protection.md.
    """
    known = list(known)
    out = {k: finding[k] for k in FINDING_FIELDS if k in finding}
    if "message" in finding:
        out["message"] = value_free(finding.get("message"), known)
    if isinstance(finding.get("details"), dict):
        out["details"] = {
            k: (_redact_values(v, known) if k in STRUCTURAL_DETAILS else _mask(v))
            for k, v in finding["details"].items()
        }
    return out


def _mask(value):
    """Every string inside `value` replaced; numbers and booleans kept."""
    if isinstance(value, str):
        return VALUE
    if isinstance(value, dict):
        return {k: _mask(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_mask(v) for v in value]
    return value


def _redact_values(value, known: list[str]):
    """Every string inside `value` (dicts and lists walked) redacted."""
    if isinstance(value, str):
        return redact(value, known)
    if isinstance(value, dict):
        return {k: _redact_values(v, known) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_values(v, known) for v in value]
    return value
