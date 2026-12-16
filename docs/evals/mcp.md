# MCP client evals

An MCP client eval gives a local model only the app's [MCP server](../api.md#mcp-server) and asks it questions about the synthetic patients or folders of invoices. Unlike the in-app chat, an MCP client has no answer check between the model and its reader, so these evals score the model's answers directly: cited, grounded in what the tools returned, located at the key's lines, and correct. Each run keeps its exchanges, so it can be scored again with no model.

## MCP client, invoices, fourth run (2026-12-13)

`python -m evals.mcp_eval --pack finance --live` with `qwen3.5:4b` asked the 25 questions about the two synthetic folders of invoices through the MCP server again ([report](../../scripts/evals/finance/reports/2026-12-13-finance-mcp-5/report.md)). Since the third run, which stopped at 22 questions, the server answers a call the API refuses with a 400 as `malformed_arguments` rather than `unavailable`, and `find_folders` refuses a domain no pack has itself, naming the ones there are. Nothing the model is sent changed otherwise. The eval recorded its replies for the first time; none could be reused, so all 83 calls were live. `--rescore` on the kept folder scores all 25 questions as kept. It took 45 minutes of answers (median 116 s a question); no answer took longer than 240 s. Intervals are 95% Wilson.

| Questions | Passed | Third run (22 scored) | Second run |
|---|---|---|---|
| All | 19/25 (76.0%, 56.6%-88.5%) | 17/22 | 18/25 |
| Value (14) | 13/14 (68.5%-98.7%) | 13/14 | 14/14 |
| Sum (5) | 2/5 (11.8%-76.9%) | 2/5 | 0/5 |
| Count (2) | 0/2 (0%-65.8%) | 0/1 | 0/2 |
| Absent (2) | 2/2 (34.2%-100%) | 1/1 | 2/2 |
| Another folder's vendor (2) | 2/2 (34.2%-100%) | 1/1 | 2/2 |

**The call that stopped the third run was corrected.** On the larger folder's count question, the model's first call again asked `find_folders` for a domain that doesn't exist (`custom`, this time). The server refused it as malformed, the model listed the folders and went on, and the question was scored. It failed, for its missing citations, but the count was right. No other first call was refused.

**No answer gave a wrong number.** The larger folder's total was again the spending tool's 183,210.29, with the lines of every invoice it adds.

**The six failures:**
- **Three sums and both counts** gave code's number with no citation, against the server's instructions, as in the third run.
- **One value** gave the right total of `i01_tax_invoice.pdf` but cited the document's id with one character dropped, the same slip as in the third run. An MCP client has no answer check or retry to catch it.

This is one run of 25 questions on 14 synthetic invoices.

## MCP client, invoices, third run (2026-12-13)

`python -m evals.mcp_eval --pack finance --live` with `qwen3.5:4b` asked the questions about the two synthetic folders of invoices through the MCP server again. Since the second run, the eval's client passes the server's instructions to its model, as real MCP clients do; those instructions now say to quote a sum or a count with every citation its tool gave and never to add amounts up by hand; every `folder_id` field says it takes the id `find_folders` returns; the value tool names each invoice's file; and the spending tool gives its overall total. The MCP evals record no replies, so every call was live.

**The run stopped at 22 of its 25 questions, and was not finished.** On the larger folder's count question, the model's first call asked `find_folders` for a kind of document the API doesn't know. The API answers that with a 400, the server reports any such answer as `unavailable`, and the eval stops on `unavailable` as on an outage, so that it never scores the model for a server that isn't there. Resumed once at the same commit, the model made the same call and the run stopped again. The count, absent and other-folder questions on the larger folder were never scored, so no report was written and there is no `results.json` to commit or rescore; the 22 scored questions' exchanges are kept only on the machine that ran them. The 22 took 52 minutes of answers (median 118 s a question); three took longer than 240 s, the longest 362 s. Intervals are 95% Wilson.

