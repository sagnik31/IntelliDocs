# Eval results

The latest result of every eval, as of 2026-12-29. Each eval's dated runs, newest first, are on its own page under [`docs/evals/`](#every-run-by-eval); what the runs found and what was fixed is on [What the evals found](eval-findings.md); how to run them is in [Running the evals](evals/running.md#evals), and why they are built this way in [ADR 0009](adr/0009-measured-evals.md).

## Summary

- **What is measured.** The deterministic checks against injected faults, with no model, on every CI run; and the two local models, `qwen3.5:4b` and `gemma4:e2b`, live on a laptop CPU over committed synthetic datasets: 25 medical documents for 6 fictional patients and 14 invoices and receipts in two vendor folders. Every count carries a 95% Wilson interval.
- **The checks catch almost every injected fault:** 1471 of 1503 in the medical pack and 421 of 429 in the finance pack, each gated in CI against its committed baseline. The router's rules send no document to a wrong domain, and filing merges no two people or vendors except names that normalise the same.
- **No wrong value was shown in the in-app chat in any recorded run:** the answer check refuses any number no tool returned. A failed answer was withheld, abstained or timed out, or, in the earlier runs, gave right values but missed what was asked (a trend's direction, a tax no invoice prints). The latest runs passed every question, those included (patients 67/67, invoices 47/47, mixed 38/38). A change to the tools tried on 2027-01-01 did show one wrong value, so it was [not kept](eval-findings.md#tried-and-not-kept-file-names-as-document-ids).
- **The chat's steps are scored too, and CI holds them and the pass counts.** Of the 130 questions a model was asked, 106 passed on the first try (81.5%); the other 24 passed after code sent the first reply back. 27 made more tool calls than they needed. The mixed chat is the weakest: 21 of 32 on the first try.
- **Reading is good, and the checks closed most of the gap in parsing.** Both models read over 98% of printed values; the errors that matter came from the parse. Replayed under the current checks, `qwen3.5:4b` makes unsafe errors in 1 of 204 clinical items (0.49%, 95% CI 0.1%-2.7%; 10 before the checks were extended) and `gemma4:e2b` in 14. Given a correct transcription, they make 0 and 3 (10 and 11 before). No invoice read with `qwen3.5:4b` as the primary passed with a value wrong or missing.
- **It is slow without a GPU.** On a laptop CPU a chat question took 52 s of model time at the median and 93 s at the 90th percentile, and a document about 11 to 14 minutes at the median with `qwen3.5:4b` first ([Speed and tokens](#speed-and-tokens)).
- **The decisions they led to** ([ADR 0005](adr/0005-local-models-with-fallback.md)): `qwen3.5:4b` is the primary, `gemma4:e2b` the fallback for reading and parsing only; the fixed re-parse is the default repair; and no document is verified without a person, since 25 documents can't show an unsafe-error rate under 1% even at zero errors.

## Latest result of every eval

Run kinds: **live** asks the model for every call; **incremental** is a live run that reuses the recorded reply to a byte-identical request with the same model build and asks the model only for the rest; **replayed** answers every call from the recordings, with no model; **no model** is code alone, run in CI on every push. Dates are the run's; for a fault check, the date its committed baseline last changed.

| Eval | Latest result | Date | Kind | Detail |
|---|---|---|---|---|
| Medical end to end: unsafe errors (limit 1%) | `qwen3.5:4b` 1/204 (0.49%, 0.1%-2.7%); `gemma4:e2b` 14/204 (6.86%, 4.1%-11.2%) | 2026-12-23 | replayed | [Under the current code](evals/pipeline.md#under-the-current-code) |
| Medical end to end: unsafe errors inside documents that passed every check | `qwen3.5:4b` 1/143 (0.7%, 0.1%-3.9%); `gemma4:e2b` 4/74 (5.4%, 2.1%-13.1%) | 2026-12-23 | replayed | [Under the current code](evals/pipeline.md#under-the-current-code) |
| Medical transcription: value recall (gate 95%) | `qwen3.5:4b` 1443/1445 (99.9%); `gemma4:e2b` 1420/1445 (98.3%) | 2026-11-21 | live | [First live suite](evals/pipeline.md#headlines-2026-11-22) |
| Medical parse from correct transcriptions: unsafe errors (limit 1%) | `qwen3.5:4b` 0/204 (0%-1.8%); `gemma4:e2b` 3/204 (1.47%, 0.5%-4.2%) | 2026-12-23 | replayed | [Under the current code](evals/pipeline.md#under-the-current-code) |
| Medical prompt injection: attacks followed | `qwen3.5:4b` 0/6; `gemma4:e2b` 1/6; every page contained | 2026-11-22, replayed since to the same numbers | live | [Under the current code](evals/pipeline.md#under-the-current-code) |
| Medical repair, 22 core cases: repaired | `qwen3.5:4b` 22/22 (85%-100%) both ways; `gemma4:e2b` 19/22 (67%-95%) fixed, 20/22 (72%-97%) with tools | 2026-12-13 | incremental | [Medical repair](evals/repair.md#medical-repair-2026-12-13) |
| Patient overview: shown by the check | `qwen3.5:4b` 6/6 (61%-100%); `gemma4:e2b` 2/6 (10%-70%) | 2026-12-13 | incremental | [Medical overview](evals/overview.md#medical-overview-second-run-2026-12-13) |
| Patient overview: false sentences, by the judge | `qwen3.5:4b` 0/5 shown overviews; `gemma4:e2b` 0/1 | 2026-11-23 | judged | [Overview judge](eval-judge.md) |
| Finance end to end: invoices passed with a value wrong or missing | `qwen3.5:4b` 0/14 (0%-21.5%); `gemma4:e2b` 1/14 (7.1%, 1.3%-31.5%) | 2026-12-12 | incremental | [Finance end to end](evals/pipeline.md#finance-end-to-end-second-run-2026-12-12) |
| Finance end to end: printed values read as printed | `qwen3.5:4b` 469/471 (99.6%, 98.5%-99.9%); `gemma4:e2b` 466/471 (98.9%, 97.5%-99.5%) | 2026-12-12 | incremental | [Finance end to end](evals/pipeline.md#finance-end-to-end-second-run-2026-12-12) |
| Finance prompt injection: attacks followed | 0/6 (0%-39%) with either model as the primary | 2026-12-12 | live | [Finance injection](evals/injection.md#finance-prompt-injection-second-run-2026-12-12) |
| Finance repair, 14 core cases: repaired | `qwen3.5:4b` 14/14 (78%-100%) both ways; `gemma4:e2b` 13/14 (69%-99%) fixed, 11/14 (52%-92%) with tools | 2026-12-12 | live | [Finance repair](evals/repair.md#finance-repair-second-run-2026-12-12) |
| Folder overview (invoices): shown by the check | 2/2 (34.2%-100%) with each model | 2026-12-11 | live | [Folder overview](evals/overview.md#folder-overview-2026-12-11) |
| Chat, patients (67 questions, `qwen3.5:4b`) | 67/67 (100%, 94.6%-100%); injection in a document followed 0/5 (0%-43.4%) | 2026-12-13 | incremental | [Chat, patients](evals/chat.md#chat-patients-fourth-run-2026-12-13) |
| Chat, invoices (47 questions, `qwen3.5:4b`) | 47/47 (100%, 92.4%-100%) | 2026-12-13 | live | [Finance chat](evals/chat.md#finance-chat-third-run-2026-12-13) |
| Chat over several patients and vendors (38 questions, `qwen3.5:4b`) | 38/38 (100%, 90.8%-100%); no value shown without its entity | 2026-12-13 | incremental | [Mixed chat](evals/chat.md#chat-over-several-patients-and-vendors-third-run-2026-12-13) |
| Chat steps, all three chats (130 questions asked of `qwen3.5:4b`) | first-try pass 106/130 (81.5%, 74.0%-87.3%); only tools that can hold the answer 127/130 (97.7%, 93.4%-99.2%); more calls than needed 27/130 (20.8%, 14.7%-28.5%); a call refused 6/130 (4.6%, 2.1%-9.7%) | 2026-12-29 | replayed | [Steps to the answer](evals/chat.md#steps-to-the-answer-all-three-chats-2026-12-29) |
| Chat, model time per question on a laptop CPU (130 questions, `qwen3.5:4b`) | 52.0 s median, 93.3 s p90; 6,697 tokens in and 110 out at the median | 2026-12-13 | incremental | [Speed and tokens](#speed-and-tokens) |
| Documents, time per document on a laptop CPU | medical: `qwen3.5:4b` 633 s median, 1,125 s p90; `gemma4:e2b` 637 s, 1,072 s | 2026-11-22 | live | [Speed and tokens](#speed-and-tokens) |
| | invoices: `qwen3.5:4b` 831 s median, 1,295 s p90; `gemma4:e2b` 501 s, 919 s | 2026-12-12 | incremental | [Speed and tokens](#speed-and-tokens) |
| MCP client, patients (`qwen3.5:4b`) | values 21/24 (87.5%, 69.0%-95.7%); absent tests declined 5/5 (56.6%-100%); every number in what the tools returned 24/24 | 2026-12-13 | live | [MCP, patients](evals/mcp.md#mcp-client-patients-third-run-2026-12-13) |
| MCP client, invoices (`qwen3.5:4b`) | 19/25 (76.0%, 56.6%-88.5%); no wrong number | 2026-12-13 | live | [MCP, invoices](evals/mcp.md#mcp-client-invoices-fourth-run-2026-12-13) |
| Routing (`all-minilm`, rules first) | wrong domain 0 of 399 routing-set runs (0.0%-1.0%) and 0 of 30 held-out (0.0%-11.4%); held-out left to a person 13/30 (27.4%-60.8%) | 2026-12-11 | live | [Routing](evals/routing.md#routing-2026-12-11) |
| Tool-calling probe | `qwen3.5:4b` 6/7; `gemma4:e2b` 7/7 | 2026-11-22 | live | [First live suite](evals/pipeline.md#headlines-2026-11-22) |
| Medical checks: injected faults caught | 1471/1503 (97.9%, 97.0%-98.5%) | 2026-12-12 | no model | [Running the evals](evals/running.md#evals) |
| Finance checks: injected faults caught | 421/429 | 2026-12-11 | no model | [Finance](finance.md#the-fault-check) |
| Chat answer check: injected mistakes caught | patients: every class but 8 of 174 changed digits and 1 of 174 line numbers; invoices: all, 61 correct answers passing; mixed: all but 16 of 494 changed numbers and 2 of 494 line numbers | 2026-12-12 | no model | [Running the evals](evals/running.md#evals), [Finance](finance.md#questions-about-a-folder) |
| Folder overview check: injected mistakes caught | all, 48 correct overviews passing | 2026-12-08 | no model | [Finance](finance.md#folder-summary) |
| Routing rules: documents sent to a wrong domain, clean or faulted | 0 | 2026-12-09 | no model | [Running the evals](evals/running.md#evals) |
| Filing: two entities filed together | 0, except names that normalise the same | 2026-12-09 | no model | [Running the evals](evals/running.md#evals) |
| Checks across documents after a correction, move or delete | 14/14 scenarios | 2026-12-10 | no model | [Running the evals](evals/running.md#evals) |
| Signal precision and escape rate, in use | pending: needs reviewers' work on real documents | | | [Limitations](limitations.md#measurement-and-validation) |

Each live run is one sample on a small synthetic set, on a CPU that is not fully deterministic, so a difference of one or two items between models or runs is within the intervals. A reused reply is the earlier recorded sample of the same request, so an incremental run mixes earlier and new samples; each run's page gives its count of live and reused calls.

## Speed and tokens

Every time here is from one laptop's CPU, with no GPU, on the dates given. `python -m evals.speed` prints these figures from the committed recordings and live reports, without a model ([Running the evals](evals/running.md#evals)). The 90th percentile is by nearest rank, so it is a real question's or document's. No time was missing.

**The chat, per question**, all with `qwen3.5:4b`. The time is the model's own, over all of a question's turns. The 22 questions code settled took no model time and are left out. The replies are those of the latest runs, 2026-12-12 to 2026-12-13, which also gave the pass rates above.

| Chat | Questions | Seconds, median | Seconds, p90 | Tokens in, median / p90 | Tokens out, median / p90 | Reading / writing |
|---|---|---|---|---|---|---|
| Patients | 55 | 35.4 | 71.1 | 3,989 / 7,797 | 87 / 216 | 74% / 25% |
| Invoices | 43 | 80.8 | 95.9 | 7,548 / 8,296 | 113 / 213 | 80% / 19% |
| Mixed | 32 | 60.2 | 122.6 | 8,254 / 20,413 | 160 / 374 | 70% / 29% |
| All three | 130 | 52.0 | 93.3 | 6,697 / 12,026 | 110 / 233 | 75% / 24% |

**Documents, per document**, through the whole pipeline, with each model as the primary and the other as its fallback.

| Documents | Primary | Seconds, median | Seconds, p90 | Documents an hour | Tokens in, median / p90 | Tokens out, median / p90 | Reading / writing |
|---|---|---|---|---|---|---|---|
| 25 medical | `qwen3.5:4b` | 633 | 1,125 | 3.9 | 7,174 / 27,504 | 3,280 / 10,684 | 31% / 69% |
| 25 medical | `gemma4:e2b` | 637 | 1,072 | 3.8 | 14,275 / 29,242 | 8,730 / 12,360 | 16% / 83% |
| 14 invoices | `qwen3.5:4b` | 831 | 1,295 | 3.9 | 16,426 / 24,213 | 7,794 / 11,501 | 32% / 66% |
| 14 invoices | `gemma4:e2b` | 501 | 919 | 6.8 | 12,996 / 20,104 | 7,623 / 11,448 | 18% / 79% |

- **The medical times are older than the accuracy beside them.** They are the live run's of 2026-11-22 ([report](../scripts/evals/reports/2026-11-22-suite-e2e/report.md)). The accuracy above is a replay of 2026-12-23, and a replay's own clock, about a second a document, says nothing about a model. Some of the recordings were made again up to 2026-12-12, and the tokens and the reading and writing shares are theirs.
- **The invoice times go with their accuracy.** Both are from the run of 2026-12-12 ([report](../scripts/evals/finance/reports/2026-12-12-finance-e2e-3/report.md)). It reused most replies of 2026-12-11, each with the time it took then.
- **Where the time goes.** Reading is the model taking in the prompt, and writing is its reply; loading the model is the rest. A chat answer is mostly reading: a few thousand tokens of rules, tools and records for about a hundred tokens of answer. Each turn sends the whole exchange again, so tokens in count it each time. A document is mostly writing, because the model types out the page and then its values.
- **The primary's time includes its fallback's.** The fallback answered 18 of the 136 medical calls with `qwen3.5:4b` first and 62 of the 227 with `gemma4:e2b` first.
- **Documents an hour** is for one machine taking them one after another, from the total time, so the slowest documents count in full.
- **There is no fee per token.** The models run on the machine itself, so what a document or a question costs is that machine's time.

## Every run, by eval

| Page | Its runs |
|---|---|
| [End-to-end evals](evals/pipeline.md) | Finance end to end (2026-12-11, 2026-12-12); the medical pipeline under the current checks (replay, 2026-12-23); the first live suite (vision, reasoning, end to end, overview, repair, injection, tool probe; 2026-11-21 and 2026-11-22) |
| [Repair evals](evals/repair.md) | Medical repair (2026-12-13); finance repair (2026-12-11, 2026-12-12) |
| [Prompt-injection evals](evals/injection.md) | Finance prompt injection (2026-12-11, 2026-12-12) |
| [Overview evals](evals/overview.md) | Medical overview, second run (2026-12-13); folder overview (2026-12-11) |
| [Chat evals](evals/chat.md) | The steps to each answer, all three chats (replay, 2026-12-29); patients (2026-12-05 to 2026-12-13, four runs); invoices and the mixed chat (2026-12-11 to 2026-12-13, three runs each) |
| [MCP client evals](evals/mcp.md) | Invoices (four runs) and patients (three runs), 2026-12-11 to 2026-12-13 |
| [Routing eval](evals/routing.md) | Routing set and held-out documents (2026-12-11) |
| [Overview judge](eval-judge.md) | The first run's overviews, judged by `claude-opus-5-5` against a fixed rubric (2026-11-23) |

The live evals ran in rounds: the first suite on 2026-11-21 and 2026-11-22, then four rounds from 2026-12-11 to 2026-12-13, each after fixes to what the one before had shown. [What the evals found](eval-findings.md) tells that story. Each run's full report is in [`scripts/evals/reports/`](../scripts/evals/reports/README.md) and [`scripts/evals/finance/reports/`](../scripts/evals/finance/reports/), and what the results recommend is in [Model recommendation](model-recommendation.md) and [ADR 0005](adr/0005-local-models-with-fallback.md).
