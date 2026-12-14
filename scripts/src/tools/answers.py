"""
What a model's answer may say, given what the tools returned in one
exchange: the citations it quotes, whether each is one a tool returned,
and the numbers the lines it cites support.

The chat's answer check (chat/check.py) and the evals that score answers
(evals/answer_score.py, for evals.mcp_eval and evals.chat_eval) share
these, so an answer the eval would fail is never shown. A cited answer is
held to the numbers of the entries it cites (record/numbers.py, as the
overview checks read them), not to anything read elsewhere in the exchange.
See docs/adr/0012-shared-tool-layer.md and
docs/adr/0017-questions-on-a-patients-records.md.

Tool answers have the shape {"citations": [...], "result": {...}}, in which
every listed entry of the result carries its own `cite`. Citations are

    folder:<id>                        the folder (name, kind, counts)
    document:<id>                      the document's upload (name, date)
    document:<id>#p2:7-9               lines of the document's transcription
    document:<id>#text-layer:p3:1-40   lines of the PDF's own text layer
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from record.numbers import numbers
from tools.base import cite as lines_cite

CITATION = re.compile(
    # No tool returns patient:<id> any more; one in an answer is still
    # read as a citation, so it fails as one no tool returned.
    r"(folder|patient|document):([0-9a-fA-F-]{36})"
    r"(?:#(text-layer:)?p(\d+):(\d+)(?:-(\d+))?)?"
)
ABSTAIN = re.compile(
    r"records hold no answer|no (?:such )?(?:result|record|answer) in the records", re.I
)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


@dataclass(frozen=True)
class Cite:
    kind: str
    target: str
    layer: bool = False
    page: int | None = None
    first: int | None = None
    last: int | None = None

    @classmethod
    def parse(cls, m: re.Match) -> "Cite":
        page = int(m.group(4)) if m.group(4) else None
        first = int(m.group(5)) if m.group(5) else None
        last = int(m.group(6)) if m.group(6) else first
        return cls(m.group(1), m.group(2).lower(), bool(m.group(3)), page, first, last)

    def within(self, other: "Cite") -> bool:
        """Whether this citation covers no more than `other` does."""
        if (self.kind, self.target, self.layer) != (
            other.kind,
            other.target,
            other.layer,
        ):
            return False
        if self.page is None:
            return True
        if self.first > self.last:  # a reversed range ("p1:5-3") covers nothing
            return False
        return (
            other.page == self.page
            and other.first is not None
            and other.first <= self.first
            and self.last <= other.last
        )

    def text(self) -> str:
        """The citation in the tools' form."""
        out = f"{self.kind}:{self.target}"
        if self.page is None:
            return out
        layer = "text-layer:" if self.layer else ""
        lines = (
            f"{self.first}" if self.last == self.first else f"{self.first}-{self.last}"
        )
        return f"{out}#{layer}p{self.page}:{lines}"


def citations_in(text: str) -> list[Cite]:
    return [Cite.parse(m) for m in CITATION.finditer(text)]


def without_citations(text: str) -> str:
    return CITATION.sub(" ", text)


def has_cite(value: Any) -> bool:
    if isinstance(value, dict):
        return "cite" in value or any(has_cite(v) for v in value.values())
    if isinstance(value, list):
        return any(has_cite(v) for v in value)
    return False


# Keys of a tool's result that say where something is or how much was
# returned, not what the record says: a line or page number, a count, an
# id. They are never evidence for a number in an answer. Ids are left out
# whatever they hold; the others when they hold a number.
IDS = frozenset({"cite", "item_id", "document_id", "folder_id", "documents_read"})
STRUCTURAL = frozenset(
    "number page first last line page_lines layer_lines cut more left_out"
    " open lines_returned hits".split()
)


def _structural(key: str, value: Any) -> bool:
    return key in IDS or (key in STRUCTURAL and isinstance(value, int | float))


def _evidence(entry: dict) -> str:
    """The text of an entry's own clinical fields (structural keys and
    entries with cites of their own left out)."""
    own = {k: v for k, v in entry.items() if not _structural(k, v) and not has_cite(v)}
    return json.dumps(own, ensure_ascii=False)


