# 0003. The model copies what is printed, code derives the rest, and one record keeps both apart

Accepted 2026-11-07.

## Context

Values arrive as "1.5 lakh/cumm", "1,50,000", "<0.5" or "Positive". Ranges can depend on sex, units differ between labs, and one document can print three dates. Asking a small model for a number, a flag or a conversion invites quiet mistakes that look exactly like correct output.

## Decision

1. **Two halves.** Each item in the record has a printed half, copied word for word with its citation, and a derived half that code computes.
2. **The model is never asked for a derived value.** The parse schemas have no field for one, and a test enforces it.
3. **Code doesn't guess.** Where a page leaves room for doubt, such as two ranges or a unit code doesn't know, nothing is derived.
4. **The document is never corrected.** A printed flag that disagrees with the computed one is kept, and the disagreement goes to a person.
5. **One versioned record per document.** It is a single JSON value defined once in Pydantic. The schemas the models are given are exported from it, and a test fails when they drift.
6. **Every item says where it came from:** the run, step, model and prompt that produced it, and its review state.

## Alternatives rejected

- **Asking the model for numbers, flags and dates.** Faster to build, and wrong in ways no check can see.
- **Turning everything into numbers.** "<0.5" and "Positive" would lose what the document says.
- **Choosing a range from the printed age or sex.** That is a guess about what the lab meant.
- **The upload date as the document's date.** It says when a file was added, not when a test was done.
- **A database table per item type, or stored FHIR resources.** Many migrations while the record was still changing, for queries nobody ran.

## Consequences

- A wrong derived value is a bug in code, found by a unit test, not a model's mood.
- Some values have no number, so no flag and no trend. The page shows them as printed.
- A record's fields can change with no change to the Go API, which reads only citations and provenance.
- Questions across documents run in code over the records.
- **Revisit when** queries across many documents need tables to stay fast.

More: [what code works out](../checks.md#what-code-works-out-from-a-medical-value), [finance values](../finance.md#what-code-derives).
