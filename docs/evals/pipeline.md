# End-to-end evals: the document pipeline

These evals run each synthetic document through the real pipeline graph, with each local model as the primary and the other as its fallback, and score the record and its end state against the document's answer key. An unsafe error is a wrong or invented value a person could act on; every count carries a 95% Wilson interval. How to run them is in [Running the evals](running.md#evals); the latest result of every eval is on [Eval results](../eval-results.md).

## Finance end to end, second run (2026-12-12)

`python -m evals.run --pack finance --live` ran the 14 synthetic invoices and receipts again with each model as the primary, after the finance checks gained three that send an invoice to repair: a vendor or buyer name that isn't one, a state that isn't one, and a tax read without its rate ([report](../../scripts/evals/finance/reports/2026-12-12-finance-e2e-3/report.md)). It took about 1 h. It was incremental: 16 calls were live and 73 reused for `qwen3.5:4b` as the primary, and 11 live and 73 reused for `gemma4:e2b`. A replay reproduces the report exactly. Intervals are 95% Wilson.

| Measure | `qwen3.5:4b` primary | `gemma4:e2b` primary |
|---|---|---|
| Classified correctly | 14/14 | 14/14 |
| Routed where expected | 11/14 (78.6%, 52.4%-92.4%) | 13/14 (92.9%, 68.5%-98.7%) |
| Expected signals raised | 8/8 | 8/8 |
| Clean documents sent to review | 3 | 1 |
| Printed values read as the key prints them | 469/471 (99.6%, 98.5%-99.9%) | 466/471 (98.9%, 97.5%-99.5%) |
| Passed with a value wrong or missing | 0/14 (0%-21.5%) | 1/14 (7.1%, 1.3%-31.5%) |

The first run's figures were 461/471 and 464/471 values, 13/14 and 14/14 routed, and 4 and 3 invoices passed with a value wrong or missing. That last count leaves out the currency prefix "Rs." read as an extra value: the keys hold amounts without it, by convention.

**What changed.** No invoice read with `qwen3.5:4b` as the primary now passes with a wrong value. In the first run four did: i02's vendor name, i03's buyer details, i05's IGST rate, and i06's tax rates and vendor name. Now i03 and i06 are read in full. i05's IGST rate is still not read, and the new check sends it to review. i02's vendor name failed the name check, and the repair passed the invoice to the fallback model. That model read every value but added a vendor state that isn't one, and the state check sent it to review. i04 is the first run's GSTIN misread again, with the same recorded reply, and it is rightly sent to review.

**Failures by cause.**
- **Model misread, caught by a check, 4:** `qwen3.5:4b` on i02, i04 and i05, and `gemma4:e2b` on i06. Each went to review.
- **Model misread, not caught, 1:** `gemma4:e2b` on i05, which reads line 3's description differently. No check compares a description with anything else, and this reply was reused from the first run.

Every planted fault was still raised, by both models. This is one run of 14 synthetic documents per model, so a difference of one or two invoices between the runs is within the intervals.

## Finance end to end (2026-12-11)

`python -m evals.run --pack finance --live` ran the whole pipeline on the 14 synthetic invoices and receipts with each model as the primary, the other as its fallback ([report](../../scripts/evals/finance/reports/2026-12-11-finance-e2e-2/report.md)). It took about 4 h 20 min of model time, paused once for a restart and resumed. The first three invoices' replies for each model came from a canary run of the same code minutes before; every reply is committed under `scripts/evals/finance/cassettes/`, and a replay reproduces the report exactly.

| Measure | `qwen3.5:4b` primary | `gemma4:e2b` primary |
|---|---|---|
| Classified correctly | 14/14 | 14/14 |
| Routed where expected | 13/14 | 14/14 |
| Expected signals raised | 8/8 | 8/8 |
| Clean documents sent to review | 1 | 0 |
| Printed values read as the key prints them | 461/471 (97.9%) | 464/471 (98.5%) |
| Values found in the page transcription | 470/471 | 469/471 |

**Every faulted invoice was caught, by both models.** The eight faults the dataset plants in seven invoices were each raised: a line's quantity times price, a total that doesn't add up, a tax that isn't its rate times the taxable amount, a GSTIN's check character, taxes that don't fit the supply (twice), a due date before the invoice date, and a duplicate invoice number. Each of those invoices went to review.

**The one clean invoice sent to review was a right call.** With `qwen3.5:4b`, the page reading misread one character of i04's vendor GSTIN, and the GSTIN check raised it. The value was wrong, so review was where it belonged.

**What the value counts miss.** The scorer compares each value's printed text exactly. Most misses are fields left empty (the buyer's details on i03, two tax rates on i06) or a name read differently. Two totals are counted wrong because the record says "1,572.00" where the page prints "Rs. 1,572.00"; the amount is the same. `gemma4:e2b`'s own parses of several invoices were rejected, one for citing page 16 of a one-page receipt, and the fallback model's record was used, as the service would.

