"""
The pipeline's nodes. Each takes the graph state and returns only the keys
it changes, and each is wrapped in `traced`, so every call is a step of
the current run. See docs/adr/0006-durable-traceable-runs.md.

    open        count the pages and describe each page image
    transcribe  one page per call: the vision model's numbered lines, with
                the PDF's own text for that page when it has one; a page
                this document's earlier run read with the same model and
                prompt (same image hash) is used again, with no model call;
                a page cut off by the output cap is read once more in two
                overlapping halves (pipeline/reread.py)
    route       which domain's pack reads the document (pipeline/route.py),
                or the domain its case already names, as a person's
                decision; written to the decision trail
    classify    the document type among the case's pack's types: the
                model's label checked against the pack's keyword rule
    parse       the type's schema filled in from the transcription
    repair      the parse again, told what was wrong with its last reply
    fallback    switch to the fallback model once the primary's tries are used
    validate    the record built by code, and the validators' findings
    render      the document view, built by code from the record
    finish      the low-confidence signals, the record saved, the end state

What each step stores as its input is only what that node reads, with one
exception: the transcription is stored once, as the output of its
transcribe step, and later steps store the page numbers they read.

The order: transcribe comes before classify, so the classifier and its
keyword check read text, and a document of type other still gets its
pages transcribed for the person who reviews it.

Routing between the nodes is the graph's (pipeline/routing.py and
pipeline/graph.py), not theirs. A node raises only for what no retry can
fix (an unreadable file, no model answering); a parse reply that doesn't
fit its schema fails the step without raising, and the graph decides what
comes next.

Everything domain-specific (the types and the classify rule, the prompts,
the parse schemas, the record, the validators, the signals that are
domain rules, the page) the nodes ask the document's domain pack for,
resolved from its case. See docs/adr/0018-domain-packs.md.
"""

import hashlib
import json
import time
from datetime import date

from pydantic import ValidationError

import psycopg

import domains
import llm
import model_health
from observability import add_identifiers, current_step, stamp, traced
from observability.decisions import Decision, Evidence
from observability.tracing import prompt_hash
from observability.jsonable import jsonable
from pipeline import pages as page_files
from pipeline import filing, parts, reread, route, signals, store, tool_repair
from pipeline.prompts import (
    END_MARKER,
    MAX_TOKENS_PER_PAGE,
    prompt,
    transcription_messages,
)
from pipeline.end_state import end_state
from pipeline.parts import ParsePart, PartResult
from pipeline.state import GraphState, KeptParse
from record.pages import PageTranscription
from tools import ToolSource
from record.findings import Severity

CLASSIFY_MAX_TOKENS = 64
# Characters of transcription the classifier reads: the first page or two
# is plenty to tell the type, and keeps the call short.
CLASSIFY_CHARS = 6000
PARSE_MAX_TOKENS = 8192
# Why a step failed when every model's reply hit its token cap.
CAPPED = "every model's reply hit the token cap"

# The date validator 7 compares against; a function so tests can fix it.
today = date.today


def _page_numbers(state: GraphState) -> list[int]:
    return [p.page for p in state.get("transcriptions", [])]


def expected_identifiers(state) -> list:
    """Who the document should be for, as its case's pack names them."""
    return domains.of_state(state).expected_identifiers(state)


def printed_identifiers(holder, state) -> list:
    """Who a record or a parse names, as the state's pack reads it."""
    pack = domains.of_state(state)
    return pack.holder_identifiers(holder)


def state_identifiers(state) -> list:
    """
    Every identifier a graph state holds: the expected case, and who the
    record or any part parsed so far names. A run resumed from a
    checkpoint notes these first, so what it stores from then on is
    masked as in the run it continues.
    """
    found = expected_identifiers(state)
    found += printed_identifiers(state.get("record"), state)
    found += printed_identifiers(state.get("parse"), state)
    for part in state.get("part_results") or []:
        found += printed_identifiers(part.parse, state)
    return found


def _note_expected_patient(state: GraphState) -> None:
    """
    Who the document should be for, noted on the run so stored findings
    and errors mask it (observability.redact).
    """
    add_identifiers(*expected_identifiers(state))


def _note_printed_patient(state: GraphState, parsed) -> None:
    """Who the parse read, noted like the expected one."""
    add_identifiers(*printed_identifiers(parsed, state))


def _step():
    step = current_step()
    assert step is not None, "a node runs inside its traced step"
    return step


# -------------------------------------------------------------------
# open
# -------------------------------------------------------------------
@traced("open", input_of=lambda s: {"document_id": s["document_id"]})
def open_document(state: GraphState) -> dict:
    _note_expected_patient(state)
    path = state["file_path"]
    n = page_files.page_count(path)
    images = [
        page_files.describe(i, page_files.page_png(path, i)) for i in range(1, n + 1)
    ]
    return {"pages_in_file": n, "pages": images}


# -------------------------------------------------------------------
# transcribe
# -------------------------------------------------------------------
def next_page(state: GraphState) -> int | None:
    """The first page not transcribed yet, or None when all are."""
    done = set(_page_numbers(state))
    return next((p.page for p in state.get("pages", []) if p.page not in done), None)


def _transcribe_input(state: GraphState) -> dict:
    n = next_page(state)
    return {"page": n, "image": state["pages"][n - 1] if n else None}


