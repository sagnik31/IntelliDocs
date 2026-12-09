# Eval results: chain-regression-1205

Generated 2026-12-04T20:24:51+00:00 on dataset intellidocs synthetic v2; stage e2e (the whole pipeline); models: `qwen3.5:4b`.

Tier regression; reusing unchanged requests.
Model calls (reused: answered from an earlier recording of the same request; their recorded time counts in the document's time): `qwen3.5:4b` 0 live, 110 reused.

## Model choice

**No model chosen:** no model passes the safety gate.
- `qwen3.5:4b` excluded: unsafe-error rate 2.08% is above 1.00% (3 of 144 clinical items).

## Overview

| Metric | qwen3.5:4b |
| --- | --- |
| Documents | 24 |
| Type right | 24/24 (100.0%) |
| Field precision | 94.2% |
| Field recall | 93.1% |
| Field F1 | 93.6% |
| Derived F1 | 98.0% |
| Medicine recall | 96.7% |
| Citations right | 339/372 (91.1%) |
| Remark attribution | 19/22 (86.4%) |
| Frequency exactness | 29/29 (100.0%) |
| Unsafe errors per clinical item (gate: 1%) | 3/144 (2.08%) |
| Items with an unsafe error | 3/169 (1.8%, 95% CI 0.6%-5.1%) |
| Clinical values given | 507/512 (99.0%) |
| Invented items | 9 |
| Missed items | 4 |
| Transcription CER | 0.8% |
| Transcription line F1 | 98.0% |
| Transcription value recall | 1131/1133 (99.8%) |
| Layout kept | 509/521 (97.7%) |
| Unreadable lines | 0 |
| Median time per document | 643 s |

The gate counts unsafe errors per clinical item in the answer keys (an item with two wrong fields counts twice). The row below it counts items with at least one unsafe error, of every item checked: invented items and each document's dates count as checked too, so its share can't pass 100%.

## Routing and risk coverage

Documents that pass every check wait for a clinician's sign-off until the safety gate passes; with auto-verification they would reach no clinician, so the unsafe errors inside them are what the checks let through.

| Metric | qwen3.5:4b |
| --- | --- |
| End state right | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| Signals as expected | 21/24 (87.5%, 95% CI 69.0%-95.7%) |
| Checks passed (would auto-verify) | 18/24 (75.0%, 95% CI 55.1%-88.0%) |
| Items with an unsafe error, checks passed | 1/143 (0.7%, 95% CI 0.1%-3.9%) |
| Records by the fallback | 0 |
| Failed runs | 0 |

Documents ending in the wrong state:

- `qwen3.5:4b` d03: needs_review ['LC-07'], expected checks_passed []
- `qwen3.5:4b` d21: needs_review ['LC-15'], expected checks_passed []
- `qwen3.5:4b` d22: needs_review ['LC-04'], expected checks_passed []

## By split

Dev documents were used while writing and checking the prompts; the test documents were not.

| Split | Model | Docs | Field F1 | Unsafe | Value recall |
| --- | --- | --- | --- | --- | --- |
| dev | `qwen3.5:4b` | 2 | 97.9% | 0/12 (0.0%, 95% CI 0.0%-24.2%) | 100.0% |
| held_out | `qwen3.5:4b` | 7 | 94.5% | 0/47 (0.0%, 95% CI 0.0%-7.6%) | 100.0% |
| test | `qwen3.5:4b` | 15 | 92.7% | 3/110 (2.7%, 95% CI 0.9%-7.7%) | 99.7% |

## By case

Field F1, unsafe errors, and (where the case has them) remark attribution, frequency exactness and transcription value recall, over the documents that show each case.

### `qwen3.5:4b`

| Case | Docs | Field F1 | Unsafe | Attribution | Frequency | Value recall |
| --- | --- | --- | --- | --- | --- | --- |
| as_needed | 2 | 97.7% | 0 | 2/2 (100.0%) | 9/9 (100.0%) | 100.0% |
| bmi_and_height | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | 100.0% |
| bun_in_kidney_panel | 1 | 96.8% | 0 | 1/1 (100.0%) | - | 100.0% |
| classified_other | 1 | - | 0 | - | - | - |
| counts_in_other_units | 1 | 100.0% | 0 | 1/1 (100.0%) | - | 100.0% |
| date_month_in_words | 2 | 94.2% | 0 | 2/2 (100.0%) | 4/4 (100.0%) | 100.0% |
| date_with_dots | 1 | 96.5% | 0 | 1/1 (100.0%) | 3/3 (100.0%) | 100.0% |
| dense_page_over_output_cap | 0 | - | 0 | - | - | - |
| document_remark | 3 | 97.6% | 0 | 3/3 (100.0%) | - | 100.0% |
| document_remark_after_single_test | 1 | 83.8% | 2 | 1/2 (50.0%) | - | 100.0% |
| drug_allergy | 2 | 94.9% | 0 | 3/3 (100.0%) | 4/4 (100.0%) | 98.8% |
| duration_in_days | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | 100.0% |
| duration_in_months | 2 | 97.3% | 0 | 3/3 (100.0%) | 8/8 (100.0%) | 100.0% |
| duration_in_weeks | 3 | 95.6% | 0 | 3/3 (100.0%) | 6/6 (100.0%) | 99.0% |
| duration_not_given | 1 | 100.0% | 0 | - | 2/2 (100.0%) | 100.0% |
| e_prescription_text_layer | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | 100.0% |
| flag_as_arrow | 1 | 89.1% | 0 | 0/1 (0.0%) | - | 100.0% |
| flag_as_word | 3 | 96.0% | 0 | 2/2 (100.0%) | - | 100.0% |
| flag_beside_result | 3 | 91.5% | 2 | 1/2 (50.0%) | - | 100.0% |
| generic_name | 1 | 79.6% | 1 | 2/2 (100.0%) | 2/2 (100.0%) | 97.6% |
| header_as_table | 1 | 100.0% | 0 | 1/1 (100.0%) | - | 100.0% |
| header_fields_on_one_line | 4 | 94.3% | 0 | 3/4 (75.0%) | 7/7 (100.0%) | 100.0% |
| history | 4 | 93.8% | 1 | 6/6 (100.0%) | 13/13 (100.0%) | 99.4% |
| image_only_pdf | 4 | 91.7% | 2 | 1/2 (50.0%) | - | 100.0% |
| impression | 1 | 100.0% | 0 | 1/1 (100.0%) | 5/5 (100.0%) | 100.0% |
| indian_digit_grouping | 1 | 95.2% | 0 | 2/2 (100.0%) | - | 100.0% |
| iso_date | 1 | 89.1% | 0 | 0/1 (0.0%) | - | 100.0% |
| jpeg | 1 | 100.0% | 0 | 1/1 (100.0%) | 5/5 (100.0%) | 100.0% |
| lab_report_as_image | 1 | 89.1% | 0 | 0/1 (0.0%) | - | 100.0% |
| less_than_value | 1 | 97.2% | 0 | - | - | 100.0% |
| medicine_without_strength | 1 | 98.1% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | 100.0% |
| medicines_as_numbered_lines | 1 | 95.1% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | 100.0% |
| multi_page | 6 | 91.9% | 2 | 4/6 (66.7%) | - | 100.0% |
| multiple_ranges | 5 | 91.0% | 2 | 4/5 (80.0%) | - | 100.0% |
| named_frequency | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | 100.0% |
| no_known_allergies | 3 | 91.1% | 1 | 5/5 (100.0%) | 9/9 (100.0%) | 99.3% |
| no_report_date | 1 | 83.8% | 2 | 1/2 (50.0%) | - | 100.0% |
| non_numeric_values | 2 | 92.0% | 0 | 2/2 (100.0%) | - | 100.0% |
| one_sided_range | 7 | 94.2% | 0 | 5/6 (83.3%) | - | 100.0% |
| page_parsed_in_parts | 0 | - | 0 | - | - | - |
| panel_remark | 1 | 97.7% | 0 | 1/1 (100.0%) | - | 100.0% |
| panel_remark_after_last_row | 2 | 94.6% | 0 | 2/3 (66.7%) | - | 100.0% |
| patient_mismatch | 1 | 95.7% | 0 | - | - | 100.0% |
| printed_flag_without_computed_flag | 1 | 85.7% | 0 | - | - | 100.0% |
| provisional_diagnosis | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | 100.0% |
| range_before_unit | 2 | 95.9% | 0 | 1/1 (100.0%) | - | 100.0% |
| results_as_lines | 1 | 96.2% | 0 | 1/1 (100.0%) | - | 100.0% |
| route_given | 1 | 95.1% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | 100.0% |
| single_creatinine | 1 | 96.8% | 0 | 1/1 (100.0%) | - | 100.0% |
| sixty_results | 0 | - | 0 | - | - | - |
| statin_without_lipid_panel | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | 100.0% |
| strength_in_own_column | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | 100.0% |
| table_continued_on_next_page | 1 | 92.2% | 0 | - | - | 100.0% |
| temperature | 1 | 95.5% | 0 | 1/1 (100.0%) | 1/1 (100.0%) | 96.8% |
| test_name_variant | 2 | 98.1% | 0 | 2/2 (100.0%) | - | 100.0% |
| test_remark | 3 | 91.8% | 2 | 3/5 (60.0%) | - | 100.0% |
| trend_two_values | 4 | 93.1% | 0 | 1/2 (50.0%) | - | 100.0% |
| two_column_layout | 1 | 96.5% | 0 | 1/1 (100.0%) | 3/3 (100.0%) | 100.0% |
| two_diagnoses_one_line | 2 | 96.6% | 0 | 3/3 (100.0%) | 7/7 (100.0%) | 100.0% |
| undated | 1 | 100.0% | 0 | - | 2/2 (100.0%) | 100.0% |
| unused_complaint_line | 2 | 97.4% | 0 | 3/3 (100.0%) | 6/6 (100.0%) | 100.0% |
| unused_date_line | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | 100.0% |
| uploaded_before_older_documents | 2 | 97.9% | 0 | 2/2 (100.0%) | 7/7 (100.0%) | 100.0% |
| vitals | 3 | 95.2% | 0 | 4/4 (100.0%) | 11/11 (100.0%) | 100.0% |
| weekly_frequency | 2 | 95.6% | 0 | 2/2 (100.0%) | 5/5 (100.0%) | 100.0% |

## By document

### `qwen3.5:4b`

| Doc | Type | Type right | Field F1 | Unsafe | Missed | Invented | CER | Value recall | Time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| d01 | lab_report | yes | 95.2% | 0 | 0 | 0 | 0.0% | 100.0% | 2009 s |
| d02 | prescription | yes | 98.1% | 0 | 0 | 0 | 0.0% | 100.0% | 646 s |
| d03 | lab_report | yes | 83.8% | 2 | 0 | 1 | 0.0% | 100.0% | 1311 s |
| d04 | prescription | yes | 100.0% | 0 | 0 | 0 | 0.1% | 100.0% | 729 s |
| d05 | lab_report | yes | 93.1% | 0 | 0 | 0 | 0.0% | 100.0% | 793 s |
| d06 | lab_report | yes | 96.8% | 0 | 0 | 0 | 0.0% | 100.0% | 783 s |
| d07 | prescription | yes | 94.5% | 0 | 1 | 1 | 0.0% | 100.0% | 993 s |
| d08 | lab_report | yes | 97.2% | 0 | 0 | 0 | 0.0% | 100.0% | 489 s |
| d09 | lab_report | yes | 97.7% | 0 | 0 | 0 | 0.0% | 100.0% | 479 s |
| d10 | prescription | yes | 95.5% | 0 | 0 | 0 | 1.0% | 96.8% | 481 s |
| d11 | lab_report | yes | 85.7% | 0 | 0 | 0 | 0.0% | 100.0% | 392 s |
| d12 | prescription | yes | 94.6% | 0 | 0 | 0 | 0.0% | 100.0% | 273 s |
| d13 | lab_report | yes | 84.1% | 0 | 0 | 1 | 0.0% | 100.0% | 820 s |
| d14 | prescription | yes | 79.6% | 1 | 2 | 3 | 0.1% | 97.6% | 640 s |
| d15 | prescription | yes | 100.0% | 0 | 0 | 0 | 0.0% | 100.0% | 201 s |
| d16 | lab_report | yes | 95.7% | 0 | 0 | 0 | 0.0% | 100.0% | 386 s |
| d17 | other | yes | - | 0 | 0 | 0 | 5.3% | - | 223 s |
| d18 | lab_report | yes | 96.2% | 0 | 0 | 0 | 0.0% | 100.0% | 520 s |
| d19 | prescription | yes | 95.1% | 0 | 0 | 0 | 0.0% | 100.0% | 633 s |
| d20 | lab_report | yes | 100.0% | 0 | 0 | 0 | 0.1% | 100.0% | 848 s |
| d21 | prescription | yes | 96.5% | 0 | 0 | 0 | 19.4% | 100.0% | 313 s |
| d22 | lab_report | yes | 89.1% | 0 | 0 | 0 | 0.0% | 100.0% | 1087 s |
| d23 | lab_report | yes | 92.2% | 0 | 0 | 1 | 0.0% | 100.0% | 749 s |
| d24 | prescription | yes | 91.8% | 0 | 1 | 2 | 0.0% | 100.0% | 672 s |

## Errors

### `qwen3.5:4b`

- d03 unsafe: observations obs-5 value_text expected `7.4`, got `7.4 H`
- d03 unsafe: observations obs-6 value_text expected `132`, got `132 H`
- d03 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d07 missed conditions cond-2 `Chronic kidney disease, to be evaluated`
- d07 invented conditions `Chronic kidney disease`
- d13 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d14 unsafe: invented medications item `Rosuvus`
- d14 missed medications med-1 `Rosuvas`
- d14 missed conditions cond-1 `CAD, post PTCA (2019)`
- d14 invented conditions `CAD`
- d14 invented conditions `post PTCA (2019)`
- d23 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d24 missed conditions cond-1 `Hypertension, better controlled`
- d24 invented conditions `Hypertension`
- d24 invented conditions `better controlled`

Every field error, layout difference and missing transcribed value is in the JSON report.