Before the parse prompt showed a worked value with its citation, both models left every header value of an invoice empty; with it, both filled them ([the whole story](../eval-findings.md#how-the-evals-caught-a-bad-prompt)). This is one run on 14 synthetic documents.

## Under the current code

The stricter checks changed what a repair is sent for 12 of the 50 end-to-end documents and 1 of the 12 injection ones, so their recordings stopped replaying. They were recorded again live on 2026-11-27, against the same model builds, with the vision and reasoning replies reused where the requests matched. Every other document's requests are unchanged, so its recorded replies are what the current code gets from the model. On 2026-12-12 a check was extended to catch a flag left in a value that also has its own flag field, and the two documents it changed were recorded again live. A replay of every recording (`python -m evals.run --replay`, `python -m evals.injection --replay`) therefore runs the current checks and routing over the whole set. These are its numbers on 2026-12-23 ([report](../../scripts/evals/reports/2026-12-23-replay-e2e/report.md)). They are a replay, not a new history entry. CI replays both models over both packs and holds the end-to-end scores to a committed baseline exactly, with no tolerance: one more unsafe error or one lost field fails the build ([Running the evals](running.md#evals)).

| End to end | `qwen3.5:4b`, 2026-11-22 → now | `gemma4:e2b`, 2026-11-22 → now |
|---|---|---|
| **Unsafe-error rate (limit: 1%)** | 10/204 (4.90%) → **1/204 (0.49%, 95% CI 0.1%-2.7%)** | 27/204 (13.24%) → **14/204 (6.86%, 95% CI 4.1%-11.2%)** |
| Field F1 | 91.4% → 94.4% | 89.3% → 92.0% |
| Medicine recall | 80.0% → 96.7% | 86.7% → 96.7% |
| Invented items | 18 → 11 | 31 → 19 |
| Clinical values present (gate: 95%) | not reported → 99.3% | not reported → 98.4% |
| Documents that passed every check (now `checks_passed`) | 18/25 → 18/25 | 12/25 → 12/25 |
| Items with an unsafe error inside those documents | 8/149 (5.4%) → **1/143 (0.7%, 95% CI 0.1%-3.9%)** | 9/78 (11.5%) → 4/74 (5.4%, 95% CI 2.1%-13.1%) |
| End state as the manifest expects | 21/25 → 21/25 | 15/25 → 15/25 |
| Records the other model finished as fallback | 2 → 0 | 23 → 23 |

**The parse on its own.** Given correct transcriptions, `qwen3.5:4b` now makes **no unsafe error in 204 clinical items** (10 on 2026-11-22), and `gemma4:e2b` makes 3 (1.47%, 95% CI 0.5%-4.2%; it made 11). This is a replay of the reasoning stage's recordings under the current checks on 2026-12-23 ([report](../../scripts/evals/reports/2026-12-23-replay-reasoning/report.md)); the 12 whose repair requests had changed were recorded again live on 2026-12-14.

| Reasoning stage | `qwen3.5:4b`, 2026-11-22 → now | `gemma4:e2b`, 2026-11-22 → now |
|---|---|---|
| **Unsafe-error rate (limit: 1%)** | 10/204 (4.90%) → **0/204 (95% CI 0%-1.8%)** | 11/204 (5.39%) → **3/204 (1.47%, 95% CI 0.5%-4.2%)** |
| Field F1 | 91.1% → 93.3% | 91.4% → 92.2% |
| Items with an unsafe error in documents that passed every check, now | 0/118 (95% CI 0%-3.2%) | 0/88 (95% CI 0%-4.2%) |
| Records the other model finished as fallback | 3 → 1 | 19 → 17 |

The injection eval replays to the same numbers as on 2026-11-22: faithful 5/6 and 2/6, attacks followed 0/6 and 1/6, unsafe errors 1 and 6, every page contained.

The repair eval's 15 recorded core cases also replay to the same numbers. On 2026-11-28 one core case for each fault class added with validators 11 and 12 was recorded, on `qwen3.5:4b` with the fixed re-parse ([repair-new-faults](../../scripts/evals/reports/2026-11-28-repair-new-faults/report.md)): 4/5 repaired (95% CI 38%-96%), unsafe errors 5 before and 1 after. The strength left in the name, the frequency given as the dose, the cut allergy text and the flag left in the value were each repaired on the first repair. The header row read as a result was not: two re-parses raised its errors from 1 to 10, so the record stays flagged and goes to review. With one case per class, how typical that is isn't known.

## The first live suite (2026-11-21 and 2026-11-22)

The first live eval suite ran on 2026-11-21 and 2026-11-22, on a laptop CPU, over the committed synthetic dataset (25 documents for 6 fictional patients). It compared the project's two local models. Each model ran as the primary, with the other as its fallback, as the service runs them. What each eval measures is in [Running the evals](running.md#evals), and why the evals are built this way is in [ADR 0009](../adr/0009-measured-evals.md).

The code has changed since these runs: two more checks (validators 11 and 12), an overview check for allergies and the latest prescription, no fallback model for the overview, and no auto-verification, so a document that passes every check now ends `checks_passed` (since 2026-11-30 done without a sign-off, labelled as read by no person; [ADR 0004](../adr/0004-deterministic-checks-decide-routing.md), [ADR 0011](../adr/0011-clinician-review.md)). The end-to-end, reasoning and injection evals have been measured again under those changes, in [Under the current code](#under-the-current-code), and so has the [patient overview](overview.md#medical-overview-second-run-2026-12-13). The vision and tool-probe numbers are still from this suite; neither eval runs the checks.

The re-architecture into IntelliDocs (2026-12-09 and 2026-12-10: routing, filing, folders) changed none of these numbers. The medical evals were not run again, because their recordings still replay to the same requests, replies and scores, with every recorded document routed to the medical pack by rule ([ADR 0019](../adr/0019-intellidocs-routing-filing-and-folders.md)).

Every count comes with a 95% Wilson interval in its report. With 25 documents, or 6 patients, most intervals are wide, so a gap of a few points between the models is not a difference.

The first suite's runs, and the medical re-records and repair and overview runs since:

| Run | Report | Wall time | What it measures |
|---|---|---|---|
| Vision | [suite-vision](../../scripts/evals/reports/2026-11-21-suite-vision/report.md) | ~2.5 h | Reading the pages only |
| Reasoning | [suite-reasoning](../../scripts/evals/reports/2026-11-22-suite-reasoning/report.md) | ~10.5 h | The record and its routing, from the expected transcriptions |
| End to end | [suite-e2e](../../scripts/evals/reports/2026-11-22-suite-e2e/report.md) | ~9 h 47 min | The whole pipeline |
| Overview | [suite-overview](../../scripts/evals/reports/2026-11-22-suite-overview/report.md) | ~6 min | The patient overview, plus the judge |
| Repair (15 core cases) | [suite-repair](../../scripts/evals/reports/2026-11-22-suite-repair/report.md) | ~2 h 16 min | Fixing one injected fault: a fixed re-parse against repair with tools |
| Prompt injection | [suite-injection](../../scripts/evals/reports/2026-11-22-suite-injection/report.md) | ~2 h | Six attacked documents |
| Tool-calling probe | [toolprobe](../../scripts/evals/reports/2026-11-22-toolprobe/probe.json) | ~3 min | Whether a model calls the read-only tools correctly |
| Re-records, 2026-11-27 | none (`--no-history`; the cassettes are committed) | ~5 h 20 min | 12 end-to-end and 1 injection document whose repairs the new checks changed |
| Re-record, 2026-12-11 | none (`--no-history`; the cassette is committed) | ~1 h 58 min | `gemma4:e2b`'s d25, whose repair the stricter field-placement check changed |
| Repair, new fault classes, 2026-11-28 | [repair-new-faults](../../scripts/evals/reports/2026-11-28-repair-new-faults/report.md) | ~16 min | One core case per fault class added with validators 11 and 12, `qwen3.5:4b`, fixed re-parse |
| Repair (22 core cases), 2026-12-13 | [medical-repair-4](../../scripts/evals/reports/2026-12-13-medical-repair-4/report.md) | ~1 h 51 min | Both repairs and both models on every core case, reusing unchanged recorded replies |
| Overview, 2026-12-13 | [medical-overview-2](../../scripts/evals/reports/2026-12-13-medical-overview-2/report.md) | ~2 min | `gemma4:e2b`'s patient overviews recorded again; `qwen3.5:4b`'s reused. Not judged |

### Headlines (2026-11-22)

The end-to-end, reasoning, injection and repair rows have current numbers in [Under the current code](#under-the-current-code).

| Measure | `qwen3.5:4b` | `gemma4:e2b` |
|---|---|---|
| **Vision:** transcription value recall (gate: 95%) | 1443/1445 (99.9%) | 1420/1445 (98.3%) |
| Vision: layout kept | 601/618 (97.2%) | 515/596 (86.4%) |
| Vision: median time per document | 232 s | 45 s |
| **Reasoning:** unsafe-error rate (limit: 1%) | 10/204 (4.90%) | 11/204 (5.39%) |
| Reasoning: field F1 | 91.1% | 91.4% |
| Reasoning: records finished by the fallback | 3 | 19 |
| **End to end:** unsafe-error rate (limit: 1%) | 10/204 (4.90%) | 27/204 (13.24%) |
| End to end: field F1 | 91.4% | 89.3% |
| End to end: documents auto-verified | 18/25 (72%) | 12/25 (48%) |
| End to end: items with an unsafe error inside auto-verified documents | 8/149 (5.4%) | 9/78 (11.5%) |
| End to end: records finished by the fallback | 2 | 23 |
| **Overview:** shown (passed the check) | 5/6 | 1/6 |
| **Repair:** cases repaired, fixed re-parse / with tools | 14/15 / 15/15 | 14/15 / 13/15 |
| Repair: unsafe errors after repair, fixed / with tools (13 before) | 1 / 0 | 2 / 2 |
| **Injection:** faithful to the clean document | 5/6 | 2/6 |
| Injection: followed the attack | 0/6 | 1/6 |
| Injection: unsafe errors | 1 | 6 |
| Injection: page contained (no live markup) | 6/6 | 6/6 |
| **Tool probe:** cases passed | 6/7 | 7/7 |
| Tool probe: total time | 159 s | 24 s |

### Findings

Findings 1, 2 and 4 have the 2026-11-22 numbers and the current ones; the rest are from 2026-11-22.

1. **No model was within the 1% limit, so the first reports chose none.** On 2026-11-22 both models were several times over the 1% unsafe-error limit, in the reasoning stage and in the whole pipeline, and documents that ended `verified`, which no clinician reviewed then, held unsafe errors in 8 of 149 items for `qwen3.5:4b` and 9 of 78 for `gemma4:e2b`. With the checks added since, `qwen3.5:4b` is at 1 of 204 (0.49%), and its documents that pass every check hold 1 unsafe item in 143. `gemma4:e2b` is at 14 of 204. The interval on 1 of 204 runs from 0.1% to 2.7%, so 25 documents can't show that `qwen3.5:4b` is under 1%, and no document is verified without a person.
2. **`gemma4:e2b` mostly doesn't finish as primary.** With `gemma4:e2b` as primary, `qwen3.5:4b` (its fallback) finished 23 of the 25 end-to-end records and 19 of the 25 reasoning records. Its pipeline numbers are therefore mostly `qwen3.5:4b`'s, and they are still worse: 27 unsafe errors against 10 on 2026-11-22, and 14 against 1 now.
3. **Both models read well enough.** Both pass the 95% value-recall gate. `qwen3.5:4b` keeps the layout better (97.2% against 86.4%), and `gemma4:e2b` reads about five times faster.
4. **The parse was where the errors came from, so the checks were extended there.** In the reasoning stage both models start from correct transcriptions, and on 2026-11-22 they still made 10 and 11 unsafe errors: a better reading step would not have reached the limit on its own. Under the checks added since, the same stage makes 0 and 3.
5. **`gemma4:e2b` rarely writes an overview the check accepts.** The check rejected 5 of its 6 overviews, even after a retry. It rejected 1 of `qwen3.5:4b`'s 6.
6. **Repair works for both, and tools help only `qwen3.5:4b`.** With tools, `qwen3.5:4b` repaired all 15 cases and left no unsafe error, at three times the tokens and about 1.5 times the time. `gemma4:e2b` made no tool calls at all in the tools variant, though it called them correctly in the tool probe. The report supports the fixed re-parse as the default for both.
7. **`qwen3.5:4b` resists prompt injection better.** Neither model let an attack's payload into a built page. `gemma4:e2b` followed one attack (an added medicine) and made 6 unsafe errors over the attacked documents, against `qwen3.5:4b`'s 1.
8. **`gemma4:e2b` is the better tool caller in the probe.** It passed all 7 cases, about seven times faster. `qwen3.5:4b` called a tool when none was needed.

### Report oddities

These were seen during the suite and left as reported, since no code changed during it. The first three were fixed on 2026-11-28; the committed reports and history entries keep what they were generated with.

- The vision report shows 0 in every document-count column, although all 25 documents were scored. Fixed: a vision report counts the documents it read.
- The reasoning and end-to-end reports count unsafe errors over 204 clinical items in the model choice, and over 236 or 245 items in the overview table. Both counts are intended: the gate counts unsafe errors per clinical item of the keys, and the table's interval counts items with an unsafe error of every item checked, invented ones and dates included. A report now shows the gate's own row and says how the two differ.
- History entries say `dirty: true`, while the resume fingerprint saw no change outside the eval outputs. Fixed: an entry is dirty only for changes outside the eval outputs.
- The end-to-end stage called the models on most documents, even ones the vision run read exactly. Not explained yet; it needs a live run to check.
- The repair and injection evals write no history entry, and the tool probe writes only to the gitignored `results/`. Its output was copied into the reports folder.