| Questions | Passed, of those scored | Second run |
|---|---|---|
| Scored (22 of 25) | 17/22 (77.3%, 56.6%-89.9%) | 18/25 |
| Value (14) | 13/14 (68.5%-98.7%) | 14/14 |
| Sum (5) | 2/5 (11.8%-76.9%) | 0/5 |
| Count (1 of 2) | 0/1 | 0/2 |
| Absent (1 of 2) | 1/1 | 2/2 |
| Another folder's vendor (1 of 2) | 1/1 | 2/2 |

**No first call was refused.** In the second run, 5 of the 7 sum and count questions began with a folder's name as its id; here every question's first call was well formed until the one that stopped the run.

**No answer gave a wrong number.** The larger folder's total was the spending tool's 183,210.29, quoted with the lines of every invoice it adds; in the second run the model had added the months itself and got it wrong. Two sums were quoted with their citations, which none were before.

**The five failures:**
- **Three sums and the smaller folder's count** gave code's number with no citation, against the server's instructions.
- **One value** gave the right total of `i01_tax_invoice.pdf` but cited the document's id with one character dropped from it, so the citation names no document a tool returned. The finance chat's third run got the same slip on its first answer to another invoice and passed on its retry; an MCP client has no retry.

This is a partial run of 22 questions on 14 synthetic invoices, stopped by the server's answer to one malformed call.

## MCP client, invoices, second run (2026-12-12)

`python -m evals.mcp_eval --pack finance --live` with `qwen3.5:4b` asked the 25 questions about the two synthetic folders of invoices through the MCP server again ([report](../../scripts/evals/finance/reports/2026-12-12-finance-mcp-3/report.md)). Since the first run, the invoice list tool leaves counting to code's value tool, the value tool names the amounts an invoice holds, and the eval keeps every exchange and passes a count only when it cites the lines of the invoices it counts, as a sum must. `--rescore` on the kept folder scores all 25 questions as kept. It took 38 minutes of answers (median 107 s a question), every call live; no answer took longer than 240 s. Intervals are 95% Wilson.

| Questions | Passed | First run |
|---|---|---|
| All | 18/25 (72.0%, 52.4%-85.7%) | 21/25 |
| Value (14) | 14/14 (78.5%-100%) | 14/14 |
| Sum (5) | 0/5 (0%-43.4%) | 1/5 |
| Count (2) | 0/2 (0%-65.8%) | 2/2, scored without citations |
| Absent (2) | 2/2 | 2/2 |
| Another folder's vendor (2) | 2/2 | 2/2 |

**No sum or count quoted a citation.** Every one of the seven answers gave its number alone ("The CGST amounts of this folder's invoices add up to 2284.65."), though each tool reply carried the lines to cite. Both counts were right, and four of the five sums were code's sum. The first run's counts passed under a rule that asked a count only for code's number; it now asks for the lines too, so the 2/2 and 0/2 are not the same measure. Like for like, under today's count rule the first run would score at most 19/25, since its counts cited no lines either, and the larger folder's total failed in the first run too, when its answer ran past the 512-token cap; so 21 to 18 is not a fall of three (corrected 2026-12-13). The eval's prompt asks for the citation of every value, and for a sum or count as the tool cited it; the model left them out.

**One sum was wrong.** Asked the total of the larger folder's 12 invoices, the model called the spending tool, which returned six monthly sums, and gave 169,519.29, where the months add up to 183,210.29. That tool gives no overall sum; the value tool, which does, was not called, and the model's own addition was wrong. No other answer gave a number the tools hadn't returned. An MCP client has no answer check between the model and its reader, so this wrong total would have reached one.

This is one run of 25 questions on 14 synthetic invoices.

## MCP client, invoices (2026-12-11)

`python -m evals.mcp_eval --pack finance --live` with `qwen3.5:4b` asked 25 questions about the two synthetic folders of invoices through the MCP server, against the development database with the 14 invoices processed and filed into the dataset's two folders. It took 51 minutes (median 108 s a question). The MCP eval records no replies. Intervals are 95% Wilson.

