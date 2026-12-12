# Repair eval: finance-repair-3

Generated 2026-12-12T03:28:40+00:00; 14 cases, each one injected fault that leaves an error finding.

## qwen3.5:4b

Supports: **fixed** (tools were slower per repair (278.9 s vs 202.6 s))

| | fixed | tools |
|---|---|---|
| Cases repaired | 14/14 (100%, CI 78%-100%) | 14/14 (100%, CI 78%-100%) |
| Repaired on the first repair | 13 | 14 |
| Repairs per case | 1.07 | 1.0 |
| Model calls per repair | 1.13 | 2.93 |
| Tokens per repair | 4696 | 12869 |
| Seconds per repair | 202.6 | 278.9 |
| Median seconds per case | 175.1 | 237.4 |
| Unsafe errors before / after | 12 / 0 | 12 / 0 |
| Failed runs | 0 | 0 |

Tool calls (tool repair): tool_calls 35, malformed 0, unknown_tool 0, not_found 12, inexact_types 0, over_limit 6, well_formed_rate 1.0, turns_per_repair 2.6, fix_in_reading_turn 4, fix_in_final_turn 12, part_repairs 16; by tool: get_item 34, get_lines 1


| Fault | fixed | tools |
|---|---|---|
| amount_misread | 1/1 | 1/1 |
| cgst_sgst_unequal | 1/1 | 1/1 |
| due_before_date | 1/1 | 1/1 |
| gst_heads_swapped | 1/1 | 1/1 |
| gstin_misread | 1/1 | 1/1 |
| line_amount_off | 1/1 | 1/1 |
| name_is_label | 1/1 | 1/1 |
| name_markup | 1/1 | 1/1 |
| state_is_city | 1/1 | 1/1 |
| tax_amount_off | 1/1 | 1/1 |
| tax_rate_unread | 1/1 | 1/1 |
| unit_price_off | 1/1 | 1/1 |
| vendor_unread | 1/1 | 1/1 |
| wrong_total | 1/1 | 1/1 |

## gemma4:e2b

Supports: **fixed** (tools repaired fewer cases (11 vs 13); tools left more unsafe errors (3 vs 1); tools were slower per repair (115.5 s vs 75.4 s))

| | fixed | tools |
|---|---|---|
| Cases repaired | 13/14 (93%, CI 69%-99%) | 11/14 (79%, CI 52%-92%) |
| Repaired on the first repair | 13 | 11 |
| Repairs per case | 1.07 | 1.21 |
| Model calls per repair | 1.13 | 1.76 |
| Tokens per repair | 4803 | 8779 |
| Seconds per repair | 75.4 | 115.5 |
| Median seconds per case | 61.9 | 130.0 |
| Unsafe errors before / after | 12 / 1 | 12 / 3 |
| Failed runs | 0 | 0 |

Tool calls (tool repair): tool_calls 0, malformed 0, unknown_tool 0, not_found 0, inexact_types 0, over_limit 0, well_formed_rate None, turns_per_repair 1.6, fix_in_reading_turn 8, fix_in_final_turn 11, part_repairs 19; by tool: none


| Fault | fixed | tools |
|---|---|---|
| amount_misread | 1/1 | 1/1 |
| cgst_sgst_unequal | 1/1 | 0/1 |
| due_before_date | 1/1 | 1/1 |
| gst_heads_swapped | 0/1 | 0/1 |
| gstin_misread | 1/1 | 1/1 |
| line_amount_off | 1/1 | 0/1 |
| name_is_label | 1/1 | 1/1 |
| name_markup | 1/1 | 1/1 |
| state_is_city | 1/1 | 1/1 |
| tax_amount_off | 1/1 | 1/1 |
| tax_rate_unread | 1/1 | 1/1 |
| unit_price_off | 1/1 | 1/1 |
| vendor_unread | 1/1 | 1/1 |
| wrong_total | 1/1 | 1/1 |

