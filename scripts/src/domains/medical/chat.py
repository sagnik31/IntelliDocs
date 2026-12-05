"""
The medical pack's chat: questions about one patient's records. The tools,
scope, chips, trend lines and advice rule are the chat package's medical
modules (chat/scope.py, chat/tools.py, chat/citations.py, chat/trend.py,
chat/advice.py); this is the medical pack's face for the chat core
(chat/kit.py). See docs/adr/0018-domain-packs.md.
"""

from pathlib import Path

import config


class MedicalChat:
    prompt_file = Path(config.RESOURCE_DIR) / "prompt" / "medical" / "chat_system.txt"
    advice_words = "a diagnosis, an interpretation or advice on treatment"

    @property
    def refusal(self) -> str:
        from chat.check import REFUSAL

        return REFUSAL

    def load_scope(self, conn, owner_id, open_document_id):
        from chat.scope import load_scope

        return load_scope(conn, owner_id, open_document_id)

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
        from chat import tools

        return tools.specs()

    def call(self, scope, name, arguments):
        from chat import tools

        return tools.call(scope, name, arguments)

    def repeated(self, name):
        from chat import tools

        return tools.repeated(name)

    def chips(self, answer, scope) -> list[dict]:
        from chat import citations

        return citations.chips(answer, scope)

    def notes(self, answer, scope) -> list[str]:
        from chat import trend

        return trend.lines(answer, scope)

    def asks_advice(self, question) -> bool:
        from chat.advice import asks_advice

        return asks_advice(question)

    def names_another(self, text, scope) -> bool:
        from chat.names import names_another

        return names_another(text, scope.other_patients)


CHAT = MedicalChat()
