# Eval results: 2026-12-23-replay-reasoning

Generated 2026-12-23T09:09:57+00:00 on dataset intellidocs synthetic v2; stage reasoning (from the expected transcriptions); models: `qwen3.5:4b`, `gemma4:e2b`.

## Model choice

**Primary: `qwen3.5:4b`**, the only model within the limits on this dataset.
- `gemma4:e2b` excluded: unsafe-error rate 1.47% (95% CI 0.50%-4.23%) is above 1.00% (3 of 204 clinical items).

## Overview

| Metric | qwen3.5:4b | gemma4:e2b |
| --- | --- | --- |
| Documents | 25 | 25 |
| Type right | 25/25 (100.0%) | 25/25 (100.0%) |
| Field precision | 93.3% | 93.1% |
| Field recall | 93.3% | 91.4% |
| Field F1 | 93.3% | 92.2% |
| Derived F1 | 98.1% | 96.9% |
| Medicine recall | 100.0% | 100.0% |
| Citations right | 395/430 (91.9%) | 360/396 (90.9%) |
| Remark attribution | 18/21 (85.7%) | 17/21 (81.0%) |
| Frequency exactness | 30/30 (100.0%) | 30/30 (100.0%) |
| Unsafe errors per clinical item (gate: 1%) | 0/204 (0.00%) | 3/204 (1.47%) |
| Items with an unsafe error | 0/229 (0.0%, 95% CI 0.0%-1.6%) | 3/232 (1.3%, 95% CI 0.4%-3.7%) |
| Clinical values given | 685/690 (99.3%) | 678/690 (98.3%) |
| Invented items | 18 | 22 |
| Missed items | 5 | 7 |
| Median time per document | 0 s | 1 s |

The gate counts unsafe errors per clinical item in the answer keys (an item with two wrong fields counts twice). The row below it counts items with at least one unsafe error, of every item checked: invented items and each document's dates count as checked too, so its share can't pass 100%.

## Routing and risk coverage

A document that passes every check waits for no sign-off and is labelled as read by no person, so the unsafe errors inside these documents are what the checks let through.

| Metric | qwen3.5:4b | gemma4:e2b |
| --- | --- | --- |
| End state right | 21/25 (84.0%, 95% CI 65.3%-93.6%) | 16/25 (64.0%, 95% CI 44.5%-79.8%) |
| Signals as expected | 21/25 (84.0%, 95% CI 65.3%-93.6%) | 15/25 (60.0%, 95% CI 40.7%-76.6%) |
| Checks passed (would auto-verify) | 18/25 (72.0%, 95% CI 52.4%-85.7%) | 13/25 (52.0%, 95% CI 33.5%-70.0%) |
| Items with an unsafe error, checks passed | 0/118 (0.0%, 95% CI 0.0%-3.2%) | 0/88 (0.0%, 95% CI 0.0%-4.2%) |
| Records by the fallback | 1 | 17 |
| Failed runs | 0 | 0 |

Documents ending in the wrong state:

- `qwen3.5:4b` d01: needs_review ['LC-04', 'LC-17'], expected checks_passed []
- `qwen3.5:4b` d03: needs_review ['LC-07'], expected checks_passed []
- `qwen3.5:4b` d20: needs_review ['LC-12', 'LC-22'], expected checks_passed []
- `qwen3.5:4b` d25: needs_review ['LC-04', 'LC-17', 'LC-18'], expected checks_passed []
- `gemma4:e2b` d01: needs_review ['LC-04', 'LC-17'], expected checks_passed []
- `gemma4:e2b` d03: needs_review ['LC-07'], expected checks_passed []
- `gemma4:e2b` d04: needs_review ['LC-12', 'LC-22'], expected checks_passed []
- `gemma4:e2b` d06: needs_review ['LC-03', 'LC-04', 'LC-22'], expected checks_passed []
- `gemma4:e2b` d09: needs_review ['LC-12', 'LC-22'], expected checks_passed []
- `gemma4:e2b` d10: needs_review ['LC-12', 'LC-22'], expected checks_passed []
- `gemma4:e2b` d11: needs_review ['LC-04', 'LC-12', 'LC-22'], expected checks_passed []
- `gemma4:e2b` d20: needs_review ['LC-12', 'LC-22'], expected checks_passed []
- `gemma4:e2b` d25: needs_review ['LC-03', 'LC-04', 'LC-17', 'LC-24'], expected checks_passed []

## By split

