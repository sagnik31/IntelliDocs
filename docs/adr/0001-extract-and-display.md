# 0001. The app shows what a document prints and what code works out from it, never what a model thinks

Accepted 2026-11-07.

## Context

The first version let a model write the summaries, and it invented things: a remark on the wrong test, "acute kidney injury" from one creatinine value, "worsening" from a single reading. A 4B model is not a medical or accounting expert, and a reader can't tell an invented sentence from a real one.

## Decision

1. **Extract and display.** Every value shown is printed on a document, or worked out by code from printed values and marked as derived. Each cites its page and lines.
2. **No judgement.** The app gives no diagnosis, severity or advice. A trend is only "rising" or "falling", never "better" or "worse".
3. **No invented identity.** Medicines stay as printed. No medical codes or generic names are assigned.
4. **Code builds every page.** Document pages and folder summaries are rendered from the stored record, with no model call and every printed value escaped.
5. **One checked piece of model prose.** A folder's summary may open with a short overview, written from the computed facts alone. Code checks every number and word against those facts, and that nothing a reader must see, such as a recorded allergy, is left out. A reply that fails twice is dropped, never edited.
6. **Nothing is lost silently.** Lines no item uses are listed, and a document the app can't parse keeps its transcription.
7. **The same in every domain pack.**

## Alternatives rejected

- **A model-written summary with a stricter prompt.** Prompts reduce invention but don't prevent it, and free text is too much to check.
- **Model-written HTML with a sanitiser.** It contains the markup, not the invented content.
- **A PDF library for printing.** The print layout is the page the person checked, with its citations, and the print dialog can save it.
- **Interpretation by the model.** A small model's opinion would be read as the system's.
- **Medical codes from a model, or a licensed terminology.** The first can't be verified. The second costs money, and free sources for Indian brands are incomplete.
- **Editing a failed overview.** Code would become the author of a sentence nobody checked.

## Consequences

- A summary is plainer than a model's prose, and never says something the documents don't.
- Building a page takes no model time.
- Two brands of one medicine aren't recognised as the same.
- The overview check is strict, so a good overview is sometimes dropped for an ordinary word it doesn't know.
- **Revisit when** a reliable terminology can be looked up by code, or interpretation can be offered as clearly labelled, separate output.

More: [folder summaries](../how-it-works.md#folder-summaries), [overview evals](../evals/overview.md).
