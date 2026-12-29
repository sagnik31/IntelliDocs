"""Hand-built chat exchanges, stored as the engine stores them."""

import json

from chat import engine
from observability.context import ModelCall

RESULT = json.dumps({"citations": [], "result": {}})


def exchange(*turns, ms=1500, earlier=0) -> engine.Outcome:
    """
    An outcome whose model calls are `turns`: each a list of (tool, arguments,
    what the model was told), or "retry" for the message that sends a reply
    back. `ms`: every call's recorded time, or one per turn.
    """
    messages = [{"role": "system", "content": "rules"}]
    for _ in range(earlier):
        messages.append({"role": "user", "content": "an earlier question"})
        messages.append({"role": "assistant", "content": "its answer"})
    messages.append({"role": "user", "content": "the question"})
    outcome = engine.Outcome("answered")
    for turn in turns:
        if turn == "retry":
            messages.append({"role": "user", "content": "Your reply was not shown"})
            continue
        n = len(outcome.model_calls)
        took = ms[n] if isinstance(ms, tuple) else ms
        call = ModelCall("m", "primary", 100, 10, True, total_ms=took)
        calls = [{"name": tool, "arguments": args} for tool, args, _ in turn]
        outcome.model_calls.append(
            engine.StoredCall(call, list(messages), "", tool_calls=calls)
        )
        messages.append({"role": "assistant", "content": "", "tool_calls": calls})
        for tool, _, told in turn:
            messages.append({"role": "tool", "tool_name": tool, "content": told})
    return outcome