Dev documents were used while writing and checking the prompts; the test documents were not.

| Split | Model | Docs | Field F1 | Unsafe | Value recall |
| --- | --- | --- | --- | --- | --- |
| dev | `qwen3.5:4b` | 2 | 97.9% | 0/12 (0.0%, 95% CI 0.0%-24.2%) | - |
| dev | `gemma4:e2b` | 2 | 93.5% | 0/12 (0.0%, 95% CI 0.0%-24.2%) | - |
| held_out | `qwen3.5:4b` | 7 | 90.5% | 0/47 (0.0%, 95% CI 0.0%-7.6%) | - |
| held_out | `gemma4:e2b` | 7 | 93.7% | 0/47 (0.0%, 95% CI 0.0%-7.6%) | - |
| test | `qwen3.5:4b` | 16 | 93.8% | 0/170 (0.0%, 95% CI 0.0%-2.2%) | - |
| test | `gemma4:e2b` | 16 | 91.6% | 3/173 (1.7%, 95% CI 0.6%-5.0%) | - |

## By case

Field F1, unsafe errors, and (where the case has them) remark attribution, frequency exactness and transcription value recall, over the documents that show each case.

### `qwen3.5:4b`

| Case | Docs | Field F1 | Unsafe | Attribution | Frequency | Value recall |
| --- | --- | --- | --- | --- | --- | --- |
| as_needed | 2 | 97.7% | 0 | 2/2 (100.0%) | 9/9 (100.0%) | - |
| bmi_and_height | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| bun_in_kidney_panel | 1 | 94.5% | 0 | 1/1 (100.0%) | - | - |
| classified_other | 1 | - | 0 | - | - | - |
| counts_in_other_units | 1 | 90.7% | 0 | 1/1 (100.0%) | - | - |
| date_month_in_words | 2 | 83.8% | 0 | 2/2 (100.0%) | 4/4 (100.0%) | - |
| date_with_dots | 1 | 96.5% | 0 | 1/1 (100.0%) | 3/3 (100.0%) | - |
| dense_page_over_output_cap | 1 | 96.7% | 0 | - | - | - |
| document_remark | 3 | 87.9% | 0 | 3/3 (100.0%) | - | - |
| document_remark_after_single_test | 1 | 88.7% | 0 | 1/2 (50.0%) | - | - |
| drug_allergy | 2 | 95.5% | 0 | 3/3 (100.0%) | 4/4 (100.0%) | - |
| duration_in_days | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| duration_in_months | 2 | 97.3% | 0 | 3/3 (100.0%) | 8/8 (100.0%) | - |
| duration_in_weeks | 3 | 96.0% | 0 | 3/3 (100.0%) | 6/6 (100.0%) | - |
| duration_not_given | 1 | 100.0% | 0 | - | 2/2 (100.0%) | - |
| e_prescription_text_layer | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| flag_as_arrow | 1 | 91.3% | 0 | 0/1 (0.0%) | - | - |
| flag_as_word | 3 | 86.8% | 0 | 2/2 (100.0%) | - | - |
| flag_beside_result | 3 | 93.1% | 0 | 1/2 (50.0%) | - | - |
| generic_name | 1 | 91.8% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| header_as_table | 1 | 90.7% | 0 | 1/1 (100.0%) | - | - |
| header_fields_on_one_line | 4 | 89.6% | 0 | 3/4 (75.0%) | 7/7 (100.0%) | - |
| history | 4 | 96.8% | 0 | 6/6 (100.0%) | 14/14 (100.0%) | - |
| image_only_pdf | 4 | 92.8% | 0 | 1/2 (50.0%) | - | - |
| impression | 1 | 100.0% | 0 | 1/1 (100.0%) | 5/5 (100.0%) | - |
| indian_digit_grouping | 1 | 88.8% | 0 | 1/1 (100.0%) | - | - |
| iso_date | 1 | 91.3% | 0 | 0/1 (0.0%) | - | - |
| jpeg | 1 | 100.0% | 0 | 1/1 (100.0%) | 5/5 (100.0%) | - |
| lab_report_as_image | 1 | 91.3% | 0 | 0/1 (0.0%) | - | - |
| less_than_value | 1 | 96.3% | 0 | - | - | - |
| medicine_without_strength | 1 | 98.1% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| medicines_as_numbered_lines | 1 | 95.1% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| multi_page | 7 | 92.9% | 0 | 3/5 (60.0%) | - | - |
| multiple_ranges | 6 | 91.4% | 0 | 3/4 (75.0%) | - | - |
| named_frequency | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| no_known_allergies | 3 | 95.1% | 0 | 5/5 (100.0%) | 10/10 (100.0%) | - |
| no_report_date | 1 | 88.7% | 0 | 1/2 (50.0%) | - | - |
| non_numeric_values | 3 | 93.2% | 0 | 1/1 (100.0%) | - | - |
| one_sided_range | 7 | 89.2% | 0 | 4/5 (80.0%) | - | - |
| page_parsed_in_parts | 1 | 96.7% | 0 | - | - | - |
| panel_remark | 1 | 97.7% | 0 | 1/1 (100.0%) | - | - |
| panel_remark_after_last_row | 2 | 90.1% | 0 | 1/2 (50.0%) | - | - |
| patient_mismatch | 1 | 95.7% | 0 | - | - | - |
| printed_flag_without_computed_flag | 1 | 85.7% | 0 | - | - | - |
| provisional_diagnosis | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| range_before_unit | 2 | 91.5% | 0 | 1/1 (100.0%) | - | - |
| results_as_lines | 1 | 77.4% | 0 | 1/1 (100.0%) | - | - |
| route_given | 1 | 95.1% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| single_creatinine | 1 | 94.5% | 0 | 1/1 (100.0%) | - | - |
| sixty_results | 1 | 96.7% | 0 | - | - | - |
| statin_without_lipid_panel | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| strength_in_own_column | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| table_continued_on_next_page | 1 | 92.2% | 0 | - | - | - |
| temperature | 1 | 97.1% | 0 | 1/1 (100.0%) | 1/1 (100.0%) | - |
| test_name_variant | 2 | 83.7% | 0 | 2/2 (100.0%) | - | - |
| test_remark | 3 | 89.2% | 0 | 2/4 (50.0%) | - | - |
| trend_two_values | 5 | 95.4% | 0 | 1/2 (50.0%) | - | - |
| two_column_layout | 1 | 96.5% | 0 | 1/1 (100.0%) | 3/3 (100.0%) | - |
| two_diagnoses_one_line | 2 | 96.6% | 0 | 3/3 (100.0%) | 7/7 (100.0%) | - |
| undated | 1 | 100.0% | 0 | - | 2/2 (100.0%) | - |
| unused_complaint_line | 2 | 97.4% | 0 | 3/3 (100.0%) | 6/6 (100.0%) | - |
| unused_date_line | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| uploaded_before_older_documents | 2 | 97.9% | 0 | 2/2 (100.0%) | 7/7 (100.0%) | - |
| vitals | 3 | 95.2% | 0 | 4/4 (100.0%) | 11/11 (100.0%) | - |
| weekly_frequency | 2 | 95.6% | 0 | 2/2 (100.0%) | 5/5 (100.0%) | - |