def _numbered_lines(value: dict) -> list[dict] | None:
    """The numbered lines of a get_lines-style result ({"number", "text"}),
    or None when it has none."""
    lines = value.get("lines")
    if not isinstance(lines, list) or not lines:
        return None
    if all(isinstance(x, dict) and {"number", "text"} <= set(x) for x in lines):
        return lines
    return None


def cited_entries(value: Any) -> list[tuple[Cite, str, tuple[Cite, ...]]]:
    """Each result entry with its own `cite`, the text of that entry's
    clinical fields alone (entries nested in it, with cites of their own,
    left out), and every citation the entry needs together. A result of
    numbered lines is one entry per line, cited by its own line, so a
    citation narrower than what was returned holds only the lines it names.
    An entry worked out from several lines (a sum, cited to each line it
    added) needs them all: citing one of them doesn't show it."""
    out: list[tuple[Cite, str, tuple[Cite, ...]]] = []
    if isinstance(value, dict):
        if isinstance(value.get("cite"), str):
            lines = _numbered_lines(value)
            cites = citations_in(value["cite"])
            for c in cites:
                if lines is not None and c.page is not None:
                    for x in lines:
                        n = x["number"]
                        if isinstance(n, int) and c.first <= n <= c.last:
                            line = Cite(c.kind, c.target, c.layer, c.page, n, n)
                            text = json.dumps({"text": x["text"]}, ensure_ascii=False)
                            out.append((line, text, (line,)))
                else:
                    out.append((c, _evidence(value), tuple(cites)))
        for k, v in value.items():
            if k != "cite":
                out.extend(cited_entries(v))
    elif isinstance(value, list):
        for v in value:
            out.extend(cited_entries(v))
    return out


@dataclass
class Session:
    """What the tools returned in one exchange: citations, text, file names,
    and each cited entry's own text."""

    cites: list[Cite] = field(default_factory=list)
    text: list[str] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)  # document id -> file name
    # (citation, text, every citation the entry needs together)
    entries: list[tuple[Cite, str, tuple[Cite, ...]]] = field(default_factory=list)
    reads: int = 0  # tool calls that returned a result (an error is none)

    def add(self, structured: dict | None, raw: str) -> None:
        self.text.append(raw)
        if not structured:
            return
        self.reads += 1
        for c in structured.get("citations", []):
            self.cites.extend(citations_in(c))
        result = structured.get("result", {})
        for d in result.get("documents", []):
            self.names[d["document_id"].lower()] = d["original_name"]
        # A tool that returns values from several documents may name each.
        for v in result.get("values", []):
            if isinstance(v, dict) and v.get("document_id") and v.get("original_name"):
                self.names.setdefault(v["document_id"].lower(), v["original_name"])
        self.entries.extend(cited_entries(result))

    def returned(self, cite: Cite) -> bool:
        """Whether a tool returned `cite`, or a wider citation covering it."""
        return any(cite.within(c) for c in self.cites)


def overlaps(a: Cite, b: Cite) -> bool:
    return (
        (a.kind, a.target, a.layer, a.page) == (b.kind, b.target, b.layer, b.page)
        and a.first is not None
        and b.first is not None
        and a.first <= a.last
        and b.first <= b.last
        and a.first <= b.last
        and b.first <= a.last
    )


def whole_word(value: str, text: str) -> bool:
    """Whether `value` is in `text` as a whole word or number: not inside a
    longer number or word ("132" is not in "1132" or "13.2" in "13.25")."""
    pattern = r"(?<![\w.])" + re.escape(norm(value)) + r"(?![\w]|\.\d)"
    return re.search(pattern, norm(text)) is not None


