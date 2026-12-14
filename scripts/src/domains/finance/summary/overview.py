"""
A folder summary's overview: a few sentences the model writes from the
computed facts, and the deterministic check that decides whether they are
shown. The same pattern as the patient summary's overview
(domains/medical/summary/overview.py), with this pack's facts and words.

The model sees only `facts_text(facts)`, the facts as plain lines, without
their citations (the page cites every amount). Its reply is checked token
by token:
- every token with a digit must be a token of the facts (amounts compared
  without digit grouping or trailing zeros, so "12,702.40" is 12702.40),
  and must stand near (CONTEXT tokens either side, in the same sentence,
  fillers skipped) a word of what the facts say it is: code writes the
  facts, so it knows that 12702.40 is one vendor's total and 3 the count
  of flagged invoices. A vendor's amount given to another vendor, or a
  count given to the wrong thing, fails; a name with digits in it is
  whole and passes as a name;
- every other word must be a word of the facts' own lines (a vendor's
  name, a month, a tax head, the lines' fixed words) or one of a fixed
  list of ordinary words (OVERVIEW_WORDS), which holds no judgement,
  advice or claim. So a name or a number that isn't in the facts can't get
  through, and neither can "overspent", "should" or "too much".

A reply that fails is sent back once with what failed (RETRIES); if the
second fails too, no overview is shown and the summary says it was left
out (counts only). The check never edits a reply. Only the primary model
writes it, as for the patient summary
(docs/adr/0013-model-choice-after-the-first-live-evals.md).
"""

import re
from dataclasses import dataclass, field

from domains.finance.summary.facts import Facts, money

MAX_TOKENS = 300
RETRIES = 1
CONTEXT = 5
# A claim ("largest") may end a phrase further from what it is said of.
CLAIM_CONTEXT = 8

# Ordinary words an overview may use besides the facts' own. No judgement,
# advice, hedge or claim belongs here: adding one is a decision.
OVERVIEW_WORDS = frozenset(
    """
    a an the this that these those it its they them their there here
    and or but nor so also both each every all any some only
    is are was were be been being has have had
    of in on at to from by for with over under between across
    after before during since until through per about into than then
    as same other another more most first last latest earliest
    folder folders invoice invoices receipt receipts document documents bill bills
    amount amounts total totals totalled totaling totalling sum sums spend spent
    spending
    paid charged
    vendor vendors supplier suppliers month months tax taxes
    date dated dates undated period range covers covered cover spans spanning
    which who whose one two three four five six seven eight nine ten eleven twelve
    rs inr rupees
    held holds hold include includes included including list lists listed
    contain contains contained containing summary summaries summarises summarizes
    shown show shows printed recorded read
    awaiting await awaits review reviewed flagged possible duplicate duplicates
    not none no
    together combined altogether overall
    """.split()
)

FILLERS = frozenset(
    "a an the of was were is are in on at to from by for with and its their"
    " which this that as has have had rs inr rupees".split()
)

NUMBER_WORDS = {
    w: str(n)
    for n, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve".split()
    )
}

_TOKEN = re.compile(r"[^\W_]+(?:[.,'’\-/][^\W_]+)*", re.UNICODE)
_SENTENCE_END = re.compile(r"[.!?;]+(?:\s+|$)|\n+")
# "Rs. 1,200" is one phrase: its full stop ends no sentence.
_CURRENCY_STOP = re.compile(r"\b(rs|inr)\.\s*", re.IGNORECASE)


