"""
What a model's answer may say, given what the tools returned in one
exchange: the citations it quotes, whether each is one a tool returned,
and the numbers the lines it cites support.

The chat's answer check (chat/check.py) and the evals that score answers
(evals/answer_score.py, for evals.mcp_eval and evals.chat_eval) share
these, so an answer the eval would fail is never shown. A cited answer is
held to the numbers of the entries it cites (the patient overview's check
of numbers, reused), not to anything read elsewhere in the exchange.
See docs/adr/0012-shared-tool-layer.md and
docs/adr/0017-questions-on-a-patients-records.md.

Tool answers have the shape {"citations": [...], "result": {...}}, in which
every listed entry of the result carries its own `cite`. Citations are

    patient:<id>                       the patient's registration
    document:<id>                      the document's upload (name, date)
    document:<id>#p2:7-9               lines of the document's transcription
    document:<id>#text-layer:p3:1-40   lines of the PDF's own text layer
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from summary.overview import numbers
from tools.base import cite as lines_cite

CITATION = re.compile(
    r"(patient|document):([0-9a-fA-F-]{36})(?:#(text-layer:)?p(\d+):(\d+)(?:-(\d+))?)?"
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


def cited_entries(value: Any) -> list[tuple[Cite, str]]:
    """Each result entry with its own `cite`, and the text of that entry
    alone (entries nested in it, with cites of their own, left out)."""
    out: list[tuple[Cite, str]] = []
    if isinstance(value, dict):
        if isinstance(value.get("cite"), str):
            own = {k: v for k, v in value.items() if k != "cite" and not has_cite(v)}
            text = json.dumps(own, ensure_ascii=False)
            out.extend((c, text) for c in citations_in(value["cite"]))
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
    entries: list[tuple[Cite, str]] = field(default_factory=list)

    def add(self, structured: dict | None, raw: str) -> None:
        self.text.append(raw)
        if not structured:
            return
        for c in structured.get("citations", []):
            self.cites.extend(citations_in(c))
        result = structured.get("result", {})
        for d in result.get("documents", []):
            self.names[d["document_id"].lower()] = d["original_name"]
        self.entries.extend(cited_entries(result))

    def returned(self, cite: Cite) -> bool:
        """Whether a tool returned `cite`, or a wider citation covering it."""
        return any(cite.within(c) for c in self.cites)


def overlaps(a: Cite, b: Cite) -> bool:
    return (
        (a.kind, a.target, a.layer, a.page) == (b.kind, b.target, b.layer, b.page)
        and a.first is not None
        and b.first is not None
        and a.first <= b.last
        and b.first <= a.last
    )


def whole_word(value: str, text: str) -> bool:
    """Whether `value` is in `text` as a whole word or number: not inside a
    longer number or word ("132" is not in "1132" or "13.2" in "13.25")."""
    pattern = r"(?<![\w.])" + re.escape(norm(value)) + r"(?![\w]|\.\d)"
    return re.search(pattern, norm(text)) is not None


def supported_numbers(question: str, quoted: list[Cite], session: Session) -> set[str]:
    """
    The numbers an answer may give: those of the entries it cites and of the
    question. A number read elsewhere in the session is not shown by the
    lines cited for it. An answer that cites nothing is held to what the
    tools returned; only an abstention can pass so.
    """
    if not quoted:
        texts = session.text
    else:
        texts = [question] + [
            text
            for cite, text in session.entries
            if any(q == cite or overlaps(q, cite) for q in quoted)
        ]
    return set().union(*(numbers(t) for t in texts))


def unknown_numbers(question: str, answer: str, session: Session) -> list[str]:
    """The numbers in `answer` (citations aside) that its cited lines don't hold."""
    quoted = citations_in(answer)
    found = numbers(without_citations(answer))
    return sorted(found - supported_numbers(question, quoted, session))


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