def lines_of(reply: str) -> list[str]:
    """The model's Markdown as numbered lines: one per line, blank ones kept."""
    return reply.split("\n") if reply.strip() else []


def _earlier_transcription(state: GraphState, n: int, step):
    """An earlier run's lines for page n, or None (also when the lookup fails)."""
    try:
        return store.earlier_transcription(
            state["document_id"],
            image_sha256=state["pages"][n - 1].sha256,
            prompt_hash=step.prompt_hash,
            model=llm.PRIMARY_MODEL,
            run_id=step.run.id,
            request=llm.request_of(MAX_TOKENS_PER_PAGE, stop_marker=END_MARKER),
            digest=llm.model_digest(llm.PRIMARY_MODEL),
        )
    except psycopg.Error:
        return None  # the page is read again


@traced("transcribe", page=next_page, input_of=_transcribe_input)
def transcribe(state: GraphState) -> dict:
    n = next_page(state)
    if n is None:
        raise ValueError("every page is already transcribed")
    path = state["file_path"]
    image = page_files.page_png(path, n)
    if page_files.describe(n, image) != state["pages"][n - 1]:
        raise page_files.DocumentFileError(f"page {n} changed since it was counted")

    step = _step()
    step.set_prompt("extract_page", prompt("extract_page"))
    text_layer = page_files.text_layer(path, n)
    earlier = _earlier_transcription(state, n, step)
    if earlier is not None:
        # The same pixels, read by the same model with the same prompt in
        # an earlier run: its lines are used again, with no model call.
        step_id, lines = earlier
        step.reuse(step_id, model=llm.PRIMARY_MODEL, role="primary")
        page = PageTranscription(page=n, lines=lines, text_layer=text_layer)
        step.set_output({"transcriptions": [page], "reused_from_step": step_id})
        return {"transcriptions": [page], **_marker_page(state, n, text_layer)}
    calls_before = len(step.model_call_list())
    note = None
    try:
        lines = lines_of(_read_page(image))
    except llm.OutputCappedError:
        lines, note = _reread_in_halves(image)
        if lines is None:
            step.fail(f"{CAPPED}; read again in halves: {note['reason']}")
    if lines is None:
        # The page is longer than a call can hold, even in halves (or the
        # halves didn't join). It stays in the record with no lines, so
        # its content can't be cited, and the document goes to review
        # (signal LC-02) rather than failing outright.
        page = PageTranscription(page=n, lines=[], text_layer=text_layer)
        out = {
            "transcriptions": [page],
            "capped_pages": [*state.get("capped_pages", []), n],
        }
    else:
        page = PageTranscription(page=n, lines=lines, text_layer=text_layer)
        out = {"transcriptions": [page]}
    in_reply = _marker_in_reply(step, calls_before)
    if note is not None or in_reply:  # the step's output says what happened
        output = {"transcriptions": [page]}
        if note is not None:
            output["reread"] = note
        if in_reply:  # such a reading is never reused (pipeline.store)
            output[MARKER_IN_REPLY] = True
        step.set_output(output)
    return {
        **out,
        **_truncated_page(state, step, calls_before, n),
        **_marker_page(state, n, text_layer, in_reply),
    }


def _read_page(image: bytes) -> str:
    """One transcription call on a page image (or part of one)."""
    return llm.chat(
        transcription_messages(image, prompt("extract_page")),
        max_tokens=MAX_TOKENS_PER_PAGE,
        stop_marker=END_MARKER,
    )


def _reread_in_halves(image: bytes) -> tuple[list[str] | None, dict]:
    """
    The lines of a page whose reading hit the output cap, read again as
    two overlapping halves and joined (None when a half is capped too or
    the halves don't join), and a note of what happened for the step's
    output. Every call is recorded on the step as usual.
    """
    halves = []
    for top, bottom in reread.HALVES:
        try:
            halves.append(
                lines_of(_read_page(page_files.crop_band(image, top, bottom)))
            )
        except llm.OutputCappedError:
            return None, _note(
                "not joined", halves, reason="a half hit the token cap too"
            )
    joined = reread.join_halves(*halves)
    if joined is None:
        return None, _note("not joined", halves,
                           reason="the halves share no single run of lines")  # fmt: skip
    lines, overlap = joined
    return lines, _note("joined", halves, overlap_lines=overlap)


def _note(outcome: str, halves: list[list[str]], **more) -> dict:
    return {"outcome": outcome, "half_lines": [len(h) for h in halves], **more}


# The step output key of a transcription whose reply went on after the end
# marker (pipeline.store never reuses such a reading).
MARKER_IN_REPLY = "stop_marker_in_reply"


def _marker_in_reply(step, calls_before: int) -> bool:
    """Whether a call of this step printed the end marker before its end."""
    return any(c.after_stop_chars for c in step.model_call_list()[calls_before:])


def _marker_page(
    state: GraphState, n: int, text_layer: str | None, in_reply: bool = False
) -> dict:
    """
    The page added to marker_pages (LC-21) when its reading may have stopped
    at a printed end marker. The marker is how a reading ends (Ollama stops
    there), so a page that prints it, through its text layer or as text the
    model went on to read after it, is read short without any error.
    """
    if not in_reply and END_MARKER not in (text_layer or ""):
        return {}
    return {"marker_pages": [*state.get("marker_pages", []), n]}


