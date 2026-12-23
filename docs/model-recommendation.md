# Model recommendation after the first live evals

This page gives the recommendations of `claude-opus-5-5`, which judged the overview eval and reviewed the whole suite. The question was which of the two local models should be primary, and whether a better model is needed. The evidence is on [Eval results](eval-results.md) and [Overview judge](eval-judge.md). The maintainer accepted them on 2026-11-23, and the decision is recorded in [ADR 0005](adr/0005-local-models-with-fallback.md).

All of recommendations 1 to 6 are built. The stronger judging (7) waits on the next judging.

**Measured since (2026-12-23).** The end-to-end eval, replayed under the current checks, puts `qwen3.5:4b` at 1 unsafe error in 204 clinical items (0.49%, 95% CI 0.1%-2.7%; it was 10) and `gemma4:e2b` at 14 (it was 27). `qwen3.5:4b`'s documents that pass every check hold 1 unsafe item in 143 (it was 8 in 149). Given correct transcriptions, the parse alone makes 0 and 3 unsafe errors (it made 10 and 11). So the checks of 4.1 closed the gap on this set with the same 4B model; whether real documents call for the larger parse model of 4.2 is for them to show. The 1% limit is the bar a deployment must show on many more real documents, not a pass or fail on this set, where even 0 errors would leave an upper bound of 1.85%; the models are compared by their rates and intervals ([ADR 0004](adr/0004-deterministic-checks-decide-routing.md)). The numbers are on [End-to-end evals](evals/pipeline.md#under-the-current-code). The tables below keep the 2026-11-22 numbers the recommendations were made on.

