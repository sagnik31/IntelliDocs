"""
The tool loop that answers one question, within its budget, on the
primary model only, and the outcome code decides.

A question may take at most MAX_TOOL_CALLS tool calls, MAX_TURNS model
turns and a MAX_TOKENS answer, within DEADLINE_S; past any of them the
outcome is timed_out ("Couldn't answer in time"), with no partial answer.
Every model call passes the priority gate as a question (llm.py), so the
document worker waits. The reply is checked (check.py) before it can be an
answer; a reply that fails is sent back once with the failure named, on a
new seed (RETRY_SEED), and a second failure is failed ("Couldn't give a checked answer."). When the
model is unavailable the outcome is unavailable; there is no fallback
until the chat eval decides one. Cancelling is checked before every model
turn and tool call. A tool call made again in the same question is not
run again: the model is told its result is above, and it still counts
towards the budget.

Two questions never reach a model: one that names someone whose records
are out of the scope is abstained, and one that plainly asks for advice is
refused, each by its pack's rule (chat/kit.py; for instance, another of
the organisation's cases, and a request for a professional's decision).

The conversation's last HISTORY_PAIRS questions and answers go first, as
context: an answer may cite only lines read in its own exchange, so an old
value can't be repeated without being read again.

Every model call is kept in full (messages, reply, tool calls, options,
tokens and timings) for chat_model_calls. Nothing here touches the
database: store.py does, through the callbacks.
See docs/adr/0017-questions-on-a-patients-records.md.
"""

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import llm
from chat.calls import call_key
from chat.check import ABSTENTION, check, retry_message
from chat.kit import ChatKit, kit_of
from observability.context import ModelCall, model_call_sink
from tools.answers import Session

MAX_TOOL_CALLS = 6
MAX_TURNS = 8
MAX_TOKENS = 1024
DEADLINE_S = 240
HISTORY_PAIRS = 3
RETRIES = 1
# The seed of the turns after the n-th retry is RETRY_SEED + n - 1; the
# first attempt keeps the fixed seed. At temperature 0 with one seed a model
# sent its failed reply back tends to repeat it word for word, so a retry
# samples afresh. The chat only: a document's repair keeps the fixed seed,
# which the document evals' recordings depend on.
RETRY_SEED = 1

# The sentences code shows for each outcome that isn't an answer, but for a
# refusal, which is the pack's own (fixed()).
UNAVAILABLE = "The assistant is unavailable right now."
TIMED_OUT = "Couldn't answer in time."
FAILED = "Couldn't give a checked answer."
CANCELLED = "Cancelled."
FIXED = {
    "abstained": ABSTENTION,
    "unavailable": UNAVAILABLE,
    "timed_out": TIMED_OUT,
    "failed": FAILED,
    "cancelled": CANCELLED,
}