def _truncated_page(state: GraphState, step, calls_before: int, n: int) -> dict:
    """The page added to truncated_pages when its call's prompt may have been cut."""
    if not _truncated(step, calls_before):
        return {}
    return {"truncated_pages": [*state.get("truncated_pages", []), n]}


# -------------------------------------------------------------------
# route
# -------------------------------------------------------------------
def _route_input(state: GraphState) -> dict:
    return {"pages": _page_numbers(state), "domain": state.get("domain")}


def _given(state: GraphState, found: route.RouteDecision) -> route.Routed:
    """
    A domain the state already names (its case's, or one a person chose,
    `other` too):
    a person's decision, with what the rules would have said, which costs
    nothing to work out.
    """
    return route.Routed(
        outcome=state["domain"],
        decided_by="user",
        evidence=Evidence(
            source=state.get("domain_source", "owner"),
            rules_outcome=found.outcome,
            rules=found.evidence.rules,
            scores=found.evidence.scores,
            pages=found.evidence.pages,
        ),
    )


def _cascade(found: route.RouteDecision) -> route.Routed:
    """
    The cascade's decision as the trail records it. One left `undecided`
    or found `mixed` was still decided by a step: by the embedding model
    when its evidence names one (below its margin), else by the rules.
    """
    by = found.decided_by
    if by is None:
        by = route.MODEL if found.evidence.model is not None else route.RULE
    return route.Routed(outcome=found.outcome, decided_by=by, evidence=found.evidence)


