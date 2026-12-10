"""
The medical pack's chat: questions about one patient's records. This is
the pack's face for the chat core (chat/kit.py); its modules are

    scope.py      the patient's documents in reach, and how many are left out
    tools.py      the tools the model is offered, scoped to the patient
    citations.py  chips built by code: the document, the review state
    trend.py      the line code adds when an answer cites one test twice
    advice.py     the rule that refuses a request for advice
    names.py      the rule against naming another patient

See docs/adr/0018-domain-packs.md and
docs/adr/0017-questions-on-a-patients-records.md.
"""

from pathlib import Path

import config

REFUSAL = (
    "I only report what the records say, and can't advise on diagnosis or treatment."
)


class MedicalChat:
    prompt_file = Path(config.RESOURCE_DIR) / "prompt" / "medical" / "chat_system.txt"
    # What a question over several people's or kinds of documents says
    # about this pack's (chat/mixed.py).
    mixed_section = (
        Path(config.RESOURCE_DIR) / "prompt" / "medical" / "chat_mixed_section.txt"
    )
    # The tools' own texts say "the patient's documents"; a mixed scope can
    # hold several patients'. The own texts stay as they are: they are in
    # the recorded chat's requests.
    mixed_descriptions = {
        "list_documents": (
            "List the medical documents here that can be read: each one's id, "
            "whose it is (entity), type, date, file name, review status, and "
            "whether it is the document the question is asked on."
        ),
        "find_values": (
            "Find one test's (or vital's) values across the medical documents "
            "here, oldest first: each value as printed, its unit, ranges and "
            "flag, whose document it is (entity), the document's type and date, "
            "the review status, the cited lines and its citation. Use it for "
            "questions about a trend or earlier values."
        ),
    }
    refusal = REFUSAL
    advice_words = "a diagnosis, an interpretation or advice on treatment"
    outside_words = (
        "a person other than this patient: only this patient's records are read here"
    )

    def load_documents(
        self, conn, owner_id, org_id, document_ids, open_document_id, others=()
    ):
        """The scope over picked documents of the organisation (chat/scope.py
        picked them); `others` are the names the other-patient rule looks for."""
        from domains.medical.chat.scope import scope_of
        from domains.medical.summary.build import load_inputs

        inputs = load_inputs(conn, org_id, by="documents", document_ids=document_ids)
        return scope_of(inputs, owner_id, open_document_id, tuple(others))

    def open_note(self, scope) -> str | None:
        doc = scope.open_document
        if scope.open_document_id is None:
            return None
        if doc is None:
            return (
                f"The question is asked on the page of document "
                f"{scope.open_document_id}, which can't be read yet. The "
                "patient's other documents can be."
            )
        return (
            f"The question is asked on the page of document {doc.document_id} "
            f"({doc.describe()}). The document tools read it when you leave out "
            "document_id; the patient's other documents can be read too."
        )

    def specs(self) -> list[dict]:
        from domains.medical.chat import tools

        return tools.specs()

    def call(self, scope, name, arguments):
        from domains.medical.chat import tools

        return tools.call(scope, name, arguments)

    def repeated(self, name):
        from domains.medical.chat import tools

        return tools.repeated(name)

    def chips(self, answer, scope) -> list[dict]:
        from domains.medical.chat import citations

        return citations.chips(answer, scope)

    def notes(self, answer, scope) -> list[str]:
        from domains.medical.chat import trend

        return trend.lines(answer, scope)

    def asks_advice(self, question) -> bool:
        from domains.medical.chat.advice import asks_advice

        return asks_advice(question)

    def names_another(self, text, scope) -> bool:
        from domains.medical.chat.names import names_another

        return names_another(text, scope.other_patients)


CHAT = MedicalChat()