def _norm(token: str) -> str:
    """A token compared case-free; a number without grouping or trailing zeros."""
    t = token.casefold()
    if not any(c.isdigit() for c in t):
        return t
    if re.fullmatch(r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?", t):
        t = t.replace(",", "")
        if "." in t:
            t = t.rstrip("0").rstrip(".")
    return t


def _tokens(text: str) -> list[str]:
    return [_norm(t) for t in _TOKEN.findall(text)]


def _is_number(token: str) -> bool:
    return any(c.isdigit() for c in token)


@dataclass(frozen=True)
class FactLines:
    """The facts' text, with what each number in it is of."""

    text: str
    vocabulary: frozenset[str]
    # Each number of the facts, with the word sets of what it is of.
    subjects: dict[str, list[set[str]]]
    # Tokens with digits that are part of a name (a vendor's, a month's).
    names: frozenset[str]
    # Each word that claims something ("largest"), with what it may be said of.
    claims: dict[str, list[set[str]]]
    # Names of the facts with a full stop in them ("Pvt. Ltd."), whose full
    # stops end no sentence.
    dotted: tuple[str, ...] = ()
    currencies: dict[str, set[str]] = field(default_factory=dict)


class _Writer:
    def __init__(self):
        self.lines: list[str] = []
        self.vocabulary: set[str] = set()
        self.subjects: dict[str, list[set[str]]] = {}
        self.names: set[str] = set()
        self.claims: dict[str, list[set[str]]] = {}
        self.dotted: list[str] = []

    def claim(self, words: str, said_of: str) -> None:
        subject = {t for t in _tokens(said_of) if not _is_number(t)}
        for word in words.split():
            self.claims.setdefault(word, []).append(subject)

    def add(self, line: str, *values: tuple[str, str], name: str = "") -> None:
        """
        A line, and each value in it with the words of what it is. `name`
        is the line's subject name, whose digit tokens are names, not values.
        """
        self.lines.append(line)
        if "." in name and name not in self.dotted:
            self.dotted.append(name)
        self.vocabulary |= {t for t in _tokens(line) if not _is_number(t)}
        for t in _tokens(name):
            if _is_number(t):
                self.names.add(t)
        subject_words = {t for t in _tokens(name) if not _is_number(t)}
        for value, said_of in values:
            words = {t for t in _tokens(said_of) if not _is_number(t)}
            for t in _tokens(value):
                if _is_number(t):
                    self.subjects.setdefault(t, []).append(words | subject_words)

    def done(self) -> FactLines:
        return FactLines(
            "\n".join(self.lines),
            frozenset(self.vocabulary),
            self.subjects,
            frozenset(self.names),
            self.claims,
            tuple(self.dotted),
        )


INVOICES = "invoices invoice receipts receipt documents document"


def _invoices(n: int) -> str:
    return "invoice" if n == 1 else "invoices"


def facts_text(facts: Facts) -> FactLines:
    """The computed facts as plain lines, with the subject of every value."""
    w = _Writer()
    n = str(len(facts.invoices))
    w.add(f"Invoices and receipts: {n}.", (n, INVOICES))
    if facts.first is not None:
        span = f"{facts.first.isoformat()} to {facts.last.isoformat()}"
        w.add(
            f"Dated: {span}.",
            (span, f"dated date dates range period from {INVOICES}"),
        )
    if facts.undated:
        u = str(facts.undated)
        w.add(f"Undated invoices: {u}.", (u, f"undated {INVOICES}"))
    if facts.others:
        o = str(facts.others)
        w.add(
            f"Other documents, not invoices or receipts: {o}.",
            (o, "other documents document"),
        )
    for group in facts.totals:
        t, c = facts.display(group), str(group.count)
        w.add(
            f"Total of all invoice totals: {t} across {c} invoices.",
            (t, "total totals totalling all spend spent sum altogether overall"),
            (c, f"{INVOICES} total totals"),
        )
    if facts.no_total:
        m = str(facts.no_total)
        w.add(
            f"Invoices with no total read: {m}.",
            (m, f"{INVOICES} no total read not"),
        )
    v = str(len({g.label for g in facts.by_vendor}))
    multiple = len(facts.totals) > 1
    w.add(
        f"Vendors by currency: {v}."
        if multiple
        else f"Vendors, by total, largest first: {v}.",
        (v, "vendors vendor suppliers supplier"),
    )
    if facts.by_vendor and not multiple:
        top = facts.by_vendor[0]
        # Only the vendor with the largest total may be called the largest
        # (by_vendor is ordered so; a tie names none).
        if len(facts.by_vendor) == 1 or facts.by_vendor[1].total < top.total:
            w.claim("largest highest biggest most", top.label)
    # A group's amount and count are said of its name only: an amount
    # beside another vendor's, month's or tax head's name fails.
    for head, groups in (
        ("Vendor", facts.by_vendor),
        ("Month", facts.by_month),
        ("Tax", facts.by_tax),
    ):
        for g in groups:
            t, c = facts.display(g), g.count
            w.add(
                f"{head} {g.label}: {t} across {c} {_invoices(c)}.",
                (t, ""),
                (str(c), ""),
                name=g.label,
            )
    a = str(facts.awaiting)
    w.add(
        f"Invoices awaiting review (flagged): {a}.",
        (a, f"awaiting review reviewed flagged {INVOICES}"),
    )
    d = str(facts.duplicates)
    w.add(
        f"Possible duplicates flagged: {d}.",
        (d, f"possible duplicate duplicates flagged {INVOICES}"),
    )
    if facts.not_included:
        x = str(facts.not_included)
        w.add(
            f"Documents not included, still processing or not read: {x}.",
            (x, "documents document not included processing read"),
        )
    lines = w.done()
    if facts.explicit_currency:
        for g in facts.totals + facts.by_vendor + facts.by_month + facts.by_tax:
            lines.currencies.setdefault(_norm(money(g.total)), set()).add(
                g.currency.casefold()
            )
    return lines


# -------------------------------------------------------------------
# The check
# -------------------------------------------------------------------
@dataclass(frozen=True)
class CheckResult:
    # What failed: sent back to the model on a retry; only the counts are
    # logged or shown.
    numbers: tuple[str, ...] = ()
    words: tuple[str, ...] = ()

    @property
    def unknown_numbers(self) -> int:
        return len(self.numbers)

    @property
    def unknown_words(self) -> int:
        return len(self.words)

    @property
    def missing_facts(self) -> int:
        # The folder's overview must name nothing in particular: the
        # patient overview's allergies and medicines have no counterpart
        # among invoice totals.
        return 0

    @property
    def ok(self) -> bool:
        return not self.numbers and not self.words


def _sentences(text: str, dotted: tuple[str, ...] = ()) -> list[list[str]]:
    # A sentence ends at ". " but not inside an amount ("12,702.40"), after
    # "Rs." or inside a name the facts hold ("Pvt. Ltd.").
    text = _CURRENCY_STOP.sub(r"\1 ", text)
    for name in dotted:
        text = re.sub(re.escape(name), name.replace(".", " "), text, flags=re.I)
    return [_tokens(s) for s in _SENTENCE_END.split(text) if s.strip()]


def _near(segment: list[str], i: int) -> set[str]:
    before = [t for t in segment[:i] if t not in FILLERS][-CONTEXT:]
    after = [t for t in segment[i + 1 :] if t not in FILLERS][:CONTEXT]
    return set(before) | set(after)


def _forms(word: str) -> set[str]:
    return {word, word[:-1] if word.endswith("s") else word + "s"}


def check(overview: str, lines: FactLines) -> CheckResult:
    """
    Whether every number of the overview is a number of the facts near a
    word of what it is there, and every other word is known.
    """
    if not isinstance(lines, FactLines):
        raise TypeError("check needs the facts as facts_text writes them")
    vocabulary = lines.vocabulary | OVERVIEW_WORDS
    bad_numbers, bad_words = set(), set()
    for raw in _sentences(overview, lines.dotted):
        segment = [NUMBER_WORDS.get(t, t) for t in raw]
        for i, token in enumerate(segment):
            if _is_number(token):
                if token in lines.currencies and not (
                    i and segment[i - 1] in lines.currencies[token]
                ):
                    bad_numbers.add(token)
                if token in lines.names:
                    continue
                near = {f for t in _near(segment, i) for f in _forms(t)}
                if not any(near & s for s in lines.subjects.get(token, [])):
                    bad_numbers.add(token)
            elif token in lines.claims:
                wide = set(segment[max(0, i - CLAIM_CONTEXT) : i + CLAIM_CONTEXT + 1])
                if not any(wide & s for s in lines.claims[token]):
                    bad_words.add(token)
            elif not (_forms(token) & vocabulary):
                bad_words.add(token)
    return CheckResult(tuple(sorted(bad_numbers)), tuple(sorted(bad_words)))


def retry_message(result: CheckResult) -> str:
    parts = []
    if result.numbers:
        parts.append(
            "these numbers are not in the facts, or not beside what they are"
            " in the facts: " + ", ".join(result.numbers)
        )
    if result.words:
        parts.append("these words are not in the facts: " + ", ".join(result.words))
    return (
        "Your overview can't be shown: "
        + "; ".join(parts)
        + ". Write it again using only the facts, with every number next to"
        " what it is in the facts, written the same way."
    )


@dataclass(frozen=True)
class Overview:
    text: str | None  # shown only when it passed the check
    outcome: str  # "shown", "rejected", "no_model", "empty"
    check: CheckResult | None = None
    attempts: int = 0


def write_overview(facts: Facts, system_prompt: str, *, chat=None) -> Overview:
    """
    The model's overview of the facts, checked; a reply that fails is sent
    back RETRIES times with what failed. Never raises for a model failure.
    Only the primary model writes it.
    """
    import llm

    chat = chat or llm.chat
    lines = facts_text(facts)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": lines.text},
    ]
    result = None
    attempts = 0
    for _ in range(1 + RETRIES):
        try:
            reply = chat(list(messages), max_tokens=MAX_TOKENS, fallback=False)
        except (llm.ModelOutputError, *llm.MODEL_ERRORS):
            if result is not None:
                return Overview(None, "rejected", result, attempts)
            return Overview(None, "no_model")
        attempts += 1
        text = " ".join(reply.split())
        if not text:
            if result is not None:
                return Overview(None, "rejected", result, attempts)
            return Overview(None, "empty", attempts=attempts)
        result = check(text, lines)
        if result.ok:
            return Overview(text, "shown", result, attempts)
        messages += [
            {"role": "assistant", "content": text},
            {"role": "user", "content": retry_message(result)},
        ]
    return Overview(None, "rejected", result, attempts)