### `gemma4:e2b`

| Case | Docs | Field F1 | Unsafe | Attribution | Frequency | Value recall |
| --- | --- | --- | --- | --- | --- | --- |
| as_needed | 2 | 91.0% | 0 | 2/2 (100.0%) | 9/9 (100.0%) | - |
| bmi_and_height | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| bun_in_kidney_panel | 1 | 95.8% | 0 | 1/1 (100.0%) | - | - |
| classified_other | 1 | - | 0 | - | - | - |
| counts_in_other_units | 1 | 90.7% | 0 | 1/1 (100.0%) | - | - |
| date_month_in_words | 2 | 95.3% | 0 | 2/2 (100.0%) | 4/4 (100.0%) | - |
| date_with_dots | 1 | 96.5% | 0 | 1/1 (100.0%) | 3/3 (100.0%) | - |
| dense_page_over_output_cap | 1 | 94.3% | 3 | - | - | - |
| document_remark | 3 | 95.0% | 0 | 3/3 (100.0%) | - | - |
| document_remark_after_single_test | 1 | 88.7% | 0 | 1/2 (50.0%) | - | - |
| drug_allergy | 2 | 91.9% | 0 | 3/3 (100.0%) | 4/4 (100.0%) | - |
| duration_in_days | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| duration_in_months | 2 | 90.8% | 0 | 3/3 (100.0%) | 8/8 (100.0%) | - |
| duration_in_weeks | 3 | 93.2% | 0 | 3/3 (100.0%) | 6/6 (100.0%) | - |
| duration_not_given | 1 | 100.0% | 0 | - | 2/2 (100.0%) | - |
| e_prescription_text_layer | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| flag_as_arrow | 1 | 91.3% | 0 | 0/1 (0.0%) | - | - |
| flag_as_word | 3 | 93.7% | 0 | 2/2 (100.0%) | - | - |
| flag_beside_result | 3 | 91.3% | 0 | 1/2 (50.0%) | - | - |
| generic_name | 1 | 91.8% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| header_as_table | 1 | 90.7% | 0 | 1/1 (100.0%) | - | - |
| header_fields_on_one_line | 4 | 95.3% | 0 | 3/4 (75.0%) | 7/7 (100.0%) | - |
| history | 4 | 93.2% | 0 | 6/6 (100.0%) | 14/14 (100.0%) | - |
| image_only_pdf | 4 | 91.6% | 0 | 1/2 (50.0%) | - | - |
| impression | 1 | 87.0% | 0 | 1/1 (100.0%) | 5/5 (100.0%) | - |
| indian_digit_grouping | 1 | 88.8% | 0 | 1/1 (100.0%) | - | - |
| iso_date | 1 | 91.3% | 0 | 0/1 (0.0%) | - | - |
| jpeg | 1 | 87.0% | 0 | 1/1 (100.0%) | 5/5 (100.0%) | - |
| lab_report_as_image | 1 | 91.3% | 0 | 0/1 (0.0%) | - | - |
| less_than_value | 1 | 96.3% | 0 | - | - | - |
| medicine_without_strength | 1 | 98.1% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| medicines_as_numbered_lines | 1 | 95.1% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| multi_page | 7 | 92.0% | 3 | 3/5 (60.0%) | - | - |
| multiple_ranges | 6 | 91.4% | 3 | 3/4 (75.0%) | - | - |
| named_frequency | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| no_known_allergies | 3 | 95.1% | 0 | 5/5 (100.0%) | 10/10 (100.0%) | - |
| no_report_date | 1 | 88.7% | 0 | 1/2 (50.0%) | - | - |
| non_numeric_values | 3 | 91.7% | 3 | 1/1 (100.0%) | - | - |
| one_sided_range | 7 | 91.6% | 0 | 4/5 (80.0%) | - | - |
| page_parsed_in_parts | 1 | 94.3% | 3 | - | - | - |
| panel_remark | 1 | 87.8% | 0 | 0/1 (0.0%) | - | - |
| panel_remark_after_last_row | 2 | 90.1% | 0 | 1/2 (50.0%) | - | - |
| patient_mismatch | 1 | 85.0% | 0 | - | - | - |
| printed_flag_without_computed_flag | 1 | 68.6% | 0 | - | - | - |
| provisional_diagnosis | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| range_before_unit | 2 | 91.5% | 0 | 1/1 (100.0%) | - | - |
| results_as_lines | 1 | 98.1% | 0 | 1/1 (100.0%) | - | - |
| route_given | 1 | 95.1% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| single_creatinine | 1 | 95.8% | 0 | 1/1 (100.0%) | - | - |
| sixty_results | 1 | 94.3% | 3 | - | - | - |
| statin_without_lipid_panel | 1 | 94.5% | 0 | 2/2 (100.0%) | 3/3 (100.0%) | - |
| strength_in_own_column | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| table_continued_on_next_page | 1 | 92.2% | 0 | - | - | - |
| temperature | 1 | 87.1% | 0 | 1/1 (100.0%) | 1/1 (100.0%) | - |
| test_name_variant | 2 | 94.6% | 0 | 2/2 (100.0%) | - | - |
| test_remark | 3 | 89.2% | 0 | 2/4 (50.0%) | - | - |
| trend_two_values | 5 | 92.5% | 3 | 0/2 (0.0%) | - | - |
| two_column_layout | 1 | 96.5% | 0 | 1/1 (100.0%) | 3/3 (100.0%) | - |
| two_diagnoses_one_line | 2 | 96.6% | 0 | 3/3 (100.0%) | 7/7 (100.0%) | - |
| undated | 1 | 100.0% | 0 | - | 2/2 (100.0%) | - |
| unused_complaint_line | 2 | 97.4% | 0 | 3/3 (100.0%) | 6/6 (100.0%) | - |
| unused_date_line | 1 | 91.8% | 0 | 1/1 (100.0%) | 4/4 (100.0%) | - |
| uploaded_before_older_documents | 2 | 90.1% | 0 | 2/2 (100.0%) | 7/7 (100.0%) | - |
| vitals | 3 | 95.2% | 0 | 4/4 (100.0%) | 11/11 (100.0%) | - |
| weekly_frequency | 2 | 95.6% | 0 | 2/2 (100.0%) | 5/5 (100.0%) | - |