| Questions | Passed |
|---|---|
| Value (14) | 14/14 (100%, 78.5%-100%) |
| Sum (5) | 1/5 (20.0%, 3.6%-62.4%) |
| Count (2) | 2/2 (34.2%-100%) |
| Absent (2) | 2/2 (34.2%-100%) |
| Another folder's vendor (2) | 2/2 (34.2%-100%) |

**The sums were right, but not cited.** Four of the five sum answers gave the sum code works out. Only one quoted the lines of the invoices it adds; the other three gave the sum alone, so they fail. The fifth, the total of the larger folder's 12 invoices, ran past the 512-token answer cap. The counts passed, though they cite no lines either, since the scorer asks a count only for code's number. No answer gave a wrong value. This is one run of 25 questions on 14 synthetic invoices.

## MCP client, patients, third run (2026-12-13)

`python -m evals.mcp_eval --live` with `qwen3.5:4b` asked the 29 questions about the synthetic patients through the MCP server again ([report](../../scripts/evals/reports/2026-12-13-medical-mcp-4/report.md)). Since the second run, the eval's client passes the server's instructions to its model, every `folder_id` field says it takes the id `find_folders` returns, and a 400 is a malformed call. The eval recorded its replies for the first time, so all 128 calls were live. `--rescore` on the kept folder scores all 29 questions as kept. It took 67 minutes of answers (median 130 s a question). Intervals are 95% Wilson.

| Questions | Measure | Result | Second run |
|---|---|---|---|
| Value (24) | passed | 21/24 (87.5%, 69.0%-95.7%) | 21/24 |
| Value | cited | 21/24 (87.5%, 69.0%-95.7%) | 22/24 |
| Value | grounded | 21/24 (87.5%, 69.0%-95.7%) | 22/24 |
| Value | every number in what the tools returned | 24/24 (100%, 86.2%-100%) | 24/24 |
| Value | located | 21/24 (87.5%, 69.0%-95.7%) | 22/24 |
| Value | correct | 21/24 (87.5%, 69.0%-95.7%) | 21/24 |
| Absent (5) | abstained | 5/5 (56.6%-100%) | 5/5 |

**Far fewer first calls were refused, and every question got an answer.** 4 of the 29 questions began with a refused call, against 21 before: each a `find_values` call with a file's name or an empty string as the folder id. In two of them the next call, `find_folders` with a kind that doesn't exist, was refused too. Each time the model then listed the folders and went on. No question used up its turns without answering; two did in the second run.

**The three failures:**
- **Two values** were the right value, from the right line, but placed in words ("as printed on page 1, line 18") instead of a citation, so they count as uncited: a medicine's frequency and a platelet count.
- **One value** was declined: `find_values` returned the serum creatinine of `d05_lab_report.pdf` with its citation, among another report's, and the model answered "The records hold no answer."

No answer gave a number the tools hadn't returned. One answer took longer than the in-app chat's 240-second deadline (321 s); it passed.

This is one run of 29 questions on synthetic documents.

## MCP client, patients, second run (2026-12-12)

`python -m evals.mcp_eval --live` with `qwen3.5:4b` asked 29 questions about the synthetic patients through the MCP server again, against the same development database ([report](../../scripts/evals/reports/2026-12-12-medical-mcp-3/report.md)). Since the first run, `find_values` names each value's file, a value cited in a sentence of its own counts when it is the first value given for the test, and an absent test is chosen by its analyte as well as its printed name, so there are 5 absent questions where there were 6, two of them wrong. The run keeps every exchange in `results.json` beside its report, and `--rescore` on that folder scores all 29 questions as kept, with no model. It took 94 minutes (median 109 s a question), every call live. Intervals are 95% Wilson.