@traced("route", input_of=_route_input)
def route_document(state: GraphState) -> dict:
    """
    The document's domain: the one its state names, or the cascade's
    (rules, then the embedding model, then a person). The decision is
    written to the trail in this step, under the run's claim, and the run
    takes the pack that reads the document. No document fails here. See
    docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    step = _step()
    read = route.input_of(state["transcriptions"])
    given = state.get("domain")
    if given != route.UNDECIDED:
        routed = _given(state, route.decide(read))
    else:
        routed = _cascade(route.decide(read, embed=route.embedder()))
    decision = Decision(
        document_id=state["document_id"],
        kind="route",
        outcome=routed.outcome,
        decided_by=routed.decided_by,
        evidence=routed.evidence,
        run_id=step.run.id,
        step_id=step.id,
    )
    domain = route.state_domain(routed.outcome)
    # The decision and, for a document uploaded to no case, its domain are
    # written together under the run's claim.
    stored = None if domain == route.UNDECIDED else domain
    decision_id = store.record_route(step.run, decision, stored)
    summary = {"decision_id": decision_id, **decision.summary()}
    pack = domains.get(domain)
    if domain != given:
        step.run.set_pack(pack.name, pack.version)
    step.set_output({**summary, "domain": domain})
    out = {"route": routed, "domain": domain}
    by_domain = state.get("peers_by_domain") or {}
    if domain in by_domain:
        out["case_peers"] = by_domain[domain]
    if domain not in domains.names():
        # Nothing to classify: the pages are kept as they are.
        out["doc_type"] = pack.other_type
    return out


# -------------------------------------------------------------------
# classify
# -------------------------------------------------------------------
def plain_text(transcriptions: list[PageTranscription]) -> str:
    return "\n\n".join("\n".join(p.lines) for p in transcriptions)


@traced("classify", input_of=lambda s: {"pages": _page_numbers(s)})
def classify(state: GraphState) -> dict:
    pack = domains.of_state(state)
    text = plain_text(state["transcriptions"])
    keywords = pack.keyword_check(text)

    step = _step()
    name = pack.classify_prompt
    step.set_prompt(name, prompt(name))
    label, model_error = None, None
    try:
        reply = llm.chat(
            [
                {"role": "system", "content": prompt(name)},
                {"role": "user", "content": text[:CLASSIFY_CHARS]},
            ],
            max_tokens=CLASSIFY_MAX_TOKENS,
            format=pack.classifier_schema(),
        )
        label = pack.classifier_label(reply)
    except (ValidationError, llm.ModelOutputError) as e:
        # The keyword check stands in; an unusable label is not a failure.
        model_error = type(e).__name__

    decision = pack.decide(label, keywords.type)
    step.set_output(
        {
            "doc_type": decision.type,
            "rule": decision.rule,
            "model_label": label,
            "model_error": model_error,
            "keyword_type": keywords.type,
            **keywords.step_output(),
        }
    )
    return {
        "doc_type": decision.type,
        "classify_disagree": pack.disagree(label, keywords.type),
    }


# -------------------------------------------------------------------
# parse
# -------------------------------------------------------------------
def parse_parts(state: GraphState) -> list[ParsePart]:
    """The parts the document is parsed in (planned in code from its pages)."""
    pack = domains.of_state(state)
    return pack.plan_parts(state["transcriptions"], state["doc_type"])


def next_part(state: GraphState) -> ParsePart | None:
    """The first part without a reply in this round, or None when all have one."""
    done = {r.index for r in state.get("part_results", [])}
    return next((p for p in parse_parts(state) if p.index not in done), None)


def _round(state: GraphState) -> int:
    """The parse attempt a parse step belongs to: a new one at the first part."""
    attempts = state.get("parse_attempts", 0)
    return attempts if state.get("part_results") else attempts + 1


def _parse_input(state: GraphState) -> dict:
    part = next_part(state)
    return {
        "doc_type": state.get("doc_type"),
        "model_role": state.get("model_role", "primary"),
        "attempt": _round(state),
        "pages": _page_numbers(state),
        "part": part.model_dump(mode="json") if part else None,
        "parts": len(parse_parts(state)),
    }


def _store_answered(state, answered: list[PartResult], out: dict, **extra) -> None:
    """
    What a parse or repair step stores as its output: the replies of the
    parts it answered (not the earlier parts' again), and whether the
    parts were merged. A refused part fails the step, without raising.
    """
    step = _step()
    step.set_output({
        "part_results": [
            r.model_dump(mode="json", exclude={"provenance"}) for r in answered
        ],
        "merged": out.get("parse") is not None if "parse_error" in out else None,
        **extra,
    })  # fmt: skip
    errors = [_stored_error(state, r) for r in answered if r.parse is None and r.error]
    if errors:
        step.fail("\n".join(errors))


def _stored_error(state, result: PartResult) -> str:
    """A refused part's error for its step, without the keys the model made up."""
    model = domains.of_state(state).parse_models[state["doc_type"]]
    try:
        model.model_validate_json(result.reply or "")
    except ValidationError as e:
        if result.reply:
            return schema_errors(e, keys=False)
    return result.error or ""


def schema_errors(error: ValidationError, *, keys: bool = True) -> str:
    """
    Where and why a reply broke the schema, one line each: for the repair
    prompt, or (keys=False) for the step's stored error, where a key off the
    schema isn't named, since the model may have written anything as a key.
    """
    lines = []
    for e in error.errors(include_url=False, include_input=False):
        loc = e["loc"]
        if not keys and e["type"] == "extra_forbidden":
            loc = (*loc[:-1], "(unknown key)")
        where = ".".join(str(part) for part in loc) or "(the reply)"
        lines.append(f"{where}: {e['msg']}")
    return "\n".join(lines)


def _part_call(state: GraphState, part: ParsePart, messages: list[dict]) -> PartResult:
    """
    One parse call for one part with the model in use, the reply checked
    against the type's model. A reply that is cut off, not JSON or off the
    schema is a refused part (its error says why), not an exception; no
    model answering raises.
    """
    step = _step()
    doc_type = state["doc_type"]
    pack = domains.of_state(state)
    calls_before = len(step.model_call_list())
    try:
        reply = llm.chat(
            messages,
            max_tokens=PARSE_MAX_TOKENS,
            format=pack.parse_output_schema(doc_type),
            model_role=state.get("model_role", "primary"),
        )
    except llm.OutputCappedError:
        # A cut-off reply is a part that failed, like one off the schema.
        model_health.quality_failure(step.model, step.model_role, "capped")
        return PartResult(
            index=part.index, error=CAPPED, model_role=step.model_role,
            truncated=_truncated(step, calls_before),
        )  # fmt: skip
    try:
        parsed = pack.parse_models[doc_type].model_validate_json(reply)
    except ValidationError as e:
        model_health.quality_failure(step.model, step.model_role, "off_schema")
        return PartResult(
            index=part.index, reply=reply, error=schema_errors(e),
            model_role=step.model_role, truncated=_truncated(step, calls_before),
        )  # fmt: skip
    return _fitted(state, part, reply, parsed, calls_before)


def _fitted(
    state: GraphState, part: ParsePart, reply: str, parsed, calls_before: int
) -> PartResult:
    """A part whose reply fit its schema."""
    step = _step()
    _note_printed_patient(state, parsed)
    return PartResult(
        index=part.index,
        reply=reply,
        parse=parsed,
        # What produced this part's parse, for its items in the record.
        provenance=step.provenance(),
        model_role=step.model_role,
        truncated=_truncated(step, calls_before),
    )


def _fits(state: GraphState, part: ParsePart, text: str, calls_before: int):
    """The part's result when `text` is a reply that fits its schema, else None."""
    try:
        model = domains.of_state(state).parse_models[state["doc_type"]]
        parsed = model.model_validate_json(text)
    except ValidationError:
        return None
    return _fitted(state, part, text, parsed, calls_before)


def _truncated(step, calls_before: int) -> bool:
    """Whether a call since `calls_before` may have had its prompt cut."""
    return any(c.prompt_truncated for c in step.model_call_list()[calls_before:])


def _combined(state: GraphState, results: list[PartResult]) -> dict:
    """
    The state once every part has a reply: the merged parse when all fit,
    else no parse and why the refused parts were refused. A failed round
    leaves the last merged parse's provenance in place, since the record
    validate keeps is built from that parse.
    """
    plan = {p.index: p for p in parse_parts(state)}
    refused = [r for r in results if r.parse is None]
    if refused:
        # With several parts, each line says which part it is about.
        where = (
            (lambda r: f"{_where(plan[r.index])}: ")
            if len(plan) > 1
            else (lambda r: "")
        )
        return {
            "parse": None,
            "parse_error": "\n".join(
                f"{where(r)}{line}"
                for r in refused
                for line in (r.error or "").splitlines()
                if line.strip()
            ),
        }
    pack = domains.of_state(state)
    roles = {r.model_role for r in results}
    parses = [r.parse for r in results]
    return {
        "parse": pack.merge_parts(parses),
        "parse_conflicts": pack.kept_conflicts(
            state.get("parse_conflicts", []), parses
        ),
        "parse_error": None,
        "parse_provenance": results[0].provenance,
        "part_provenance": [r.provenance for r in results],
        "parse_model_role": "fallback" if "fallback" in roles else "primary",
        "parse_truncated": any(r.truncated for r in results),
    }


def _stood_in(state: GraphState, answered: list[PartResult]) -> dict:
    """
    An attempt of the primary's round that the fallback model answered alone
    (the primary was down, or capped) counts toward the fallback's budget.
    """
    if state.get("model_role", "primary") != "primary" or not answered:
        return {}
    if any(r.model_role != "fallback" for r in answered):
        return {}
    return {"fallback_attempts": state.get("fallback_attempts", 0) + 1}


def _where(part: ParsePart) -> str:
    return f"page {part.page} lines {part.first_line}-{part.last_line}"


def _parse_prompt(state: GraphState) -> str:
    doc_type = state["doc_type"]
    pack = domains.of_state(state)
    if doc_type not in pack.parse_models:
        raise ValueError(f"documents of type {doc_type.value} are not parsed")
    return pack.parse_prompts[doc_type]


def _part_messages(state: GraphState, name: str, part: ParsePart) -> list[dict]:
    return [
        {"role": "system", "content": prompt(name)},
        {"role": "user", "content": parts.part_text(state["transcriptions"], part)},
    ]


@traced(
    "parse",
    page=lambda s: (part := next_part(s)) and part.page,
    attempt=_round,
    input_of=_parse_input,
)
def parse(state: GraphState) -> dict:
    """
    One part of the document parsed (one part per visit, so a run that
    stops resumes at the next part). The last part of a round merges the
    parts' parses.
    """
    part = next_part(state)
    if part is None:
        raise ValueError("every part is already parsed")
    name = _parse_prompt(state)
    _step().set_prompt(name, prompt(name))
    result = _part_call(state, part, _part_messages(state, name, part))
    results = [*state.get("part_results", []), result]
    out = {"part_results": results, "parse_attempts": _round(state)}
    if part.index == 0:
        out["parse"] = None  # a new round: no merged parse until it ends
    if len(results) == len(parse_parts(state)):
        out.update(_combined(state, results), **_stood_in(state, results))
    _store_answered(state, [result], out)
    return out


# -------------------------------------------------------------------
# repair
# -------------------------------------------------------------------
def _finding_line(f) -> str:
    where = [f.item_id, f.field]
    if f.page is not None:
        where.append(f"page {f.page}")
    if f.lines:
        where.append("line " + ", ".join(map(str, f.lines)))
    return f"- {' '.join(w for w in where if w)}: {f.message}"


def _parts_of_finding(f, plan: list[ParsePart]) -> list[ParsePart]:
    """The parts a finding is about: the one holding its line, else its page's, else all."""
    held = [
        p
        for p in plan
        if f.page is not None and any(p.holds(f.page, n) for n in f.lines)
    ]
    on_page = [p for p in plan if p.page == f.page]
    return held or on_page or plan


def part_problems(state: GraphState) -> dict[int, list[str]]:
    """
    What was wrong with each part's last reply, one line each, for the
    repair prompt: why it was refused, or else the validators' error
    findings on its lines (flags and info are not the parse's to fix).
    Parts with nothing wrong are left out.
    """
    found: dict[int, list[str]] = {}
    if state.get("parse") is None:
        for r in state.get("part_results", []):
            if r.parse is None:
                found[r.index] = [
                    f"- {line}" for line in (r.error or "").splitlines() if line.strip()
                ]
        return found
    plan = parse_parts(state)
    for f in state.get("findings", []):
        if f.severity is not Severity.ERROR:
            continue
        for part in _parts_of_finding(f, plan):
            found.setdefault(part.index, []).append(_finding_line(f))
    return found


PROBLEMS_OPEN, PROBLEMS_CLOSE = "<problems>", "</problems>"


def repair_prompt(name: str, way: str, repair: str = "repair_parse") -> tuple[str, str]:
    """
    The repair step's prompt name and the text it stores and hashes: the
    parse prompt `name`, the repair instructions (the pack's prompt
    `repair`), and with tools (`way`
    "tools") the notes on reading and on the final reply. Replay rebuilds
    the same text to tell whether the prompt files changed since.
    """
    text = prompt(name) + prompt(repair)
    if way == "tools":
        return (
            f"{name}+{repair}+tools",
            text + tool_repair.READING_NOTE + tool_repair.FINAL_NOTE,
        )
    return f"{name}+{repair}", text


def repair_request(instructions: str, lines: list[str]) -> str:
    """
    The repair's user message: its instructions, then the problem lines
    fenced, since they quote the document and quoted text is data, never
    an instruction (repair_parse says so). Instructions stored before the
    fence existed get the lines bare, so an old repair replays as it ran.
    """
    body = "\n".join(lines)
    if PROBLEMS_OPEN not in instructions:
        return instructions + body
    return f"{instructions}{PROBLEMS_OPEN}\n{body}\n{PROBLEMS_CLOSE}"


def problems(state: GraphState) -> list[str]:
    """Every part's problems, in part order."""
    found = part_problems(state)
    return [line for index in sorted(found) for line in found[index]]


def _previous_reply(previous: PartResult | None) -> str | None:
    """The reply a repair puts back in the conversation for a part."""
    if previous is None:
        return None
    if previous.reply is None and previous.parse is not None:
        return previous.parse.model_dump_json()
    return previous.reply or None


def _repair_input(state: GraphState) -> dict:
    found = part_problems(state)
    given = {
        "doc_type": state.get("doc_type"),
        "model_role": state.get("model_role", "primary"),
        "attempt": state.get("parse_attempts", 0) + 1,
        "pages": _page_numbers(state),
        "parts": sorted(found),
        "problems": sum(len(v) for v in found.values()),
    }
    if not found or state.get("doc_type") not in domains.of_state(state).parse_models:
        return given
    # What pipeline.replay needs to rebuild each part's conversation: the
    # part, the problem lines sent to the model, and a reference to the
    # previous reply (stored in full by the step that produced it). The
    # system prompt's hash finds its text in the prompts table, where the
    # parse steps put it.
    plan = {p.index: p for p in parse_parts(state)}
    by_index = {r.index: r for r in state.get("part_results", [])}
    given["system_prompt_hash"] = prompt_hash(prompt(_parse_prompt(state)))
    given["repairs"] = [
        {
            "index": i,
            "part": plan[i].model_dump(mode="json"),
            "problems": found[i],
            "previous": content_ref(_previous_reply(by_index.get(i))),
        }
        for i in sorted(found)
        if i in plan
    ]
    return given


@traced("repair", input_of=_repair_input)
def repair(state: GraphState) -> dict:
    """
    The parts with problems parsed again, each with its previous reply and
    what was wrong with it in the conversation, so the model corrects its
    own reply rather than starting over. Parts without problems keep their
    parse. The validators judge the merged result like any parse.

    With INTELLIDOCS_REPAIR=tools the model may first read the document with
    read-only tools, within a budget of turns (pipeline/tool_repair.py);
    the fixed re-parse is the default.
    """
    name = _parse_prompt(state)
    found = part_problems(state)
    if not found:
        raise ValueError("there is nothing to repair")
    way = tool_repair.variant()
    repair_name = domains.of_state(state).repair_prompt
    instructions = prompt(repair_name)
    step = _step()
    step.set_prompt(*repair_prompt(name, way, repair_name))
    plan = {p.index: p for p in parse_parts(state)}
    by_index = {r.index: r for r in state.get("part_results", [])}
    attempt = state.get("parse_attempts", 0) + 1
    role = state.get("model_role", "primary")
    source = ToolSource(
        pages=tuple(state["transcriptions"]), record=state.get("record")
    )
    answered, log = [], []
    for index in sorted(found):
        part = plan[index]
        previous = by_index.get(index)
        messages = _part_messages(state, name, part)
        reply = _previous_reply(previous)
        if reply:
            messages.append({"role": "assistant", "content": reply})
        messages.append(
            {"role": "user", "content": repair_request(instructions, found[index])}
        )
        calls_before = len(step.model_call_list())
        started = time.monotonic()
        record = tool_repair.RepairRecord(
            attempt=attempt, part=index, model_role=role, variant=way, turns=0
        )
        if way == "tools":
            result = tool_repair.read_then_fix(
                messages,
                source=source,
                model_role=role,
                max_tokens=PARSE_MAX_TOKENS,
                budget=tool_repair.turn_budget(),
                record=record,
                try_fix=lambda text, part=part, n=calls_before: _fits(
                    state, part, text, n
                ),
                final_call=lambda m, part=part: _part_call(state, part, m),
            )
        else:
            result = _part_call(state, part, messages)
            record.turns = 1
        _measure(record, step.model_call_list()[calls_before:], started)
        by_index[index] = result
        answered.append(result)
        log.append(record)
    results = [by_index[i] for i in sorted(by_index)]
    out = {
        "part_results": results,
        "parse_attempts": attempt,
        "repairs": state.get("repairs", 0) + 1,
        "repair_log": [*state.get("repair_log", []), *log],
        **_combined(state, results),
        **_stood_in(state, answered),
    }
    _store_answered(
        state,
        answered,
        out,
        repair=[r.model_dump(mode="json") for r in log],
    )
    return out


def _measure(record, calls: list, started: float) -> None:
    """A part repair's model calls, tokens and seconds, from the step's calls."""
    record.model_calls = len(calls)
    record.prompt_tokens = sum(c.prompt_tokens or 0 for c in calls)
    record.completion_tokens = sum(c.completion_tokens or 0 for c in calls)
    record.seconds = round(time.monotonic() - started, 3)


# -------------------------------------------------------------------
# fallback
# -------------------------------------------------------------------
@traced("fallback", input_of=lambda s: {"attempts": s.get("parse_attempts", 0)})
def use_fallback(state: GraphState) -> dict:
    """
    The primary model's attempts are used up: parse every part again from
    the start with the fallback model, with a budget of its own, less the
    attempts it already answered in the primary's place.
    """
    return {
        "model_role": "fallback",
        "parse_attempts": state.get("fallback_attempts", 0),
        "part_results": [],
    }


# -------------------------------------------------------------------
# validate
# -------------------------------------------------------------------
def content_ref(value) -> dict | None:
    """
    What a step stores in place of content another store already holds:
    its SHA-256 and size. See docs/adr/0008-patient-data-protection.md.
    """
    if value is None:
        return None
    text = (
        value
        if isinstance(value, str)
        else json.dumps(jsonable(value), sort_keys=True, ensure_ascii=False)
    )
    data = text.encode("utf-8")
    return {"sha256": hashlib.sha256(data).hexdigest(), "chars": len(text)}


def _validate_input(state: GraphState) -> dict:
    # The parse is in the parse steps' replies, the patient in the account:
    # references only.
    return {
        "doc_type": state.get("doc_type"),
        "parse": content_ref(state.get("parse")),
        "expected_patient": state.get("expected_patient") is not None,
        "pages": _page_numbers(state),
    }


def _validate_output(result: dict) -> dict:
    # The record is in document_records, the findings in their own column.
    record = result["record"]
    return {
        "record": content_ref(record.model_dump(mode="json", exclude={"pages"})),
        "items": sum(1 for _ in record.items()),
    }


@traced("validate", input_of=_validate_input, output_of=_validate_output)
def validate(state: GraphState) -> dict:
    doc_type = state["doc_type"]
    pack = domains.of_state(state)
    parsed_type = doc_type in pack.parse_models
    parse_result = state.get("parse") if parsed_type else None
    gave_up = parse_result is None and state.get("parse_error") is not None
    if parsed_type and parse_result is None and not gave_up:
        raise ValueError("there is no parse to validate")
    # A parsed type without a parse is one whose every attempt failed: its
    # record holds the pages alone, for review (signal LC-08).
    transcriptions = state["transcriptions"]
    record = pack.build_record(
        document_id=state["document_id"],
        doc_type=doc_type,
        pages=transcriptions,
        has_text_layer=any(p.text_layer for p in transcriptions),
        parse=parse_result,
        uploaded_by=state.get("uploaded_by"),
    )
    # Pages alone have nothing extracted to check.
    findings = (
        pack.validate(
            record,
            expected=state.get("expected_patient"),
            today=today(),
            peers=state.get("case_peers"),
        )
        if parse_result is not None
        else []
    )
    _step().add_findings(findings)
    errors = sum(1 for f in findings if f.severity is Severity.ERROR)
    if errors:
        made_by = state.get("parse_provenance")
        model_health.quality_failure(
            made_by.model if made_by else None, state.get("parse_model_role"),
            "validation",
        )  # fmt: skip
    out = {
        "record": record,
        "findings": findings,
        "record_parsed": parse_result is not None,
    }
    kept = state.get("kept")
    if parse_result is not None and (kept is None or errors <= kept.errors):
        out["kept"] = KeptParse(
            errors=errors,
            record=record,
            findings=findings,
            parse=parse_result,
            part_results=state.get("part_results", []),
            parse_provenance=state.get("parse_provenance"),
            part_provenance=state.get("part_provenance") or [],
            parse_model_role=state.get("parse_model_role"),
            parse_truncated=state.get("parse_truncated", False),
            parse_conflicts=state.get("parse_conflicts", []),
        )
    return out


def best_parse(state: GraphState) -> dict:
    """
    The state's changes that put back the parse kept as the best (fewest
    error findings, the later on a tie) when the last one validated had
    more errors, else nothing. A repair that makes the record worse would
    otherwise end the run with the worse record. The record, its findings
    and what produced it come back together, so the record and its
    provenance stay one parse's. Repairs carry on from the last reply as
    before; only the record the run ends with changes. See
    docs/adr/0004-deterministic-checks-decide-routing.md.
    """
    kept = state.get("kept")
    if kept is None or not state.get("record_parsed"):
        return {}
    errors = sum(1 for f in state.get("findings", []) if f.severity is Severity.ERROR)
    if errors <= kept.errors:
        return {}
    return {
        "record": kept.record,
        "findings": kept.findings,
        "parse": kept.parse,
        "part_results": kept.part_results,
        "parse_provenance": kept.parse_provenance,
        "part_provenance": kept.part_provenance,
        "parse_model_role": kept.parse_model_role,
        "parse_truncated": kept.parse_truncated,
        "parse_conflicts": kept.parse_conflicts,
        "kept_earlier": True,
    }


# -------------------------------------------------------------------
# The record marked with its signals (render and finish)
# -------------------------------------------------------------------
def _breaker_switches() -> list[dict]:
    step = current_step()
    return list(step.run.breaker_switches) if step is not None else []


def empty_pages(state: GraphState) -> list[int]:
    """
    Pages whose transcription holds no printed line (an empty reply, or the
    end marker alone), whether read in this run or reused from an earlier
    one. A capped page is left out: it has its own LC-02 already.

    An empty reply can't be told apart from a page the model failed to
    read, so it never counts as a page read in full: it raises LC-02 and
    the document goes to a clinician, who can see the page image. See
    docs/adr/0004-deterministic-checks-decide-routing.md.
    """
    capped = set(state.get("capped_pages", []))
    return sorted(
        t.page
        for t in state.get("transcriptions", [])
        if t.page not in capped and not any(line.strip() for line in t.lines)
    )


def filed(state: GraphState, record) -> filing.Filed | None:
    """
    The filing decision for the state's document read into `record`. Until
    folders are stored there are none to match, so a document filed by its
    name goes to a new folder or to Unassigned.
    See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    domain = state.get("domain", "")
    return filing.decide(
        domain=domain,
        filing=domains.get(domain).filing if domain in domains.names() else None,
        record=record,
        placed=state.get("placed", filing.OWNER),
        folders={},
    )


def marked_record(state: GraphState, provenance) -> tuple:
    """
    A copy of the state's record with provenance on every item and the
    low-confidence signals applied (low confidence with reasons, or validated),
    the signals, and whether the record was parsed. `provenance` gives the
    provenance for a record that wasn't parsed (called only then). Apart
    from that call it reads only the state and the run's breaker switches
    (OP-3), and no model is called between render and finish, so render
    shows exactly what finish saves.
    """
    record = state.get("record")
    if record is None:
        raise ValueError("there is no record to finish")
    record = record.model_copy(deep=True)
    parsed = state.get("record_parsed", False)
    pack = domains.of_state(state)
    hits = pack.collect_signals(
        doc_type=state.get("doc_type"),
        record=record,
        parsed=parsed,
        findings=state.get("findings", []),
        capped_pages=state.get("capped_pages", []),
        empty_pages=empty_pages(state),
        truncated_pages=state.get("truncated_pages", []),
        marker_pages=state.get("marker_pages", []),
        parse_truncated=parsed and state.get("parse_truncated", False),
        header_conflicts=state.get("parse_conflicts", []) if parsed else [],
        classify_disagree=state.get("classify_disagree", False),
        record_model_role=state.get("parse_model_role") if parsed else None,
        repairs=state.get("repairs", 0),
        breaker_switches=_breaker_switches(),
    )
    # How the domain was decided raises the same hits for every pack.
    hits += signals.route_hits(state.get("route"))
    # So does a document no printed name could file.
    hits += filing.filing_hits(filed(state, record))
    if parsed:
        _stamp_by_part(record, state)
        stamp(record, state["parse_provenance"])
    else:
        stamp(record, provenance())
    pack.apply_signals(record, hits)
    return record, hits, parsed


def _stamp_by_part(record, state: GraphState) -> None:
    """Each item gets the provenance of the part whose lines it cites."""
    plan = parse_parts(state)
    made_by = state.get("part_provenance") or []
    for item in record.items():
        c = item.printed.citation
        for part in plan:
            if part.holds(c.page, c.first_line) and part.index < len(made_by):
                if made_by[part.index] is not None:
                    item.provenance = made_by[part.index].model_copy(deep=True)
                break


# -------------------------------------------------------------------
# render
# -------------------------------------------------------------------
def _render_input(state: GraphState) -> dict:
    return {
        "pages": _page_numbers(state),
        "record_parsed": state.get("record_parsed", False),
        "findings": len(state.get("findings", [])),
    }


def _render_output(result: dict) -> dict:
    # The page itself is stored in insights.
    return {
        "insight_html": content_ref(result["insight_html"]),
        # The last parse validated had more errors than an earlier one,
        # whose record the run ends with.
        "kept_earlier": result.get("kept_earlier", False),
    }


@traced("render", input_of=_render_input, output_of=_render_output)
def render(state: GraphState) -> dict:
    """
    The document view, built by code from the record by the case's pack,
    with the same review marks the finish node gives it. No model call.
    """
    restored = best_parse(state)
    record, _, parsed = marked_record(
        {**state, **restored}, lambda: _step().provenance()
    )
    pack = domains.of_state(state)
    return {**restored, "insight_html": pack.render(record, parsed=parsed)}


# -------------------------------------------------------------------
# finish
# -------------------------------------------------------------------
def _finish_input(state: GraphState) -> dict:
    return {
        "doc_type": state.get("doc_type"),
        "record_parsed": state.get("record_parsed", False),
        "findings": len(state.get("findings", [])),
        "capped_pages": state.get("capped_pages", []),
        "repairs": state.get("repairs", 0),
    }


def _finish_output(result: dict) -> dict:
    return {
        "end_state": result["end_state"],
        "signals": [h.model_dump(mode="json") for h in result["signals"]],
    }


@traced("finish", input_of=_finish_input, output_of=_finish_output)
def finish(state: GraphState) -> dict:
    """
    The document's signals (docs/adr/0004-deterministic-checks-decide-routing.md), its record marked with them and
    saved, and its end state: needs_review when any signal routes, else
    checks_passed. Every item must trace back to the step that produced it;
    a gap is a bug, so the record is not saved and the run fails.

    A run never ends verified: only a clinician's sign-off makes a document
    verified, until an eval run passes the safety gate. The first live evals
    found unsafe errors in documents that passed every check. See
    docs/adr/0013-model-choice-after-the-first-live-evals.md.
    """
    step = _step()
    record, hits, _ = marked_record(state, step.provenance)
    # The filing decision is written with the record, in its transaction.
    decision = None
    decided = filed(state, record)
    if decided is not None:
        decision = decided.decision(state["document_id"]).model_copy(
            update={"run_id": step.run.id, "step_id": step.id}
        )
    decision_id, decision = store.save_record(
        record,
        run_id=step.run.id,
        claim=step.run.claim,
        decision=decision,
        filed=decided,
        domain=state.get("domain"),
    )
    # The record's marks give the status (pipeline/end_state.py): the same
    # rule a person's resolution and a re-check use.
    result = {"record": record, "signals": hits, "end_state": end_state(record)}
    output = _finish_output(result)
    if decision is not None:
        output["filing"] = {"decision_id": decision_id, **decision.summary()}
    step.set_output(output)
    return result


# Every node, by the name the graph gives it.
NODES = {
    "open": open_document,
    "transcribe": transcribe,
    "route": route_document,
    "classify": classify,
    "parse": parse,
    "repair": repair,
    "fallback": use_fallback,
    "validate": validate,
    "render": render,
    "finish": finish,
}