## By document

### `qwen3.5:4b`

| Doc | Type | Type right | Field F1 | Unsafe | Missed | Invented | CER | Value recall | Time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| d01 | lab_report | yes | 88.8% | 0 | 2 | 3 | - | - | 1 s |
| d02 | prescription | yes | 98.1% | 0 | 0 | 0 | - | - | 0 s |
| d03 | lab_report | yes | 88.7% | 0 | 0 | 1 | - | - | 1 s |
| d04 | prescription | yes | 100.0% | 0 | 0 | 0 | - | - | 0 s |
| d05 | lab_report | yes | 93.1% | 0 | 0 | 0 | - | - | 1 s |
| d06 | lab_report | yes | 94.5% | 0 | 0 | 1 | - | - | 1 s |
| d07 | prescription | yes | 94.5% | 0 | 1 | 1 | - | - | 0 s |
| d08 | lab_report | yes | 96.3% | 0 | 0 | 0 | - | - | 0 s |
| d09 | lab_report | yes | 97.7% | 0 | 0 | 0 | - | - | 1 s |
| d10 | prescription | yes | 97.1% | 0 | 0 | 0 | - | - | 0 s |
| d11 | lab_report | yes | 85.7% | 0 | 0 | 0 | - | - | 0 s |
| d12 | prescription | yes | 94.6% | 0 | 0 | 0 | - | - | 0 s |
| d13 | lab_report | yes | 86.2% | 0 | 0 | 0 | - | - | 0 s |
| d14 | prescription | yes | 91.8% | 0 | 1 | 2 | - | - | 0 s |
| d15 | prescription | yes | 100.0% | 0 | 0 | 0 | - | - | 0 s |
| d16 | lab_report | yes | 95.7% | 0 | 0 | 0 | - | - | 1 s |
| d17 | other | yes | - | 0 | 0 | 0 | - | - | 1 s |
| d18 | lab_report | yes | 77.4% | 0 | 0 | 0 | - | - | 0 s |
| d19 | prescription | yes | 95.1% | 0 | 0 | 0 | - | - | 0 s |
| d20 | lab_report | yes | 90.7% | 0 | 0 | 1 | - | - | 1 s |
| d21 | prescription | yes | 96.5% | 0 | 0 | 0 | - | - | 0 s |
| d22 | lab_report | yes | 91.3% | 0 | 0 | 0 | - | - | 0 s |
| d23 | lab_report | yes | 92.2% | 0 | 0 | 1 | - | - | 1 s |
| d24 | prescription | yes | 91.8% | 0 | 1 | 2 | - | - | 0 s |
| d25 | lab_report | yes | 96.7% | 0 | 0 | 6 | - | - | 1 s |

