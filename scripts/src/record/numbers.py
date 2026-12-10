"""
The numbers in a text, as a check of model-written text compares them with
the facts or lines it cites: a comparator, a minus sign and a range belong
to the number ("< 1.6", "-5" and "1-6" are each one number), and a
comparator written in words is the same comparator ("less than 0.5"). Commas
that only group a number's digits are not part of it ("1,83,210.29" and
"183,210.29" are 183210.29).
Shared by every pack's overview check and the chat's answer check.
"""

import re
import unicodedata

# A token: letters and digits, joined by . , ' or - inside it ("8.9",
# "2024-09-05", "Uprise-D3", "TSH's"). One with a digit is a number.
_SIGN_MARK = "\ue000"  # a private-use character standing for a minus sign
_TOKEN = re.compile(r"(?:[<>≤≥\ue000](?=\d))?[^\W_]+(?:[.,'’\-][^\W_]+)*", re.UNICODE)
# A minus sign before a number is part of it ("-5" is not 5): a hyphen,
# minus or en dash right before a digit, at the start of the text or after
# a space, "(", ":" or a quote, and not after another number ("1 -6" stays a
# range). Inside a token it joins instead ("1-6", "11-04-2025").
_SIGN = re.compile(r"(?:^|(?<=[\s(:\"]))[-\u2212\u2013](?=\d)")


# A whole number with its digits grouped by commas, in threes ("183,210.29")
# or the Indian way ("1,83,210.29"). Anything else with a comma is left as it
# is written: "1,2" may be a list, and "0,123" a decimal.
_GROUPED = re.compile(
    r"[<>≤≥\-]?[1-9](?:\d{0,2}(?:,\d{3})+|\d?(?:,\d{2})*,\d{3})(?:\.\d+)?", re.ASCII
)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


# A comparator is part of the number it qualifies: "< 1.6" is not 1.6.
_COMPARED = re.compile(r"([<>≤≥])\s*/?\s*(=?)\s*(?=\d)")
# A comparator written in words is the same comparator: "less than 0.5" is
# "<0.5", as printed, and not the 0.5 a line printing "0.5" holds. The
# longer phrases come first ("less than or equal to" before "less than").
_WRITTEN = {
    "less than or equal to": "≤",
    "greater than or equal to": "≥",
    "no more than": "≤",
    "no less than": "≥",
    "at most": "≤",
    "at least": "≥",
    "less than": "<",
    "lower than": "<",
    "below": "<",
    "greater than": ">",
    "more than": ">",
    "higher than": ">",
    "above": ">",
}
_WRITTEN_COMPARED = re.compile(
    r"\b("
    + "|".join(w.replace(" ", r"\s+") for w in _WRITTEN)
    + r")\s+(?=[\d"
    + _SIGN_MARK
    + "])"
)


def _signed(text: str) -> str:
    """`text` with each minus sign of a number (_SIGN) marked."""

    def mark(m: re.Match) -> str:
        before = text[: m.start()].rstrip(" \t\n(:")
        return m[0] if before[-1:].isdigit() else _SIGN_MARK

    return _SIGN.sub(mark, text.replace(_SIGN_MARK, " "))


def _tokens(text: str) -> list[str]:
    text = _COMPARED.sub(
        lambda m: f" {m[1]}" if not m[2] else f" {'≤' if m[1] in '<≤' else '≥'}",
        _signed(_norm(text)).casefold(),
    )
    text = _WRITTEN_COMPARED.sub(lambda m: " " + _WRITTEN[" ".join(m[1].split())], text)
    tokens = (
        re.sub(r"['’]s$", "", t).replace(_SIGN_MARK, "-") for t in _TOKEN.findall(text)
    )
    return [t.replace(",", "") if _GROUPED.fullmatch(t) else t for t in tokens]


def _is_number(token: str) -> bool:
    return any(c.isdigit() for c in token)


def _is_value(token: str) -> bool:
    """A number with no letters: checked in its context, not alone."""
    return not any(c.isalpha() for c in token)


def numbers(text: str) -> set[str]:
    return {t for t in _tokens(text) if _is_number(t)}


def values_in_order(text: str) -> list[str]:
    """The numbers with no letters in `text` ("14.8", "<0.5", "13-17"), in
    the order they are written; "B12" and "25-OH" are words."""
    return [t for t in _tokens(text) if _is_number(t) and _is_value(t)]
