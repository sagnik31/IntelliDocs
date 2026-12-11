# Repair eval: finance-repair-2

Generated 2026-12-11T14:47:17+00:00; 10 cases, each one injected fault that leaves an error finding.

## qwen3.5:4b

Supports: **fixed** (tools were slower per repair (292.1 s vs 195.3 s))

| | fixed | tools |
|---|---|---|
| Cases repaired | 10/10 (100%, CI 72%-100%) | 10/10 (100%, CI 72%-100%) |
| Repaired on the first repair | 10 | 10 |
| Repairs per case | 1.0 | 1.0 |
| Model calls per repair | 1.2 | 3.1 |
| Tokens per repair | 4852 | 13019 |
| Seconds per repair | 195.3 | 292.1 |
| Median seconds per case | 153.4 | 214.7 |
| Unsafe errors before / after | 9 / 0 | 9 / 0 |
| Failed runs | 0 | 0 |

Tool calls (tool repair): tool_calls 22, malformed 0, unknown_tool 0, not_found 15, inexact_types 0, over_limit 0, well_formed_rate 1.0, turns_per_repair 2.6, fix_in_reading_turn 2, fix_in_final_turn 10, part_repairs 12; by tool: get_item 20, search_transcription 2


| Fault | fixed | tools |
|---|---|---|
| amount_misread | 1/1 | 1/1 |
| cgst_sgst_unequal | 1/1 | 1/1 |
| due_before_date | 1/1 | 1/1 |
| gst_heads_swapped | 1/1 | 1/1 |
| gstin_misread | 1/1 | 1/1 |
| line_amount_off | 1/1 | 1/1 |
| tax_amount_off | 1/1 | 1/1 |
| unit_price_off | 1/1 | 1/1 |
| vendor_unread | 1/1 | 1/1 |
| wrong_total | 1/1 | 1/1 |

## gemma4:e2b

Supports: **fixed** (tools repaired fewer cases (7 vs 8); tools were slower per repair (103.9 s vs 68.7 s))

| | fixed | tools |
|---|---|---|
| Cases repaired | 8/10 (80%, CI 49%-94%) | 7/10 (70%, CI 40%-89%) |
| Repaired on the first repair | 8 | 7 |
| Repairs per case | 1.2 | 1.3 |
| Model calls per repair | 1.17 | 1.69 |
| Tokens per repair | 4809 | 8130 |
| Seconds per repair | 68.7 | 103.9 |
| Median seconds per case | 81.5 | 127.3 |
| Unsafe errors before / after | 9 / 3 | 9 / 3 |
| Failed runs | 0 | 0 |

Tool calls (tool repair): tool_calls 0, malformed 0, unknown_tool 0, not_found 0, inexact_types 0, over_limit 0, well_formed_rate None, turns_per_repair 1.5, fix_in_reading_turn 8, fix_in_final_turn 7, part_repairs 15; by tool: none


| Fault | fixed | tools |
|---|---|---|
| amount_misread | 1/1 | 1/1 |
| cgst_sgst_unequal | 1/1 | 0/1 |
| due_before_date | 1/1 | 1/1 |
| gst_heads_swapped | 0/1 | 0/1 |
| gstin_misread | 1/1 | 1/1 |
| line_amount_off | 1/1 | 1/1 |
| tax_amount_off | 0/1 | 0/1 |
| unit_price_off | 1/1 | 1/1 |
| vendor_unread | 1/1 | 1/1 |
| wrong_total | 1/1 | 1/1 |