def supported_texts(quoted: list[Cite], session: Session) -> list[str]:
    """
    What an answer may draw on: the entries it cites, never the question (a
    number asked about is not shown by being asked) nor a line number, page
    or count. A number read elsewhere in the session is not shown by the
    lines cited for it, and a number worked out from several lines only by
    citing them all. An answer that cites nothing is held to what the tools
    returned; only an abstention can pass so.
    """
    if not quoted:
        return session.text
    return [
        text
        for _, text, together in session.entries
        if all(any(q == c or overlaps(q, c) for q in quoted) for c in together)
    ]


def supported_numbers(quoted: list[Cite], session: Session) -> set[str]:
    """The numbers of supported_texts."""
    return set().union(*(numbers(t) for t in supported_texts(quoted, session)))


# A date written with its month in words, day first or month first: "14 Jun
# 2024", "14th June, 2024", "14-Jun-2024", "June 14, 2024". The month in
# words makes it unambiguous; "03/04/2024" is never read as a date here.
_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ],
        start=1,
    )
    for m in names
}
_MONTH = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
_WORD_DATE = re.compile(
    rf"(?<![\w.])(?:(?P<d1>{_DAY})[\s-]+(?P<m1>{_MONTH})[\s,-]+(?P<y1>\d{{4}})"
    rf"|(?P<m2>{_MONTH})[\s-]+(?P<d2>{_DAY}),?[\s-]+(?P<y2>\d{{4}}))(?![\w.])",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"(?<![\w.-])(\d{4})-(\d{2})-(\d{2})(?![\w-]|\.\d)")


def _word_date(m: re.Match) -> date | None:
    day, month, year = (m["d1"], m["m1"], m["y1"]) if m["d1"] else (
        m["d2"], m["m2"], m["y2"]
    )  # fmt: skip
    try:
        return date(
            int(year),
            _MONTHS[month.rstrip(".").casefold()],
            int(re.match(r"\d+", day)[0]),
        )
    except ValueError:
        return None


def dates_in(text: str) -> set[date]:
    """The dates `text` gives as an ISO date or with its month in words."""
    found = {d for m in _WORD_DATE.finditer(text) if (d := _word_date(m))}
    for y, mo, d in _ISO_DATE.findall(text):
        try:
            found.add(date(int(y), int(mo), int(d)))
        except ValueError:
            continue
    return found


def without_known_dates(text: str, texts: list[str]) -> str:
    """`text` with each date written with its month in words taken out when
    `texts` give the same day ("14 Jun 2024" for a returned "2024-06-14"):
    the same date written another way, not a number of its own. A date no
    text gives keeps its numbers, so they are checked as any other."""
    known = set().union(*(dates_in(t) for t in texts))
    return _WORD_DATE.sub(lambda m: " " if _word_date(m) in known else m[0], text)


def without_names(text: str, session: Session) -> str:
    """`text` with each file name and document id a tool returned in this
    exchange taken out. A file name or id says which document an answer read
    ("d13_lab_report.pdf", "report_2024-09-05.pdf", "905e736e-…"),
    not a value read from it, so its digits are no number of the answer. Only
    a returned name or id, exactly as returned (case aside), is taken out: an
    invented or altered one keeps its digits."""
    for name in sorted(set(session.names.values()), key=len, reverse=True):
        if name:
            text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    ids = set(session.names) | {c.target for c in session.cites if c.kind == "document"}
    for doc_id in ids:
        # A whole id only: not one inside a longer id or word.
        text = re.sub(
            r"(?<![\w-])" + re.escape(doc_id) + r"(?![\w-])",
            " ",
            text,
            flags=re.IGNORECASE,
        )
    return text


# A page and line written in words, in one of five forms, case aside: "line
# N of page P", "lines N-M of page P", "lines N to M of page P", "page P,
# line N", "page P, lines N-M". Nothing else is read as one.
_LINE_PHRASE = re.compile(
    r"(?<![\w.])(?:"
    r"line\s+(?P<a1>\d+)\s+of\s+page\s+(?P<p1>\d+)"
    r"|lines\s+(?P<a2>\d+)(?:\s*-\s*|\s+to\s+)(?P<b2>\d+)\s+of\s+page\s+(?P<p2>\d+)"
    r"|page\s+(?P<p3>\d+),\s*line\s+(?P<a3>\d+)"
    r"|page\s+(?P<p4>\d+),\s*lines\s+(?P<a4>\d+)\s*-\s*(?P<b4>\d+)"
    r")(?![\w]|\.\d|\s*-\s*\d)",
    re.IGNORECASE,
)


