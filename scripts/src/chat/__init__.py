"""
Questions about one case's records, answered from the records only: the
chat core, the same for every domain pack.

The API stores a question (chat_turns) and asks the AI service to answer
it. The service runs a tool loop in its own process (engine.py) on the
primary model only, over the tools the case's pack offers, limited to the
case's finished documents. The reply is held until code has checked it
(check.py): it cites, every citation is one a tool returned in this
exchange, and every number is in the lines it cites. Code then builds a
chip for each citation with the item's review state. Nothing unchecked is
ever stored as an answer.

    kit.py     what a pack gives the chat: its scope, tools, prompt,
               refusal, advice and naming rules, chips and notes
    calls.py   what every pack's tools share: a call's outcome, its
               arguments read, the error answer, the repeated-call key
    check.py   the answer check, run before anything is shown
    engine.py  the tool loop, its budget, the retry and the outcome
    store.py   the database side: claim, progress, outcome, model calls

Each pack's chat is its own module: the medical pack's (a patient's
records) is domains/medical/chat/, the invoice pack's (a folder's) is
domains/invoices/chat.py. See docs/adr/0018-domain-packs.md and
docs/adr/0017-questions-on-a-patients-records.md.
"""