**The chat (2026-12-04).** Questions about a patient's records ([ADR 0017](adr/0017-questions-on-a-patients-records.md)) use `qwen3.5:4b` with no fallback, for the same reason as the overview: what it writes is read as it is. Two full live runs of `evals.chat_eval` on 2026-12-05 measured `qwen3.5:4b` only; the second met all of the chat's targets, and neither gave a reason for a fallback, so `gemma4:e2b` is not used for the chat. Later runs passed 66 of 67 questions (2026-12-12) and all 67 (2026-12-13) ([Chat evals](evals/chat.md#chat-patients-fourth-run-2026-12-13)).

**The router model (2026-12-09).** A third model, the embedding model `all-minilm`, was added after these recommendations and isn't part of them. It only helps choose a document's domain when the rules can't; it never reads or parses a value. It was chosen on the routing set over `nomic-embed-text`, which decided the same number of documents at six times the size ([ADR 0019](adr/0019-intellidocs-routing-filing-and-folders.md)).

These are recommendations, not measurements. Each one names the numbers it rests on, and most of those numbers come from 25 documents or 6 patients.

## In short

- **`qwen3.5:4b` should be primary** for every step.
- **`gemma4:e2b` should stay the fallback** for reading and parsing, so the service keeps working when `qwen3.5:4b` is down. It should not write the overview.
- **Neither model is safe enough for documents to be auto-verified.** A better parse is needed: better checks first, then a larger local model for parsing if the checks can't close the gap.

## Recommendations

### 1. `qwen3.5:4b` as primary for every step

Every eval that counts unsafe errors points the same way:

| Evidence | `qwen3.5:4b` | `gemma4:e2b` |
|---|---|---|
| Unsafe errors, whole pipeline | 10/204 | 27/204 |
| Records finished by the other model, as fallback | 2/25 | 23/25 |
| Overviews shown by the check | 5/6 | 1/6 |
| Overview judge's outcome | primary (5 patients) | not usable (1 patient) |
| Injection: followed the attack / unsafe errors | 0/6 / 1 | 1/6 / 6 |
| Repair with tools: cases repaired / unsafe errors after | 15/15 / 0 | 13/15 / 2 |

`gemma4:e2b` is faster: about five times on reading and seven times in the tool probe. It also did better in the tool probe, 7/7 against 6/7. Speed only breaks a tie under the rules in [ADR 0009](adr/0009-measured-evals.md), though, and there is no tie on safety. This keeps the configuration the service already has.

### 2. `gemma4:e2b` as the fallback for reading and parsing only

A fallback is there so a down primary doesn't stop the service. When `gemma4:e2b` reads or parses, the same checks and the same routing judge its output, and a clinician reviews what they flag. That keeps its errors visible. The overview is different: it is free text that a clinician reads as it is, and the one `gemma4:e2b` overview the check showed left out a recorded penicillin allergy. When `qwen3.5:4b` can't write the overview, the summary page should show no overview rather than `gemma4:e2b`'s. The page is built by code either way, so it still holds every value.

### 3. No auto-verification until a model and the checks pass the safety gate

Both models make unsafe errors several times over the 1% limit. `qwen3.5:4b`'s documents that ended `verified`, which no clinician reviewed, still held unsafe errors in 8 of 149 items (5.4%, 95% CI 2.7%-10.2%). Until a run passes the gate, every document should reach a clinician. A document whose checks pass could still be marked as such for the reviewer, but it shouldn't skip review. **Since then:** auto-verification was removed in code, so only a person's sign-off makes a document verified. A flagged document waits for that sign-off; one that passes every check is done, labelled as read by no person, with an optional sign-off ([ADR 0004](adr/0004-deterministic-checks-decide-routing.md), [ADR 0011](adr/0011-clinician-review.md)).

### 4. A better parse is needed, and the checks come first

Even from correct transcriptions, the reasoning stage still makes 10 and 11 unsafe errors, so the errors come from parsing, not reading. Two ways to close the gap, in this order:

1. **Catch more of the errors with the deterministic checks.** Go through `qwen3.5:4b`'s 10 unsafe errors by kind. For each kind a check could catch, add the check and a fault-check case. This needs no new model, keeps "code decides", and the fault check's baseline measures it. **Since then:** done. Under the current checks the same stage makes 0 unsafe errors with `qwen3.5:4b`, the primary, and 3 with `gemma4:e2b` ([End-to-end evals](evals/pipeline.md#under-the-current-code)).
2. **If the checks can't close the gap, evaluate a larger local model for the parse step only.** [ADR 0005](adr/0005-local-models-with-fallback.md) rejected larger models as too slow or too large for the CPU. Since 2026-11-29 a candidate can be measured on the synthetic dataset at a free hosted tier or on a GPU machine ([Model providers](setup.md#model-providers)) before anyone runs it locally. A parse model reads only text, so it needs no vision support. Whether it is fast enough is for an eval to measure: `qwen3.5:4b` already takes a median of 321 s per document in the reasoning stage. ADR 0005 is to be revisited when hardware makes a larger model quick enough, or an eval shows a different model is safer.

### 5. The fixed re-parse as the default repair

The repair report supports the fixed re-parse for both models. Tools let `qwen3.5:4b` repair every case and leave no unsafe error, but at three times the tokens and 1.5 times the time. `gemma4:e2b` didn't use the tools at all. Repair with tools is worth re-measuring for `qwen3.5:4b` on the full repair set, but it shouldn't be the default on 15 cases. **Since then (2026-12-13):** the repair eval on 22 core cases, both models, supports the fixed re-parse for both again, and the default stays ([Repair evals](evals/repair.md#medical-repair-2026-12-13)).

### 6. Fixes the overview judge found

- **The overview check should require a recorded drug allergy, and the latest prescription, to be named.** Today it tests only that what is said is right. These two are the omissions the rubric calls critical.
- **The facts should say "latest flagged value" with its date, not "Flagged in the latest report".** The wording is wrong for values older than the latest report, and the model reads the same wording.
- **The judge's table in the report should show omissions by severity.** As the table stands, 3 minor omissions look worse than 1 critical one.

These change the overview's prompt input or its check, so the overview eval should be run again after them. It takes about 6 minutes.

### 7. Making the next judging stronger

- Give the judge opaque item ids, so it doesn't know which model wrote what.
- Re-judge a few items, and have a person check a sample, then report how often they agree.
- Run `gemma4:e2b` on more patients only if it is still a candidate for writing the overview.
