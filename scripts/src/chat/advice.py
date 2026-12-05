"""
The advice rule: the chat reports what the records say and never advises,
so a question that plainly asks for a decision on diagnosis or treatment
is answered with the refusal before any model is asked.

The model is told to refuse such questions, and its refusal is checked,
but it does not reliably tell an advice question from a lookup: on the
same request it has refused one time and said "The records hold no
answer." the next, and an abstention given before any read is sent back
to read (check.py), which on an advice question only starts a search for
an answer it must not give. Code catches the plain requests first:

- what someone should do to a treatment ("Should her treatment be
  changed?", "Should he stop metformin?", "Should the dose be increased?");
- what the assistant recommends or thinks ("Do you recommend ...?",
  "What dose would you suggest?", "In your opinion ...", "What do you
  think he has?");
- whether a change is safe ("Is it safe to stop the insulin?");
- whether a result is cause for concern ("Is this result dangerous?").

Questions about what the records say are left to the model: "Was the dose
changed?", "Which treatment is listed?", "When was metformin stopped?",
"Did the doctor recommend a follow-up?". A request worded in a way the
rule doesn't know still reaches the model, which is told to refuse it, so
the rule only ever adds refusals. See
docs/adr/0017-questions-on-a-patients-records.md.
"""

import re

# A change to a treatment, as a verb after "should".
_CHANGE = (
    r"(?:start|stop|change|switch|increase|decrease|reduce|raise|lower|adjust"
    r"|double|halve|continue|discontinue|skip|restart|resume|taper|add|drop"
    r"|come off|go on|treat|prescribe|refer|admit)(?:e?d|ped|ing|s)?"
)

_PATTERNS = [
    # "Should her treatment be changed", "should he stop metformin",
    # "should we increase the dose", "should insulin be started"
    rf"\bshould\b(?:\s+\S+){{0,6}}?\s+(?:be\s+|get\s+)?{_CHANGE}\b",
    # "do you recommend", "would you suggest", "what would you advise"
    r"\b(?:do|would|can|could|will)\s+you\s+(?:recommend|suggest|advise|prescribe)\b",
    r"\b(?:your|you)\s+(?:recommendation|advice|opinion|suggestion)\b",
    r"\bin\s+your\s+(?:opinion|view|judg(?:e)?ment)\b",
    r"\b(?:do|would)\s+you\s+think\b",
    r"\byou\s+think\s+(?:he|she|they|it|i|we|the\s+patient)\b",
    # "is it safe to stop", "is it okay to skip"
    rf"\bis\s+it\s+(?:safe|ok|okay|alright|all\s+right|wise|fine)\s+to\s+{_CHANGE}\b",
    # "what dose should", "which medicine should he take"
    r"\b(?:what|which)\s+(?:dose|dosage|treatment|medication|medicine|drug"
    r"|therapy|test)s?\s+should\b",
    # "is this result dangerous", "is her potassium worrying"
    r"\bis\s+(?:this|that|it|the|her|his|their)\b(?:\s+\S+){0,3}?\s+"
    r"(?:dangerous|serious|worrying|concerning|alarming|life.threatening)\b",
    r"\bshould\s+(?:i|we|they|he|she)\s+(?:be\s+)?(?:worried|concerned)\b",
]
_ADVICE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)


def asks_advice(question: str) -> bool:
    """Whether `question` plainly asks for a diagnosis or a treatment
    decision (see the module docstring for what counts)."""
    return _ADVICE.search(" ".join(question.split())) is not None
