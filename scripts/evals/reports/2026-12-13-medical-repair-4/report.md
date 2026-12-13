# Repair eval: medical-repair-4

Generated 2026-12-13T00:50:14+00:00; 22 cases, each one injected fault that leaves an error finding.

Model calls: 86 live, 77 reused (answered from an earlier recording of the same request with the same model build).

## qwen3.5:4b

Supports: **fixed** (tools were slower per repair (234.3 vs 131.8 model seconds))

| | fixed | tools |
|---|---|---|
| Cases repaired | 22/22 (100%, CI 85%-100%) | 22/22 (100%, CI 85%-100%) |
| Repaired on the first repair | 20 | 22 |
| Repairs per case | 1.09 | 1.0 |
| Model calls per repair | 1.0 | 2.86 |
| Tokens per repair | 3818 | 11294 |
| Model seconds per repair (recorded; the verdict's) | 131.8 | 234.3 |
| Seconds per repair, wall clock (information) | 30.1 | 169.3 |
| Median seconds per case | 0.3 | 196.6 |
| Unsafe errors before / after | 19 / 1 | 19 / 1 |
| Failed runs | 0 | 0 |
| Model calls, live / reused | 5 / 19 | 43 / 20 |

Tool calls (tool repair): tool_calls 41, malformed 0, unknown_tool 0, not_found 6, inexact_types 0, over_limit 0, well_formed_rate 1.0, turns_per_repair 2.9, fix_in_reading_turn 3, fix_in_final_turn 19, part_repairs 22; by tool: get_item 36, get_lines 3, search_transcription 2


| Fault | fixed | tools |
|---|---|---|
| allergy_text_cut | 1/1 | 1/1 |
| date_swap | 1/1 | 1/1 |
| decimal_shift | 1/1 | 1/1 |
| digit_swap | 1/1 | 1/1 |
| dropped_medicine | 1/1 | 1/1 |
| dropped_result | 1/1 | 1/1 |
| duplicated_item | 1/1 | 1/1 |
| flag_in_value | 1/1 | 1/1 |
| flag_kept_in_value | 1/1 | 1/1 |
| frequency_as_dose | 1/1 | 1/1 |
| frequency_change | 1/1 | 1/1 |
| header_row_as_result | 1/1 | 1/1 |
| invented_medicine | 1/1 | 1/1 |
| invented_result | 1/1 | 1/1 |
| qualifier_dropped | 1/1 | 1/1 |
| range_bound | 1/1 | 1/1 |
| remark_moved | 1/1 | 1/1 |
| strength_in_name | 1/1 | 1/1 |
| strength_shift | 1/1 | 1/1 |
| unit_dropped | 1/1 | 1/1 |
| unit_swap | 1/1 | 1/1 |
| values_swapped | 1/1 | 1/1 |

## gemma4:e2b

Supports: **fixed** (tools were slower per repair (81.8 vs 48.0 model seconds))

| | fixed | tools |
|---|---|---|
| Cases repaired | 19/22 (86%, CI 67%-95%) | 20/22 (91%, CI 72%-97%) |
| Repaired on the first repair | 17 | 19 |
| Repairs per case | 1.23 | 1.14 |
| Model calls per repair | 1.0 | 1.96 |
| Tokens per repair | 3961 | 8108 |
| Model seconds per repair (recorded; the verdict's) | 48.0 | 81.8 |
| Seconds per repair, wall clock (information) | 12.9 | 55.0 |
| Median seconds per case | 0.3 | 67.0 |
| Unsafe errors before / after | 19 / 5 | 19 / 2 |
| Failed runs | 0 | 0 |
| Model calls, live / reused | 5 / 22 | 33 / 16 |

Tool calls (tool repair): tool_calls 0, malformed 0, unknown_tool 0, not_found 0, inexact_types 0, over_limit 0, well_formed_rate None, turns_per_repair 2.0, fix_in_reading_turn 1, fix_in_final_turn 24, part_repairs 25; by tool: none


| Fault | fixed | tools |
|---|---|---|
| allergy_text_cut | 0/1 | 0/1 |
| date_swap | 1/1 | 1/1 |
| decimal_shift | 1/1 | 1/1 |
| digit_swap | 1/1 | 1/1 |
| dropped_medicine | 1/1 | 1/1 |
| dropped_result | 1/1 | 1/1 |
| duplicated_item | 1/1 | 1/1 |
| flag_in_value | 1/1 | 1/1 |
| flag_kept_in_value | 1/1 | 1/1 |
| frequency_as_dose | 1/1 | 1/1 |
| frequency_change | 1/1 | 1/1 |
| header_row_as_result | 1/1 | 1/1 |
| invented_medicine | 1/1 | 1/1 |
| invented_result | 0/1 | 0/1 |
| qualifier_dropped | 1/1 | 1/1 |
| range_bound | 1/1 | 1/1 |
| remark_moved | 1/1 | 1/1 |
| strength_in_name | 1/1 | 1/1 |
| strength_shift | 1/1 | 1/1 |
| unit_dropped | 1/1 | 1/1 |
| unit_swap | 1/1 | 1/1 |
| values_swapped | 0/1 | 1/1 |

