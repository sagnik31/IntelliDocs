# 0011. A person's correction is stored beside the model's reading, never over it

Accepted 2026-11-14.

## Context

When a check sends a document to a person, they need to say "this is right" or "this is the right value", and every page should then use the answer. But the model's reading is also evidence. It shows what the pipeline did, and whether the check was right to ask.

## Decision

1. **Beside, never over.** A correction is stored next to the printed value, with who made it and when. The original reading and the reasons it was flagged stay.
2. **One reviewed view, computed by code.** It applies the latest corrections and works out every derived value again. Pages, summaries, the chat and the tools all read it.
3. **A corrected value is checked, but never refused.** The person sees what the checks found and accepts it to save, because the document itself may be wrong.
4. **Only flagged documents wait for a sign-off.** One that passed every check is done, and labelled as read by no person. Only a person's sign-off makes a document verified.
5. **Doubts about the whole document are acknowledged by name,** such as one printed for another patient, or a repeated invoice number.
6. **Reviews measure the checks.** Each review keeps the reasons its value carried, and a sample of passed documents is offered for a full audit. Together they show false alarms and missed errors.
7. **One transaction.** The API saves the record, the review and the audit row together, and refuses if the record changed since the person read it.

## Alternatives rejected

- **Overwriting the value.** The record would claim the model read something it never read.
- **A separate table of corrections.** Every page and tool would have to join it, and one would forget.
- **Refusing a corrected value that fails a check.** The person decides, not the code.
- **A sign-off for every document.** It buried the documents that needed a look.
- **A second approver.** The trail already says who decided.
- **A random draw for audits.** A resumed run would draw again, so the draw comes from the run's id.

## Consequences

- Values from documents no person has read reach the summaries, and are labelled so.
- Processing a document again starts its reviews again. The earlier review rows stay.
- A person can correct a value, but can't yet add a row the model dropped.
- **Revisit when** people need to add or split items, or a rule requires a second signature.

More: [reviewing a document](../how-it-works.md#reviewing-a-document), [invoices](../finance.md#review).