def _line_phrase(m: re.Match) -> tuple[int, int, int]:
    """(page, first line, last line) of a _LINE_PHRASE match."""
    for i in "1234":
        if m["p" + i] is not None:
            first = int(m["a" + i])
            last = int(m["b" + i]) if i in "24" else first
            return int(m["p" + i]), first, last
    raise ValueError(m[0])


def without_cited_lines(text: str, quoted: list[Cite], session: Session) -> str:
    """`text` with each page and line written in words ("line 23 of page 1")
    taken out when the same answer quotes a citation of that page whose lines
    include them, and a tool returned that citation in this exchange. Such a
    phrase says where the value is read, as the citation beside it does, so
    its digits are no number of the answer. Only the five forms of
    _LINE_PHRASE count; a phrase naming a line outside its citation, another
    page, a citation no tool returned or none at all keeps its digits, so they
    are checked as any other."""
    cites = [q for q in quoted if q.page is not None and session.returned(q)]

    def covered(m: re.Match) -> str:
        page, first, last = _line_phrase(m)
        if first <= last and any(
            q.page == page and q.first <= first and last <= q.last for q in cites
        ):
            return " "
        return m[0]

    return _LINE_PHRASE.sub(covered, text)


def unknown_numbers(question: str, answer: str, session: Session) -> list[str]:
    """The numbers in `answer` (citations and returned file names aside)
    that its cited lines don't hold. A date with its month in words is the
    date the cited entries give, written another way, when they give that
    day; a page and line in words is the place a returned citation it quotes
    names (without_cited_lines). The question is not evidence: it is taken
    only so every caller passes the same exchange."""
    quoted = citations_in(answer)
    return unsupported_in_claim(answer, session, supported_texts(quoted, session))


def unsupported_in_claim(answer: str, session: Session, texts: list[str]) -> list[str]:
    """Check only this claim. Empty evidence never falls back to the session."""
    quoted = citations_in(answer)
    text = without_cited_lines(without_citations(answer), quoted, session)
    text = without_known_dates(without_names(text, session), texts)
    return sorted(numbers(text) - set().union(*(numbers(t) for t in texts)))


# -------------------------------------------------------------------
# A document tool's answer, as the MCP server and the chat give it
# -------------------------------------------------------------------
def document_cites(document_id: str, value: Any) -> Any:
    """Every `cite` in a result, made to name its document."""
    if isinstance(value, dict):
        return {
            k: f"document:{document_id}#{v}" if k == "cite" and isinstance(v, str)
            else document_cites(document_id, v)
            for k, v in value.items()
        }  # fmt: skip
    if isinstance(value, list):
        return [document_cites(document_id, v) for v in value]
    return value


def collect_cites(value: Any) -> list[str]:
    if isinstance(value, dict):
        own = [value["cite"]] if isinstance(value.get("cite"), str) else []
        return own + [
            c for k, v in value.items() if k != "cite" for c in collect_cites(v)
        ]
    if isinstance(value, list):
        return [c for v in value for c in collect_cites(v)]
    return []


def document_answer(tool: str, document_id: str, result: dict) -> dict:
    """
    A document tool's output as {"citations", "result"}: every `cite` names
    the document, the result says which document it is, and the citations
    list every place a value came from (the text layer's lines as one).
    """
    result = document_cites(document_id, result)
    result["document_id"] = document_id
    if tool == "get_text_layer":
        if not result["lines"]:
            citations = []
        else:
            first, last = result["lines"][0]["number"], result["lines"][-1]["number"]
            where = lines_cite(result["page"], first, last)
            citations = [f"document:{document_id}#text-layer:{where}"]
    else:
        citations = list(dict.fromkeys(collect_cites(result)))
    return {"citations": citations, "result": result}
