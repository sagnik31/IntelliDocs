"""
The finance pack's repair eval: the fixed re-parse and the tool repair on
the same faulted invoice parses (evals/finance_repair_cases.py), for each
model, as evals/repair.py measures them for the medical pack.

    python -m evals.repair --pack finance --live   [--model M ...]
                                                   [--variant fixed|tools|both]
                                                   [--subset core|extended|all]
                                                   [--cases id,id]
    python -m evals.repair --pack finance --replay [same options]

Each case starts where the graph would be after a parse with that fault:
the answer key's pages (with their text layers), the faulted parse in
parts (one per page, as the pack plans them), the folder's other invoices
for the duplicate check, and validate's error findings. Then the graph's
own repair and validate nodes run under its own routing, exactly as in
evals/repair.py, and the report has the same rows and verdict. An unsafe
error is a value the record ends with that the key prints otherwise, or a
value the key doesn't hold (evals/finance_score.py); a value dropped is
not one.

Its recordings and reports are the pack's own:
scripts/evals/finance/cassettes/repair/<variant>/<model>/<case>.json and
scripts/evals/finance/reports/<name>/. With no cassettes recorded yet,
--replay says so and exits 0. A live run of the core subset on both
models and both variants is a few dozen repairs of a few minutes each on
a CPU: ask before one. See docs/finance.md.
"""

import sys
from pathlib import Path

import psycopg

import settings
from dataset.invoices import DATASET_DIR
from domains.finance import parts
from domains.finance.record import InvoiceParse
from evals import finance_repair_cases, finance_run, repair
from evals.finance_faultcheck import Case, answer_key
from evals.finance_score import score_record
from pipeline.parts import PartResult
from pipeline.state import initial_state

PACK = "finance"
CASSETTE_DIR = DATASET_DIR.parent / "cassettes" / "repair"
UNSAFE = ("wrong", "extra")


def split_parse(parse: InvoiceParse, plan) -> list[InvoiceParse]:
    """
    A whole invoice's parse cut into the parse each page's part would give:
    every value and line item in the part whose page it cites. The pack's
    merge (domains/finance/parts.py) of the pieces is the parse again (a
    test checks it over the dataset).
    """
    pieces = []
    for part in plan:
        piece = parse.model_copy(deep=True)
        for holder in (piece.vendor, piece.buyer, piece.details, piece.totals):
            for name in type(holder).model_fields:
                value = getattr(holder, name)
                if value is not None and value.citation.page != part.page:
                    setattr(holder, name, None)
        piece.line_items = [i for i in piece.line_items if i.citation.page == part.page]
        pieces.append(piece)
    return pieces


def seeded_state(document_id: str, case: Case) -> dict:
    """The state after a parse that carries the case's fault, before validate."""
    plan = parts.plan(case.pages)
    pieces = split_parse(case.parse, plan)
    state = initial_state(
        document_id, uploaded_by=repair.UPLOADED_BY, domain=PACK, case_peers=case.peers
    )
    state.update(
        doc_type=case.doc_type,
        transcriptions=list(case.pages),
        part_results=[
            PartResult(
                index=p.index,
                reply=piece.model_dump_json(),
                parse=piece,
                model_role="primary",
            )  # fmt: skip
            for p, piece in zip(plan, pieces)
        ],
        parse=case.parse,
        parse_error=None,
        parse_attempts=1,
        parse_model_role="primary",
    )
    return state


def repair_case(rc, case, document_id: str, model: str, variant: str):
    key = answer_key(rc.doc_id)

    def unsafe(record) -> int:
        return sum(e.kind in UNSAFE for e in score_record(record, key).errors)

    return repair.repair_case(rc, case, document_id, model, variant,
                              seeded=seeded_state, unsafe=unsafe)  # fmt: skip


def insert(user_id: str, doc_id: str) -> str:
    with psycopg.connect(settings.database_url(), autocommit=True) as conn:
        return finance_run.insert_document(conn, user_id, doc_id)


def runner() -> repair.Runner:
    return repair.Runner(
        kind="finance-repair",
        pack=PACK,
        history_dir=finance_run.HISTORY_DIR,
        reports_dir=finance_run.REPORTS_DIR,
        case_parse=finance_repair_cases.case_parse,
        insert=insert,
        repair=repair_case,
    )


def main(argv: list[str] | None = None) -> int:
    parser = repair.parser_for("python -m evals.repair --pack finance",
                               finance_repair_cases.SUBSETS, CASSETTE_DIR)  # fmt: skip
    args = parser.parse_args(argv)
    cases = repair.select(args.subset, args.cases, finance_repair_cases)
    root: Path = args.cassettes
    if args.replay and not (root.exists() and any(root.rglob("*.json"))):
        print(
            "finance repair: no cassettes yet. Its cases have not been repaired "
            f"by a model ({root}); a live run records the replies."
        )
        return 0
    return repair.execute(args, cases, runner())


if __name__ == "__main__":
    sys.exit(main())
