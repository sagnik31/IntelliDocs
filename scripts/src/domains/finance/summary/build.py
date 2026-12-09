"""
A folder's summary from its invoice records: the documents read from the
database, the facts computed, the overview written and checked, the page
built. The service's summary job (insights_service) runs this through the
pack's `summary` (domains/base.py's CaseSummary).
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import config
import psycopg
from pydantic import ValidationError
from domains.base import BuiltSummary
from domains.finance.record import InvoiceRecord
from domains.finance.review import reviewed_view
from domains.finance.summary.facts import Facts, SummaryInput, build_facts
from domains.finance.summary.overview import Overview, write_overview
from domains.finance.summary.page import summary_html, summary_print_html

OVERVIEW_PROMPT_FILE = (
    Path(config.RESOURCE_DIR) / "prompt" / "finance" / "summary_overview.txt"
)

# The parts of a record whose value a reviewer corrected (lax mode reads
# a line item and a header part alike).
_CORRECTED = 'lax $.*.provenance.status ? (@ == "clinician_corrected")'


# The documents' columns a summary's inputs are read by: the old model's
# case, or the new model's app-made folder.
_OWNER_COLUMNS = {"case_id": "case_id", "folder_id": "folder_id"}


class NoDocumentsError(ValueError):
    """The folder has no document with a finished record yet."""


@dataclass(frozen=True)
class Summary:
    html: str
    facts: Facts
    overview: Overview


def load_inputs(conn, case_id: str, *, by: str = "case_id") -> list[SummaryInput]:
    """
    Every live document of the case (by "case_id") or of the vendor's
    folder (by "folder_id"), with its processing status and
    record (if any), by the patient summary's rules: a deleted document is
    left out, and of a file uploaded again (the same SHA-256) one copy
    stands for it, a verified one first, then one that finished, then one
    holding a reviewer's correction, then the earliest.
    """
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT id, original_name, uploaded_at, status, record FROM (
                SELECT d.id::text AS id, d.original_name, d.uploaded_at,
                       i.status, r.record,
                       row_number() OVER (
                           PARTITION BY coalesce(d.sha256, d.id::text)
                           ORDER BY CASE i.status
                                        WHEN 'verified' THEN 0
                                        WHEN 'checks_passed' THEN 1
                                        WHEN 'needs_review' THEN 1
                                        ELSE 2
                                    END,
                                    coalesce(r.record @? %s, false) DESC,
                                    d.uploaded_at, d.id
                       ) AS copy
                FROM documents d
                LEFT JOIN insights i ON i.document_id = d.id
                LEFT JOIN document_records r ON r.document_id = d.id
                WHERE d.{_OWNER_COLUMNS[by]} = %s AND d.deleted_at IS NULL
            ) live
            WHERE copy = 1
            ORDER BY uploaded_at, id
            """,
            (_CORRECTED, case_id),
        )
        rows = cur.fetchall()
    return [
        SummaryInput(
            document_id=doc_id,
            name=name,
            uploaded_at=uploaded_at,
            status=status,
            # As a reviewer left it: corrected values in place.
            record=reviewed_view(InvoiceRecord.model_validate(record))
            if record is not None
            else None,
        )
        for doc_id, name, uploaded_at, status, record in rows
    ]


def build_summary(
    inputs: list[SummaryInput], *, now: datetime, prompt: str | None = None, chat=None
) -> Summary:
    facts = build_facts(inputs)
    if not facts.documents:
        raise NoDocumentsError(
            "No processed documents yet. Wait until at least one document is ready."
        )
    if prompt is None:
        prompt = OVERVIEW_PROMPT_FILE.read_text(encoding="utf-8")
    overview = write_overview(facts, prompt, chat=chat)
    return Summary(summary_html(facts, overview, generated_at=now), facts, overview)


class FolderSummary:
    """The finance pack's case summary, for the core's summary job."""

    prompt_file = OVERVIEW_PROMPT_FILE
    # Where the summaries are kept: one row per case (a folder).
    table = "case_summaries"
    key = "case_id"
    owners = "cases"
    label = "case summary"

    def identifiers(self, cur, owner_id: str) -> list[str]:
        return _case_summary_identifiers(cur, owner_id)

    def load_inputs(self, conn, owner_id: str) -> list[SummaryInput]:
        return load_inputs(conn, owner_id)

    def folder_identifiers(self, cur, folder_id: str) -> list[str]:
        return _case_summary_identifiers(cur, folder_id, _FOLDER_IDENTIFIERS)

    def load_folder_inputs(self, conn, folder_id: str) -> list[SummaryInput]:
        return load_inputs(conn, folder_id, by="folder_id")

    def build(self, inputs, *, now: datetime) -> BuiltSummary:
        result = build_summary(inputs, now=now)
        return BuiltSummary(
            html=result.html,
            overview=result.overview,
            documents=len(result.facts.documents),
            not_included=result.facts.not_included,
            awaiting=result.facts.awaiting,
        )

    def print_page(self, html: str, *, statuses, version, printed_at) -> str:
        return summary_print_html(
            html, statuses=statuses, version=version, printed_at=printed_at
        )


_CASE_IDENTIFIERS = """
SELECT c.domain, r.record, NULL, NULL FROM cases c
JOIN documents d ON d.case_id = c.id
JOIN document_records r ON r.document_id = d.id
WHERE c.id = %(c)s
"""


# The same for a vendor's folder: what its documents print, and the
# folder's own name and GSTIN (named "domain" null so the loop skips them
# as records and keeps them as names).
_FOLDER_IDENTIFIERS = """
SELECT NULL, NULL, f.name, f.gstin FROM folders f WHERE f.id = %(c)s
UNION ALL
SELECT 'finance', r.record, NULL, NULL FROM documents d
JOIN document_records r ON r.document_id = d.id
WHERE d.folder_id = %(c)s
"""


def _case_summary_identifiers(
    cur, case_id: str, sql: str = _CASE_IDENTIFIERS
) -> list[str]:
    """
    What a case summary's failure is masked with: the identifiers the
    case's pack finds printed in each of its records (a vendor's and a
    buyer's name, GSTIN and address). The case's own name is not read: this
    service's role may not read it, and no record prints it. Empty if the
    lookup fails.
    """
    try:
        cur.execute(sql, {"c": case_id})
        rows = cur.fetchall()
    except psycopg.Error:
        cur.connection.rollback()
        return []
    known: list[str] = []
    for domain, record, *own in rows:
        known += [v for v in own if v]
        if domain is None:
            continue
        try:
            import domains

            pack = domains.get(domain)
            known += [v for v in pack.holder_identifiers(pack.load_record(record)) if v]
        except (KeyError, ValidationError):
            continue
    return known


SUMMARY = FolderSummary()
