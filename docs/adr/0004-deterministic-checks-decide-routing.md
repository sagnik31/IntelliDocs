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

## Rationale

**What made it hard.** The dangerous error is the plausible one. "10.4" read as "10" looks like a value, and nothing in the model's reply says it is less sure of it. The system needs a signal that doesn't come from the model that made the mistake.

**Why the strongest alternative lost.** A second model as judge can notice things no rule describes. But a judge small enough to run here makes the same kinds of mistake, can answer the same question differently, and gives a score whose threshold nobody can defend without calibration data. A check in code can be wrong too, but it is wrong the same way every time, so it can be tested, counted and fixed.

**The evidence.** Injected faults measure the checks with no model, and that is how they got better:

- The first fault check caught 347 of 485 faults (commit `2cac7f0`) and named the blind spots. A range bound taken for the value was mostly missed, and a misread passed if the same number was printed elsewhere on the page. The next checks closed the first and narrowed the second.
- Today the medical checks catch 1471 of 1503 injected faults ([results](../eval-results.md)).
- On live output, `qwen3.5:4b` went from unsafe errors in 10 of 204 clinical items to 1, with the same model and better checks ([under the current code](../evals/pipeline.md#under-the-current-code)).

**What changed along the way.** This is the decision the evals corrected most.

- Documents that passed every check used to be marked verified with no person involved. The first live suite found unsafe errors in 8 of 149 items inside those documents. Automatic verification was removed the next day, in code rather than behind a setting, so no configuration can bring it back.
- The limit of one unsafe value in a hundred was first read as a pass mark for a model. But the dataset scores 204 items, and even zero errors there leaves a 95% upper bound of 1.85%. Showing a rate under 1% takes about 400 items with no error. So the models are now compared by their rates and intervals, and the limit is the bar for a real deployment ([the reasoning](../eval-findings.md#round-2-fixed-then-measured)).

The 1% itself is a judgement about what is tolerable, not a figure derived from clinical evidence. What matters more is that it was set before the results and not moved after them.

**What it gives up.** Checks find only the kinds of error someone thought of, and only where there is something to compare with. The one unsafe item left in a document that passed is a medicine name misread by one letter on a scan. The transcription and the record agree, so no check that works from the page can see it. That item is the reason rule 6 exists.

More: [every check and code](../checks.md), [limitations](../limitations.md#what-the-checks-let-through), [results](../eval-results.md).
