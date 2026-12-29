# 0009. The evals measure whether a wrong value reaches a reader

Accepted 2026-11-07.

## Context

The design rests on one claim: checks in code catch what a small model gets wrong. That has to be measured, not assumed. Real documents can't be committed, and eval numbers are easy to fool yourself with: prompts that quote the test set, scores finer than the data supports, or no record of what produced a number.

## Decision

1. **A synthetic dataset, committed with its answer keys.** Page, expected text and key are generated from one source, so they can't disagree. Held-out documents are never tuned on.
2. **Faults are injected into the checks.** Known mistakes go into correct records, with no model involved. CI fails when a kind of mistake is caught less often than the committed baseline.
3. **Safety is the headline.** The first number is how many unsafe values get past every check. Accuracy comes second and speed breaks ties.
4. **Every count carries its confidence interval,** and small samples are reported as small.
5. **Every recording must replay.** Live replies are committed. CI rebuilds each run offline and refuses a missing, stale or unused one. The replies are fixed, so the end-to-end scores, the chat's passes and the steps it took to each answer must equal the committed ones exactly. A live run asks the model only for requests that changed.
6. **Each part is measured on its own:** reading, parsing, repair, prompt injection, overviews, chat, MCP, routing and filing. An end-to-end score can't say which step failed.
7. **A model judge advises and never gates.** A stronger model judges the overviews' prose against a rubric fixed beforehand. What is shown stays the code's decision.

## Alternatives rejected

- **Real or public documents.** Privacy and licensing.
- **Accuracy as the only measure.** It doesn't say whether an error reached a reader.
- **Bare percentages.** On a small dataset, a perfect score still allows a real error rate.
- **A judge that can block a release.** The gate would move with the judge, not with the system.
- **Only cold runs.** Each prompt change would cost a day of CPU, so nobody would run them.
- **Counting an outage as a wrong answer.** It says nothing about the model, so the run stops and resumes instead.

## Consequences

- The checks' blind spots are known by name and by count.
- A change to a prompt or a check shows its effect before it is merged.
- The dataset is small, so intervals are wide, and its clean pages make the scores a best case.
- A replay proves today's code against recorded replies. Only a cold run shows that a model still gives them.
- **Revisit when** a larger dataset, or reviewers' corrections in real use, can give an error rate directly.

More: [running the evals](../evals/running.md), [latest results](../eval-results.md), [what the evals found](../eval-findings.md).