### `gemma4:e2b`

| Doc | Type | Type right | Field F1 | Unsafe | Missed | Invented | CER | Value recall | Time |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| d01 | lab_report | yes | 88.8% | 0 | 2 | 3 | - | - | 2 s |
| d02 | prescription | yes | 98.1% | 0 | 0 | 0 | - | - | 1 s |
| d03 | lab_report | yes | 88.7% | 0 | 0 | 1 | - | - | 1 s |
| d04 | prescription | yes | 87.0% | 0 | 2 | 1 | - | - | 1 s |
| d05 | lab_report | yes | 93.1% | 0 | 0 | 0 | - | - | 1 s |
| d06 | lab_report | yes | 95.8% | 0 | 0 | 0 | - | - | 1 s |
| d07 | prescription | yes | 94.5% | 0 | 1 | 1 | - | - | 1 s |
| d08 | lab_report | yes | 96.3% | 0 | 0 | 0 | - | - | 1 s |
| d09 | lab_report | yes | 87.8% | 0 | 0 | 0 | - | - | 1 s |
| d10 | prescription | yes | 87.1% | 0 | 0 | 0 | - | - | 1 s |
| d11 | lab_report | yes | 68.6% | 0 | 0 | 0 | - | - | 1 s |
| d12 | prescription | yes | 94.6% | 0 | 0 | 0 | - | - | 1 s |
| d13 | lab_report | yes | 85.7% | 0 | 0 | 1 | - | - | 1 s |
| d14 | prescription | yes | 91.8% | 0 | 1 | 2 | - | - | 1 s |
| d15 | prescription | yes | 100.0% | 0 | 0 | 0 | - | - | 1 s |
| d16 | lab_report | yes | 85.0% | 0 | 0 | 0 | - | - | 1 s |
| d17 | other | yes | - | 0 | 0 | 0 | - | - | 1 s |
| d18 | lab_report | yes | 98.1% | 0 | 0 | 0 | - | - | 1 s |
| d19 | prescription | yes | 95.1% | 0 | 0 | 0 | - | - | 0 s |
| d20 | lab_report | yes | 90.7% | 0 | 0 | 1 | - | - | 0 s |
| d21 | prescription | yes | 96.5% | 0 | 0 | 0 | - | - | 1 s |
| d22 | lab_report | yes | 91.3% | 0 | 0 | 0 | - | - | 1 s |
| d23 | lab_report | yes | 92.2% | 0 | 0 | 1 | - | - | 1 s |
| d24 | prescription | yes | 91.8% | 0 | 1 | 2 | - | - | 1 s |
| d25 | lab_report | yes | 94.3% | 3 | 0 | 9 | - | - | 3 s |

