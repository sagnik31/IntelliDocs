# Finance eval: finance-e2e-3

Stage e2e, dataset intellidocs synthetic invoices v1, generated 2026-12-12T00:52:08+0530.

## qwen3.5:4b

- Documents: 14
- Classified correctly: 14/14 (100.0%)
- Printed values read correctly: 469/471 (99.6%) (1 read that the key doesn't hold)
- Routed where expected: 11/14 (78.6%)
- Expected signals raised: 8/8 (100.0%)
- Clean documents sent to review: 3
- Transcription: character error rate 0.01%, values found 470/471 (99.8%)

| Document | End | Expected | Signals | Expected signals | Fields |
|---|---|---|---|---|---|
| i01 | checks_passed | checks_passed | - | - | 40/40 |
| i02 | needs_review | checks_passed | LC-50 | - | 22/22 |
| i03 | checks_passed | checks_passed | - | - | 27/27 |
| i04 | needs_review | checks_passed | LC-44 | - | 98/99 |
| i05 | needs_review | checks_passed | LC-51 | - | 30/31 |
| i06 | checks_passed | checks_passed | - | - | 23/23 |
| i07 | needs_review | needs_review | LC-42 | LC-42 | 33/33 |
| i08 | needs_review | needs_review | LC-40 | LC-40 | 33/33 |
| i09 | needs_review | needs_review | LC-44 | LC-44 | 25/25 |
| i10 | needs_review | needs_review | LC-45 | LC-45 | 26/26 |
| i11 | needs_review | needs_review | LC-46 | LC-46 | 21/21 |
| i12 | checks_passed | checks_passed | - | - | 32/32 |
| i13 | needs_review | needs_review | LC-48 | LC-48 | 32/32 |
| i14 | needs_review | needs_review | LC-43, LC-45 | LC-43, LC-45 | 27/27 |

## gemma4:e2b

- Documents: 14
- Classified correctly: 14/14 (100.0%)
- Printed values read correctly: 466/471 (98.9%) (3 read that the key doesn't hold)
- Routed where expected: 13/14 (92.9%)
- Expected signals raised: 8/8 (100.0%)
- Clean documents sent to review: 1
- Transcription: character error rate 0.20%, values found 469/471 (99.6%)

| Document | End | Expected | Signals | Expected signals | Fields |
|---|---|---|---|---|---|
| i01 | checks_passed | checks_passed | - | - | 40/40 |
| i02 | checks_passed | checks_passed | - | - | 22/22 |
| i03 | checks_passed | checks_passed | - | - | 27/27 |
| i04 | checks_passed | checks_passed | - | - | 99/99 |
| i05 | checks_passed | checks_passed | - | - | 30/31 |
| i06 | needs_review | checks_passed | LC-51 | - | 21/23 |
| i07 | needs_review | needs_review | LC-42 | LC-42 | 33/33 |
| i08 | needs_review | needs_review | LC-40 | LC-40 | 32/33 |
| i09 | needs_review | needs_review | LC-44, LC-51 | LC-44 | 24/25 |
| i10 | needs_review | needs_review | LC-45 | LC-45 | 26/26 |
| i11 | needs_review | needs_review | LC-46 | LC-46 | 21/21 |
| i12 | checks_passed | checks_passed | - | - | 32/32 |
| i13 | needs_review | needs_review | LC-48 | LC-48 | 32/32 |
| i14 | needs_review | needs_review | LC-43, LC-45 | LC-43, LC-45 | 27/27 |