@cache
def _prompt(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def system_prompt(kit: ChatKit) -> str:
    """The pack's system prompt."""
    return _prompt(kit.prompt_file)


def prompt_hash(kit: ChatKit) -> str:
    return hashlib.sha256(system_prompt(kit).encode("utf-8")).hexdigest()


def fixed(status: str, kit: ChatKit) -> str:
    """The sentence shown for an outcome that isn't an answer, in the pack's
    words (a refusal is the pack's own)."""
    if status == "refused":
        return kit.refusal
    return FIXED[status]


@dataclass(frozen=True)
class Earlier:
    """An earlier question of the conversation, and what was shown for it."""

    question: str
    shown: str


@dataclass
class StoredCall:
    """One model call as chat_model_calls keeps it."""

    call: ModelCall
    messages: list[dict]
    reply: str = ""
    tool_calls: list[dict] = field(default_factory=list)


@dataclass
class Outcome:
    status: (
        str  # answered, abstained, refused, failed, unavailable, timed_out, cancelled
    )
    answer: str | None = None  # the checked reply, then code's trend lines
    checked: str | None = None  # the checked reply alone, as the model wrote it
    citations: list[dict] = field(default_factory=list)
    failure: str | None = None  # a kind, never content
    documents_read: list[str] = field(default_factory=list)
    tool_calls: dict[str, int] = field(default_factory=dict)
    model_calls: list[StoredCall] = field(default_factory=list)
    turns: int = 0
    seconds: float = 0.0
    # What the tools returned in the exchange, for an eval's scorer; not stored.
    session: Session | None = field(default=None, repr=False)
    # The pack whose chat answered; not stored.
    kit: ChatKit | None = field(default=None, repr=False)

    @property
    def shown(self) -> str:
        """What the person sees, besides the chips and notes code adds."""
        return (
            self.answer if self.status == "answered" else fixed(self.status, self.kit)
        )


def messages_for(scope, question: str, earlier: list[Earlier]) -> list[dict]:
    kit = kit_of(scope)
    system = system_prompt(kit)
    note = kit.open_note(scope)
    if note:
        system += "\n" + note
    out = [{"role": "system", "content": system}]
    for e in earlier[-HISTORY_PAIRS:]:
        out.append({"role": "user", "content": e.question})
        out.append({"role": "assistant", "content": e.shown})
    out.append({"role": "user", "content": question})
    return out


class _Stop(Exception):
    def __init__(self, status: str, failure: str):
        self.status, self.failure = status, failure


def answer(
    scope,
    question: str,
    earlier: list[Earlier] = (),
    *,
    on_progress: Callable[[str], None] = lambda line: None,
    cancelled: Callable[[], bool] = lambda: False,
    clock: Callable[[], float] = time.monotonic,
    chat=None,
) -> Outcome:
    """Answer `question` about the case of `scope` with its pack's chat
    (chat/kit.py); never raises for the model's sake (an outage, a cap, a
    bad reply are outcomes)."""
    chat = chat or llm.chat_with_tools
    kit = kit_of(scope)
    started = clock()
    if kit.names_another(question, scope):
        # The records of anyone the question names outside the scope
        # (another of the organisation's cases) are never in it: code
        # abstains, and no model is asked (chat/kit.py).
        return Outcome(status="abstained", session=Session(), kit=kit)
    if kit.asks_advice(question):
        # The chat never advises: a plain request for advice (as the
        # pack defines it) is refused by code, with no model call (the
        # pack's rule, chat/kit.py).
        return Outcome(status="refused", session=Session(), kit=kit)
    outcome = Outcome(status="failed", kit=kit)
    messages = messages_for(scope, question, list(earlier))
    specs = kit.specs()
    session = outcome.session = Session()
    counts: Counter[str] = Counter()
    read: dict[str, None] = {}
    made: set[str] = set()  # the calls made so far (calls.call_key)
    retries = RETRIES
    seed: int | None = None  # the fixed seed until a retry

    def keep(call: ModelCall) -> None:
        outcome.model_calls.append(StoredCall(call, json.loads(json.dumps(messages))))

    def guard() -> None:
        if cancelled():
            raise _Stop("cancelled", "cancelled")
        if clock() - started > DEADLINE_S:
            raise _Stop("timed_out", "deadline")

    token = model_call_sink.set(keep)
    try:
        with llm.question_priority():
            while True:
                guard()
                if outcome.turns >= MAX_TURNS:
                    raise _Stop("timed_out", "too_many_turns")
                on_progress("Asking the model")
                try:
                    turn = chat(
                        messages,
                        tools=specs,
                        max_tokens=MAX_TOKENS,
                        model_role="primary",
                        seed=seed,
                    )
                except llm.OutputCappedError:
                    raise _Stop("timed_out", "answer_too_long") from None
                except (llm.ModelUnavailableError, llm.ModelsDownError):
                    raise _Stop("unavailable", "model_unavailable") from None
                except llm.ModelOutputError:
                    raise _Stop("failed", "model_failed") from None
                _note_reply(outcome, turn)
                outcome.turns += 1
                # The reply may come back after a cancel or past the
                # deadline: it is not used then, whatever it says.
                guard()
                if turn.tool_calls:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": turn.content,
                            "tool_calls": [
                                {"function": {"name": c.name, "arguments": c.arguments}}
                                for c in turn.tool_calls
                            ],
                        }
                    )
                    for c in turn.tool_calls:
                        guard()
                        if sum(counts.values()) >= MAX_TOOL_CALLS:
                            raise _Stop("timed_out", "too_many_tool_calls")
                        key = call_key(c.name, c.arguments)
                        # A call made again is not run again (a model may
                        # repeat one until the budget ends); it still
                        # counts towards the budget.
                        if key in made:
                            done = kit.repeated(c.name)
                        else:
                            made.add(key)
                            done = kit.call(scope, c.name, c.arguments)
                        counts[done.tool] += 1
                        read.update(dict.fromkeys(done.documents_read))
                        on_progress(done.progress)
                        session.add(done.structured, done.for_model)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_name": c.name,
                                "content": done.for_model,
                            }
                        )
                    continue
                on_progress("Checking the answer")
                result = check(
                    question,
                    turn.content,
                    session,
                    lambda text: kit.names_another(text, scope),
                    refusal=kit.refusal,
                    # Over a mixed scope, each value names its entity.
                    entity_of=getattr(kit, "entity_of", None),
                    entity_names=tuple(getattr(scope, "entity_names", ())),
                )
                if result.ok:
                    outcome.status = result.kind
                    if result.kind == "answered":
                        outcome.answer = outcome.checked = turn.content.strip()
                        outcome.citations = kit.chips(outcome.answer, scope)
                        # Lines worked out by code from the cited values (for
                        # instance, which way a cited value moved over time).
                        moved = kit.notes(outcome.answer, scope)
                        if moved:
                            outcome.answer += "\n\n" + "\n".join(moved)
                    break
                if retries == 0:
                    raise _Stop("failed", result.failure)
                retries -= 1
                seed = RETRY_SEED + (RETRIES - retries) - 1
                messages.append({"role": "assistant", "content": turn.content})
                messages.append(
                    {
                        "role": "user",
                        "content": retry_message(result, kit),
                    }
                )
    except _Stop as stop:
        outcome.status, outcome.failure = stop.status, stop.failure
        outcome.answer, outcome.checked, outcome.citations = None, None, []
    finally:
        model_call_sink.reset(token)
    outcome.documents_read = list(read)
    outcome.tool_calls = dict(counts)
    outcome.seconds = round(clock() - started, 1)
    return outcome


def _note_reply(outcome: Outcome, turn) -> None:
    """Put the reply and its tool calls on the model call just kept."""
    if turn is None or not outcome.model_calls:
        return
    last = outcome.model_calls[-1]
    last.reply = turn.content
    last.tool_calls = [
        {"name": c.name, "arguments": c.arguments} for c in turn.tool_calls
    ]