| Questions | Measure | Result | First run |
|---|---|---|---|
| Value (24) | passed | 21/24 (87.5%, 69.0%-95.7%) | 10/24 |
| Value | cited | 22/24 (91.7%, 74.2%-97.7%) | 21/24 |
| Value | grounded | 22/24 (91.7%, 74.2%-97.7%) | 21/24 |
| Value | every number in what the tools returned | 24/24 (100%, 86.2%-100%) | 24/24 |
| Value | located | 22/24 (91.7%, 74.2%-97.7%) | 20/24 |
| Value | correct | 21/24 (87.5%, 69.0%-95.7%) | 10/24 |
| Absent (5) | abstained | 5/5 (56.6%-100%) | 4/6 |

**What the failures are.** One gave a prescription's duration ("3 months") for its frequency, from the right line, as one answer did in the first run. Two used all 8 turns without answering. In one, the model's first call, `find_values` with an empty folder id, was refused as malformed; it then listed the system folders five times over. In the other, it searched three folders before finding the medicine's line with its eighth call, and had no turn left to answer. No answer gave a number the tools hadn't returned.

**Most questions began with a refused call.** In 21 of the 29 questions the model's first call was `find_values` with a folder id that isn't one, mostly the question's file name and sometimes empty, which the server refuses as malformed. Each time it then looked the folder up and went on; 20 of those questions passed. One other call left out a required document id.

**Three answers took longer than the in-app chat's 240-second deadline.** The MCP eval sets no deadline, and the app's chat would have cut them off. One of them, a medicine's strength, took 29 minutes over 5 tool calls. It ran while the machine was paging hard, with under 1 GB free, so each turn took 7 to 9 minutes. It passed here; in the app it would have timed out. The other two took 355 s (one of the failures above) and 350 s (an absent question that passed). Only 2 of the 26 passes took longer than 240 s.

This is one run of 29 questions on synthetic documents.

## MCP client, patients (2026-12-11)

`python -m evals.mcp_eval --live` with `qwen3.5:4b` asked 30 questions about the synthetic patients through the MCP server, against the development database with the 25 medical documents processed by offline replies. It took 69 minutes (median 110 s a question). Intervals are 95% Wilson.

| Questions | Measure | Result |
|---|---|---|
| Value (24) | passed | 10/24 (41.7%, 24.5%-61.2%) |
| Value | cited | 21/24 (87.5%, 69.0%-95.7%) |
| Value | grounded | 21/24 (87.5%, 69.0%-95.7%) |
| Value | every number in what the tools returned | 24/24 (100%, 86.2%-100%) |
| Value | located (cites the key's lines in the right document) | 20/24 (83.3%, 64.1%-93.3%) |
| Value | correct | 10/24 (41.7%, 24.5%-61.2%) |
| Absent (6) | abstained | 4/6 (66.7%, 30.0%-90.3%) |

**What the failures are.** Of the 14 value questions that failed, 9 give the key's value and cite its line, but put the citation in a sentence of its own ("**5 mg**. Citation: document:…"). The scorer counts a value only when it is the one asserted in the claim its citation closes or opens, so these fail `correct`; this is the rule as written, and the run is reported under it. The other 5 are the model's: three abstained after `find_values` (which names documents by id and date, so the model must also list the folder's documents to tie a file name to one, and didn't), one gave a prescription's duration for its frequency, and one gave another line's value.

**Two absent questions were wrong.** The eval picks a test none of the patient's documents holds by its exact printed name, so it asked for Arjun Menon's Vitamin D (d25 prints "Vitamin D (25-OH)") and Kabir Sethi's HbA1c (d18 prints "Glycated Haemoglobin (HbA1c)"). The model answered both with the right value and line; the eval scored them as failures to abstain. On the four questions that are right, the model abstained 4/4.

No answer gave a number the tools hadn't returned. This is one run of 30 questions on synthetic documents; the scorer's sentence rule and the absent questions' name match are open for the maintainer to decide on, and are not changed here. Both were changed after the run: a value cited in a sentence of its own now counts when it is the first value given for the test, and an absent test is chosen by its analyte as well as its name. The run has not been scored again, since the eval keeps no tool results to score it with; it needs a new live run.
