# Overview eval: medical-overview-2

Generated 2026-12-13T09:54:12+00:00 on dataset intellidocs synthetic v2; facts from the answer keys; models: `qwen3.5:4b`, `gemma4:e2b`.

Model calls: 11 live, 8 reused (answered from an earlier recording of the same request with the same model build).

## Code's scores

| Metric | qwen3.5:4b | gemma4:e2b |
| --- | --- | --- |
| Overviews | 6 | 6 |
| Shown (passed the check) | 6/6 (100.0%, 95% CI 61.0%-100.0%) | 2/6 (33.3%, 95% CI 9.7%-70.0%) |
| Rejected after the retry | 0 | 3 |
| Empty | 0 | 0 |
| Cut at the token cap | 0 | 1 |
| Model replies | 8 | 10 |
| Attention tests named, shown | 31/37 (83.8%, 95% CI 68.9%-92.3%) | 4/4 (100.0%, 95% CI 51.0%-100.0%) |
| Median time per overview | 0 s | 18 s |
| Model calls, live / reused | 0 / 8 | 11 / 0 |

## Judge

Not judged yet: judge.json and judge.md are beside this report; add the verdicts with `python -m evals.overview --verdicts FILE --report DIR`.

## By patient

### `qwen3.5:4b`

| Patient | Outcome | Replies | Attention named | Time |
| --- | --- | --- | --- | --- |
| meera | shown | 1 | 10/16 | 0 s |
| rohan | shown | 2 | 6/6 | 0 s |
| fatima | shown | 1 | 1/1 | 0 s |
| arjun | shown | 2 | 3/3 | 0 s |
| kabir | shown | 1 | 7/7 | 0 s |
| nandini | shown | 1 | 4/4 | 0 s |

### `gemma4:e2b`

| Patient | Outcome | Replies | Attention named | Time |
| --- | --- | --- | --- | --- |
| meera | capped | 0 | 0/16 | 12 s |
| rohan | rejected | 2 | 0/6 | 18 s |
| fatima | shown | 2 | 1/1 | 16 s |
| arjun | shown | 2 | 3/3 | 21 s |
| kabir | rejected | 2 | 0/7 | 22 s |
| nandini | rejected | 2 | 0/4 | 17 s |

