"""
Where the graph goes after each node: small pure functions of the state,
each returning the next node's name.

    open -> transcribe (one page per visit, until every page is done)
         -> route    -> classify       (a pack reads the document)
                     -> validate       (other, mixed, undecided: its pages only)
    classify -> parse                  (a type the pack parses)
             -> validate               (its other type: a record of its pages only)
    parse -> parse                     (one part per visit, until every part has a reply)
    parse / repair -> validate         (every part's reply fit: they are merged)
                   -> retry            (a part's didn't, or was cut off)
    validate -> retry                  (error findings: the parse may be wrong)
             -> render                 (no errors, or nothing left to try)
    render -> finish -> end

retry: a repair while the model in use has attempts left (MAX_PARSE_ATTEMPTS:
the first parse and two repairs); then the fallback model, once,
with the same budget, less the attempts it already answered in the primary's
place; then give up. Giving up keeps the best record validated (the
fewest error findings, the later on a tie: render puts it back when a
later repair made it worse); if there is none, validate builds a record
of the pages alone, and the document goes to review (signal LC-08).

Only error findings send a parse back (a value its source doesn't hold, a
dropped row, a misplaced part; each pack's checks say which): a flag is
about the document itself, which a re-parse can't change, so it goes to a
reviewer at once. See docs/adr/0002-two-model-steps.md and docs/adr/0004-deterministic-checks-decide-routing.md.
"""

import domains
from record.findings import Severity
from pipeline.state import GraphState

# The first parse plus up to two repairs, per model.
MAX_PARSE_ATTEMPTS = 3


def after_transcribe(state: GraphState) -> str:
    done = {p.page for p in state.get("transcriptions", [])}
    pending = [p for p in state.get("pages", []) if p.page not in done]
    return "transcribe" if pending else "route"


def after_route(state: GraphState) -> str:
    """A pack's document is classified; one no pack reads keeps its pages."""
    return "classify" if state["domain"] in domains.names() else "validate"


def after_classify(state: GraphState) -> str:
    parsed = state["doc_type"] in domains.of_state(state).parse_models
    return "parse" if parsed else "validate"


def after_parse(state: GraphState) -> str:
    """After parse or repair."""
    answered = {r.index for r in state.get("part_results", [])}
    if any(p.index not in answered for p in domains.of_state(state).plan_parts(
        state["transcriptions"], state["doc_type"]
    )):  # fmt: skip
        return "parse"
    if state.get("parse") is not None:
        return "validate"
    return retry(state)


def after_validate(state: GraphState) -> str:
    if state.get("record_parsed") and has_errors(state):
        return retry(state)
    return "render"


def has_errors(state: GraphState) -> bool:
    return any(f.severity is Severity.ERROR for f in state.get("findings", []))


def retry(state: GraphState) -> str:
    """The next try at a parse, or where to go when there is none left."""
    if state.get("parse_attempts", 0) < MAX_PARSE_ATTEMPTS:
        return "repair"
    if (
        state.get("model_role", "primary") == "primary"
        and state.get("fallback_attempts", 0) < MAX_PARSE_ATTEMPTS
    ):
        return "fallback"
    return "render" if state.get("record_parsed") else "validate"
