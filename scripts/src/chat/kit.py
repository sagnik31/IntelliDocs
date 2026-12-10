"""
What a domain pack gives the chat: the core (engine.py, check.py,
store.py) runs the tool loop, the budgets, the answer check and the
outcome for any pack; the pack says what is in reach (its scope, one case
fixed by code), which tools the model is offered, the system prompt, the
refusal sentence and the rule that refuses advice before any model is
asked, the rule that a text names someone outside the scope, and how a
cited answer's chips and notes are built.

A scope names its pack by `domain`, which picks the kit; there is no
default pack. A scope over several packs' documents, or several people's
or businesses' (chat/scope.py), is answered by the core's mixed kit
(chat/mixed.py), which runs each pack's tools on its own documents.
See docs/adr/0018-domain-packs.md and
docs/adr/0017-questions-on-a-patients-records.md.
"""

import hashlib
from pathlib import Path
from typing import Any, Protocol


class ChatKit(Protocol):
    prompt_file: Path
    refusal: str  # the fixed sentence for a question asking for advice
    advice_words: str  # what the retry message says may not be given
    # Whom a reply that failed by naming someone outside the scope named,
    # and what is read here, as the retry message says it.
    outside_words: str

    # The pack's short part of the mixed prompt (chat/mixed.py).
    mixed_section: Path
    # A tool's own name -> what it is said to do in a mixed scope, for the
    # tools whose own text speaks of one case only.
    mixed_descriptions: dict[str, str]

    def load_documents(
        self,
        conn,
        owner_id: str,
        org_id: str,
        document_ids: list[str],
        open_document_id: str | None,
        others: tuple[str, ...] = (),
    ):
        """
        The pack's scope over documents of the organisation the core picked
        (chat/scope.py). `others`: the organisation's other names the pack's
        names_another may look for.
        """

    def open_note(self, scope) -> str | None:
        """What the system prompt adds about the page the question is asked on."""

    def specs(self) -> list[dict]:
        """The tools as function specs, in a fixed order."""

    def call(self, scope, name: str, arguments: Any):
        """Check a call against its tool's schema and run it (chat.calls.Called)."""

    def repeated(self, name: str):
        """The answer to a call already made in this question."""

    def chips(self, answer: str, scope) -> list[dict]: ...

    def notes(self, answer: str, scope) -> list[str]:
        """Lines code adds beneath a checked answer (worked out by code)."""

    def asks_advice(self, question: str) -> bool: ...

    def names_another(self, text: str, scope) -> bool:
        """
        Whether `text` names someone whose records are out of the scope (for
        instance, another of the organisation's cases): a question
        that does is abstained before any model is asked, and a reply that
        does is never shown.
        """


def kit_of(scope) -> ChatKit:
    """The chat of the pack the scope names (every pack's scope has a domain),
    or the mixed kit bound to a mixed scope."""
    from chat.mixed import MIXED, MixedChat

    if scope.domain == MIXED:
        return MixedChat(scope)
    import domains

    return domains.get(scope.domain).chat


def prompt_text(kit: ChatKit) -> str:
    return kit.prompt_file.read_text(encoding="utf-8")


def prompt_hash(kit: ChatKit) -> str:
    return hashlib.sha256(prompt_text(kit).encode("utf-8")).hexdigest()
