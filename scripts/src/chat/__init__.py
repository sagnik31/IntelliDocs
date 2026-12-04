"""
Questions about one patient's records, answered from the records only.

The API stores a question (chat_turns) and asks the AI service to answer
it. The service runs a tool loop in its own process (engine.py) over the
shared read-only tools, limited to the patient's finished documents
(scope.py, tools.py), on the primary model only. The reply is held until
code has checked it (check.py): it cites, every citation is one a tool
returned in this exchange, and every number is in the lines it cites. Code
then builds a chip for each citation with the item's review state
(citations.py). Nothing unchecked is ever stored as an answer.

    scope.py      the patient's documents in reach, and how many are left out
    tools.py      the tools the model is offered, scoped to the patient
    check.py      the answer check, run before anything is shown
    citations.py  chips built by code: the document, the review state
    engine.py     the tool loop, its budget, the retry and the outcome
    store.py      the database side: claim, progress, outcome, model calls

See docs/adr/0017-questions-on-a-patients-records.md.
"""
