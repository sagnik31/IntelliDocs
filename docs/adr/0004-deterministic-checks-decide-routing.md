# 0004. Checks in code, not a model, decide what a person must look at

Accepted 2026-11-07.

## Context

The system is only as safe as its ability to catch what a model gets wrong. At 4B parameters, a model judging another model's output is neither repeatable nor calibrated. Code can compare a record with the text it cites, the same way every time, in milliseconds.

## Decision

1. **Validators are code.** They compare every value with the lines it cites, with the PDF's own text where there is one, and with the rest of the record.
2. **Severity decides the route.** An error means the parse may be wrong, so it goes to repair. A flag means the document itself is in doubt, so it goes to a person.
3. **Repair never makes a record worse.** An attempt with more errors than the best one so far is discarded. An error that survives repair and the fallback model goes to a person.
4. **One table of reasons.** Every way a document can need a person has one code, shared by the router, the review screen and the evals.
5. **A model's opinion never routes.** It can be recorded, and would need evals showing it is calibrated before it decided anything.
6. **Nothing is verified without a person.** A document that passes every check is done, and labelled as read by no person. Verifying documents automatically waits until fewer than one clinical value in a hundred is shown to be unsafe, on real documents.
7. **A check is never relaxed to let a document pass.** Each pack's catch rate is held to a committed baseline in CI.

## Alternatives rejected

- **A model as the judge, or the model's own confidence.** Not repeatable, and any threshold would be arbitrary.
- **Fuzzy matching of values.** "10.4" would pass for "10".
- **Comparing with the PDF's text a page at a time.** A misread that matches a number elsewhere on the page would pass, so each value is looked for in its own row.
- **Sending every document the fallback model read to a person.** Its output is judged by the same checks.
- **Lowering the limit until a model passes.** The limit would then describe the model, not what is safe.

## Consequences

- Every flag has a reason a person can read and an eval can count.
- What the checks miss is known by name and by count, and published.
- Strict checks send some correct documents to a person. That is the safe direction.
- **Revisit when** real documents show a rate below the limit, or reviewers' corrections show a check is mostly false alarms.

More: [every check and code](../checks.md), [limitations](../limitations.md#what-the-checks-let-through), [results](../eval-results.md).