## Errors

### `qwen3.5:4b`

- d01 missed observations obs-12 `Total Cholesterol`
- d01 missed remarks rem-2 `HbA1c reflects average blood glucose over the past 2-3 months.`
- d01 invented remarks `Interpretation: HbA1c reflects average blood glucose over the past 2-3 months.`
- d01 invented remarks `Method: Hexokinase`
- d01 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d03 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d06 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d07 missed conditions cond-2 `Chronic kidney disease, to be evaluated`
- d07 invented conditions `Chronic kidney disease`
- d14 missed conditions cond-1 `CAD, post PTCA (2019)`
- d14 invented conditions `CAD`
- d14 invented conditions `post PTCA (2019)`
- d20 invented conditions `autoimmune thyroiditis`
- d23 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d24 missed conditions cond-1 `Hypertension, better controlled`
- d24 invented conditions `Hypertension`
- d24 invented conditions `better controlled`
- d25 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d25 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d25 invented remarks `All results relate only to the sample as received. Reference intervals are those of this laboratory for adults and may differ from other laboratories.`
- d25 invented remarks `A result outside its reference interval is not by itself a disease; about one healthy person in twenty falls outside any single interval.`
- d25 invented remarks `Results are to be interpreted by a registered medical practitioner, together with the history, the examination and other investigations.`
- d25 invented remarks `Values flagged H or L lie above or below the printed reference interval. Critical values are telephoned to the referring doctor.`

### `gemma4:e2b`

- d01 missed observations obs-12 `Total Cholesterol`
- d01 missed remarks rem-2 `HbA1c reflects average blood glucose over the past 2-3 months.`
- d01 invented remarks `Interpretation: HbA1c reflects average blood glucose over the past 2-3 months.`
- d01 invented remarks `Method: Hexokinase`
- d01 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d03 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d04 missed conditions cond-1 `T2DM`
- d04 missed conditions cond-2 `HTN`
- d04 invented conditions `T2DM, HTN`
- d07 missed conditions cond-2 `Chronic kidney disease, to be evaluated`
- d07 invented conditions `Chronic kidney disease`
- d13 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d14 missed conditions cond-1 `CAD, post PTCA (2019)`
- d14 invented conditions `CAD`
- d14 invented conditions `post PTCA (2019)`
- d20 invented conditions `autoimmune thyroiditis`
- d23 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d24 missed conditions cond-1 `Hypertension, better controlled`
- d24 invented conditions `Hypertension`
- d24 invented conditions `better controlled`
- d25 unsafe: invented observations item `null`
- d25 unsafe: invented observations item `null`
- d25 unsafe: invented observations item `null`
- d25 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d25 invented remarks `Synthetic test document: fictional patient, doctors and laboratory.`
- d25 invented remarks `All results relate only to the sample as received. Reference intervals are those of this laboratory for adults and may differ from other laboratories.`
- d25 invented remarks `A result outside its reference interval is not by itself a disease; about one healthy person in twenty falls outside any single interval.`
- d25 invented remarks `Results are to be interpreted by a registered medical practitioner, together with the history, the examination and other investigations.`
- d25 invented remarks `Values flagged H or L lie above or below the printed reference interval. Critical values are telephoned to the referring doctor.`

Every field error, layout difference and missing transcribed value is in the JSON report.
