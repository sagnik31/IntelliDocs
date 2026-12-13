# Repair evals

A repair eval injects one fault that the checks catch into an answer key's parse, with the pages left as printed, and asks each model to repair it two ways: a fixed re-parse with the findings, and a repair with read-only tools. It counts the cases repaired and the unsafe errors left, and its verdict puts safety first. The medical eval's first runs are with the first live suite in [End-to-end evals](pipeline.md#under-the-current-code).

## Medical repair (2026-12-13)

`python -m evals.repair --live --subset core --variant both` sent each model the 22 core cases, one injected fault each that leaves an error finding, repaired with a fixed re-parse and again with tools ([report](../../scripts/evals/reports/2026-12-13-medical-repair-4/report.md)). It reused every recorded reply whose request hadn't changed: 86 model calls went live and 77 were reused. 38 of its 88 units had no recording, mostly the tool repairs, and one tool repair's input had changed; a scan with no model had predicted those 39. It took 1 h 51 min. A replay now reproduces the whole report but its times, and CI runs it. Intervals are 95% Wilson; the verdict compares model seconds per repair.

| | `qwen3.5:4b` fixed | `qwen3.5:4b` tools | `gemma4:e2b` fixed | `gemma4:e2b` tools |
|---|---|---|---|---|
| Cases repaired | 22/22 (85%-100%) | 22/22 (85%-100%) | 19/22 (67%-95%) | 20/22 (72%-97%) |
| Unsafe errors before / after | 19 / 1 | 19 / 1 | 19 / 5 | 19 / 2 |
| Tokens per repair | 3818 | 11294 | 3961 | 8108 |
| Model seconds per repair | 131.8 | 234.3 | 48.0 | 81.8 |

The first run's figures, on 15 cases, were 14/15 and 15/15 for `qwen3.5:4b`, and 14/15 and 13/15 for `gemma4:e2b`.

**`qwen3.5:4b` repaired every case both ways.** With tools it used about three times the tokens and 1.8 times the model time; 6 of its 41 tool calls asked for an item that doesn't exist. The report supports the fixed re-parse for it: under the verdict as it stands since 2026-12-13 (unsafe errors first, then cases repaired, then model seconds), both repairs left 1 unsafe error and repaired 22 cases, and tools were slower, 234.3 against 131.8 model seconds per repair.

**`gemma4:e2b` left the cut allergy text and the invented result unrepaired both ways,** and with the fixed re-parse also the swapped values. Each was left with its error finding still raised, so the document would go to review. In the tools variant it again made no tool call, yet repaired one case more and left fewer unsafe errors. Those better numbers come from the tools variant's prompt, not from tools, so the verdict, which since 2026-12-13 counts the tool repair only when the model made a tool call in it, supports the fixed re-parse for it: "the model made no tool call in the tools variant".

This is one run of 22 cases per model and variant. The default repair stays the fixed re-parse.

## Finance repair, second run (2026-12-12)

`python -m evals.repair --pack finance --live --subset core` sent each model the 14 core cases, one per fault the finance checks catch. Four of them are new: a party name that holds markup, a party name that is a label, a state that is a city, and a tax read without its rate. Each case was repaired with a fixed re-parse and again with tools ([report](../../scripts/evals/finance/reports/2026-12-12-finance-repair-3/report.md)). It took about 2 h 50 min, with every call live. A replay reproduces every count, rate and unsafe error in the report. It does not reproduce the verdict on `qwen3.5:4b`: the verdict compares seconds per repair, which the repair step measures by the clock, and a replay takes no time. Since 2026-12-13 the verdict compares the model seconds the recordings hold, which a replay carries too. Replayed that way, this run supports the fixed re-parse for both models, as its live report does: `qwen3.5:4b` 202.5 against 278.7 model seconds per repair, `gemma4:e2b` 75.3 against 115.4. Intervals are 95% Wilson.

| | `qwen3.5:4b` fixed | `qwen3.5:4b` tools | `gemma4:e2b` fixed | `gemma4:e2b` tools |
|---|---|---|---|---|
| Cases repaired | 14/14 (78%-100%) | 14/14 (78%-100%) | 13/14 (69%-99%) | 11/14 (52%-92%) |
| Unsafe errors before / after | 12 / 0 | 12 / 0 | 12 / 1 | 12 / 3 |
| Tokens per repair | 4696 | 12869 | 4803 | 8779 |
| Seconds per repair | 203 | 279 | 75 | 116 |

The first run's figures, on 10 cases, were 10/10 and 10/10 for `qwen3.5:4b`, and 8/10 and 7/10 for `gemma4:e2b`.

**`qwen3.5:4b` repaired every case both ways again,** including the four new ones. With tools it used about 2.7 times the tokens and 1.4 times the time. 12 of its 35 tool calls asked for an item that doesn't exist, often a page line's number given as an item id. The tool's reply now names the record's items, and the model went on to the right one. Six calls went past the limit on calls in one turn and were refused. The report supports the fixed re-parse for it.

**`gemma4:e2b` left the swapped GST heads unrepaired both ways,** and with tools also the unequal CGST and SGST and a line amount that is off. Each of those was left with its error findings still raised, so the invoice would go to review. The wrong tax amount it missed in the first run is now repaired both ways, on a different invoice. In the tools variant it again made no tool call.

Under the verdict as it stands since 2026-12-13 (a tool call needed, then unsafe errors first, then cases repaired, then model seconds), a replay still supports the fixed re-parse for both, with the same counts: `qwen3.5:4b` left no unsafe error and repaired 14 cases both ways, and tools were slower; `gemma4:e2b` made no tool call in the tools variant.

This is one run of 14 cases per model and variant.

## Finance repair (2026-12-11)

`python -m evals.repair --pack finance --live --subset core` sent each model the 10 core cases, one per fault the finance checks catch, injected into a key's parse with the pages left as printed. Each case was repaired with a fixed re-parse and again with tools ([report](../../scripts/evals/finance/reports/2026-12-11-finance-repair-2/report.md)). It took about 2 h. Its replies are committed under `scripts/evals/finance/cassettes/repair/`, and a replay gives the same repairs, tokens and tool calls; only the times differ. Intervals are 95% Wilson.

| | `qwen3.5:4b` fixed | `qwen3.5:4b` tools | `gemma4:e2b` fixed | `gemma4:e2b` tools |
|---|---|---|---|---|
| Cases repaired | 10/10 (72%-100%) | 10/10 (72%-100%) | 8/10 (49%-94%) | 7/10 (40%-89%) |
| Unsafe errors before / after | 9 / 0 | 9 / 0 | 9 / 3 | 9 / 3 |
| Tokens per repair | 4852 | 13019 | 4809 | 8130 |
| Seconds per repair | 195 | 292 | 69 | 104 |

**`qwen3.5:4b` repaired every case both ways, each on its first repair.** With tools it used about 2.7 times the tokens and 1.5 times the time for the same result; 15 of its 22 tool calls asked for an item that doesn't exist. The report supports the fixed re-parse for it.

**`gemma4:e2b` did not repair the swapped GST heads or the wrong tax amount either way, nor the unequal CGST and SGST with tools.** Each of those was re-parsed twice, then left for the fallback model with one or two unsafe errors still in the record and its error findings still raised, so it would go to review. In the tools variant it made no tool call at all, as in the medical repair eval. The report supports the fixed re-parse for it too. This is one run of ten cases a model, one case for each fault.
