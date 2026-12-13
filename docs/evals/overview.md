# Overview evals

A summary's short overview is the one place a model writes free text that a person reads as it is. The overview eval builds each patient's or folder's facts by code, has each model write the overview with the app's own check and retry, and counts how many the check shows. A stronger model judged the first run's overviews against a fixed rubric; see [Overview judge](../eval-judge.md). The first run's numbers are with the first live suite in [End-to-end evals](pipeline.md#headlines-2026-11-22).

## Medical overview, second run (2026-12-13)

`python -m evals.overview --live` wrote each of the six patients' overviews with each model, from facts code computed from the answer keys ([report](../../scripts/evals/reports/2026-12-13-medical-overview-2/report.md)). Every `qwen3.5:4b` request matched its recording, so its 8 replies were reused; `gemma4:e2b`'s recordings had gone stale, and its 11 calls went to the model, in about 2 minutes. A replay now reproduces the report. A reused overview took no time in this run, so `qwen3.5:4b`'s times read 0 s. It has not been judged.

| | `qwen3.5:4b` | `gemma4:e2b` |
|---|---|---|
| Shown (passed the check) | 6/6 (61%-100%) | 2/6 (10%-70%) |
| Rejected after the retry | 0 | 3 |
| Cut at the 400-token cap | 0 | 1 |
| Attention tests named, shown | 31/37 | 4/4 |

The first live attempt stopped at `gemma4:e2b`'s first patient: its reply ran past the overview's 400-token cap, and the eval took that for no model answering. The app shows no overview then, and the eval now scores such a reply as cut at the cap and carries on (`3ddb74e`). The app never asks `gemma4:e2b` for an overview ([ADR 0013](../adr/0013-model-choice-after-the-first-live-evals.md)); this measures it as the fallback model, and it still rarely writes one the check accepts. This is one run of six overviews per model.

## Folder overview (2026-12-11)

`python -m evals.overview --pack finance --live` wrote the overview of each of the two synthetic folders with each model, against the development database's 14 processed invoices. It took about 4 minutes. Its replies are committed under `scripts/evals/finance/cassettes/overview/`.

| Model | Shown | Names the largest vendor | Gives the total |
|---|---|---|---|
| `qwen3.5:4b` | 2/2 (34.2%-100%) | 2/2 | 2/2 |
| `gemma4:e2b` | 2/2 (34.2%-100%) | 2/2 | 2/2 |

Every overview passed the check on its first attempt, with no number or word outside the folder's facts. A canary before this run had every number right but had texts rejected for the words "summary" and "contains"; those two words, and their forms, were added to the words an overview may use, and a wrong amount in such a sentence still fails. This is one run of four overviews on synthetic invoices.
