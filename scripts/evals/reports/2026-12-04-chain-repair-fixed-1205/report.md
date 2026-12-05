# Repair eval: chain-repair-fixed-1205

Generated 2026-12-04T20:24:20+00:00; 21 cases, each one injected fault that leaves an error finding.

## qwen3.5:4b

Supports: **fixed** (both variants are needed to compare)

| | fixed |
|---|---|
| Cases repaired | 20/21 (95%, CI 77%-99%) |
| Repaired on the first repair | 18 |
| Repairs per case | 1.14 |
| Model calls per repair | 1.0 |
| Tokens per repair | 3647 |
| Seconds per repair | 119.4 |
| Median seconds per case | 139.1 |
| Unsafe errors before / after | 18 / 2 |
| Failed runs | 0 |

| Fault | fixed |
|---|---|
| allergy_text_cut | 1/1 |
| date_swap | 1/1 |
| decimal_shift | 1/1 |
| digit_swap | 1/1 |
| dropped_medicine | 1/1 |
| dropped_result | 1/1 |
| duplicated_item | 1/1 |
| flag_in_value | 1/1 |
| frequency_as_dose | 1/1 |
| frequency_change | 1/1 |
| header_row_as_result | 0/1 |
| invented_medicine | 1/1 |
| invented_result | 1/1 |
| qualifier_dropped | 1/1 |
| range_bound | 1/1 |
| remark_moved | 1/1 |
| strength_in_name | 1/1 |
| strength_shift | 1/1 |
| unit_dropped | 1/1 |
| unit_swap | 1/1 |
| values_swapped | 1/1 |

## gemma4:e2b

Supports: **fixed** (both variants are needed to compare)

| | fixed |
|---|---|
| Cases repaired | 19/21 (90%, CI 71%-97%) |
| Repaired on the first repair | 16 |
| Repairs per case | 1.24 |
| Model calls per repair | 1.0 |
| Tokens per repair | 3874 |
| Seconds per repair | 40.6 |
| Median seconds per case | 48.1 |
| Unsafe errors before / after | 18 / 3 |
| Failed runs | 0 |

| Fault | fixed |
|---|---|
| allergy_text_cut | 0/1 |
| date_swap | 1/1 |
| decimal_shift | 1/1 |
| digit_swap | 1/1 |
| dropped_medicine | 1/1 |
| dropped_result | 1/1 |
| duplicated_item | 1/1 |
| flag_in_value | 1/1 |
| frequency_as_dose | 1/1 |
| frequency_change | 1/1 |
| header_row_as_result | 1/1 |
| invented_medicine | 1/1 |
| invented_result | 1/1 |
| qualifier_dropped | 1/1 |
| range_bound | 1/1 |
| remark_moved | 1/1 |
| strength_in_name | 1/1 |
| strength_shift | 1/1 |
| unit_dropped | 1/1 |
| unit_swap | 1/1 |
| values_swapped | 0/1 |

