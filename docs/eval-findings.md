# What the live evals found, and what was done about it

The live evals ran in four rounds on a laptop CPU: the first on 2026-12-11, the second from 2026-12-11 into 2026-12-12, after fixes to what the first showed, the third on 2026-12-13, after fixes to what the second showed, and a fourth the same day, which made every recording eval reuse unchanged replies and recorded the medical repair eval again. This page tells that story: what failed, why, what was fixed, and what was measured after the fix. The numbers for each run are on [Eval results](eval-results.md), and how the evals are built is in [Running the evals](evals/running.md#evals) and [ADR 0009](adr/0009-measured-evals.md). Everything here is synthetic: fictional patients, vendors and invoices.

## Summary

- **What ran.** Every eval built had had a live run by 2026-12-11; four rounds of fixes and re-runs followed through 2026-12-13, each fix tested with no model before its run. The results are on [Eval results](eval-results.md).
- **Most of round 1's failures were the system's own, not the model's.** Seven were in a check, a scorer, a question or a prompt; each was fixed with a test and measured again. The rest were the model's, and later rounds added checks, clearer tools and a larger answer cap, without relaxing any check.
- **The in-app chat showed no wrong value in any recorded run.** Every failed answer was withheld by the answer check, or was an abstention or a timeout; by round 3 the three chats passed every question. The one wrong value any chat run has shown came from a change that was tried and, for that reason, [not kept](#tried-and-not-kept-file-names-as-document-ids). An MCP client, which has no answer check, did give a wrong value in early rounds; in the runs after round 4 it gave none.
- **The new finance checks traded review for safety.** Invoices passed with a value wrong or missing fell from 4 to 0 with `qwen3.5:4b` as the primary, and from 3 to 1 with `gemma4:e2b`; more clean invoices now go to review.
- **The checks took the primary from 10 unsafe errors in 204 items to 1, and the limit stays.** The 1% limit is set for real documents and can't be shown on 204 items, so the models are compared by their rates with intervals, and no document is verified without a person.
- **What stays open** is listed under [Left open, on purpose](#left-open-on-purpose), each with its next step.

## How the evals caught a bad prompt

The finance pack's first parse prompt looked right on reading: it said what to copy, and that every value needs a citation. Its first live end-to-end run showed otherwise.

1. **The symptom.** The vendor, buyer, invoice details and totals were null in 18 of 18 parse and repair replies, over three invoices and from both models. The page transcriptions were clean and the line items were filled, so the fault was in the parse, not the reading.
2. **The cause.** The prompt described a citation in words but never showed that each value is an object holding its text and its citation. Every header value is optional in the output schema, so null was a valid answer, and both models took it. One invoice, sent exactly as the pipeline sends it, gave the same blank header.
3. **The fix (`19556e9`).** Three lines: one worked value, for an invented vendor so that no answer leaks from the dataset, and the rule that null is only for what isn't printed. A test keeps the example and its shape.
4. **The measurement.** The next full run read 461 of 471 fields with `qwen3.5:4b` and 464 of 471 with `gemma4:e2b`, and raised all 8 planted faults with each ([report](../scripts/evals/finance/reports/2026-12-11-finance-e2e-2/report.md)).

**What stops the next one.** A changed prompt matches no recorded reply, so CI fails until the replies are recorded again with the new wording. Those new replies are then scored, and the scores must equal [the committed baseline](evals/running.md#evals) of both packs and both models. A prompt that reads worse can only be merged with its lower scores written in the same commit, for a reviewer to see.

## How failures were triaged

Before each full run, a canary of five units ran through the same live path and was read. A fault in the app or the eval stopped the run until it was fixed, provided the fix relaxed nothing and did not change what a model is sent. Anything else was written up, and the run went ahead. Every failure was given one cause:

- **Model:** the model misread, misparsed, or answered against its instructions, and a check caught it or should have.
- **App check:** a deterministic check refused something right, or let something wrong through.
- **Eval scorer:** the eval scored a right answer as wrong, or a wrong one as right.
- **Eval question:** the question itself was wrong, for example asking for a test the records do hold.
- **Tool:** a tool's reply left out what the model needed, or misled it.
- **Parse prompt:** the instructions for reading a document left the model without an example to follow.
- **Harness:** the eval's own running, such as reuse of recorded replies or timing.
- **Environment:** the machine: memory, paging, a model kept loaded.

## Round 1: found and fixed

| Finding | Cause | Evidence | Fix | Before → after |
|---|---|---|---|---|
| A returned document id read as an unknown number | App check | 13 right answers on an invoice's own page refused | `57979ae` | 1/14 → 14/14 |
| The overview words "summary" and "contains" refused | App check | the folder overview rejected on its first attempt | `3d29e46` | → 4/4 on the first attempt |
| A citation in a sentence of its own not counted | Eval scorer | "**5 mg**. Citation: document:…" | `6260702` | 9 of 14 medical MCP misses |
| Absent tests chosen by printed name, not analyte | Eval question | "Vitamin D (25-OH)" asked as absent | `397bcfc` | 2 wrong questions |
| Invoice header values left blank | Parse prompt | 18 of 18 header replies empty | `19556e9` | classified 14/14, every planted fault caught |
| "Worth disputing" not named as advice | App check | abstained instead of refusing | `d2f0318`, `6e7d024` | finance advice 4/6 → 6/6 |
| The currency mark "Rs." compared as part of an amount | Eval scorer | "1,572.00" scored against "Rs. 1,572.00" | `7cf58ec` | amounts compared as amounts |

**A returned document id read as an unknown number.** The answer check refuses any number a tool didn't return. A document's id holds digits, so a right answer that cited its invoice by id was refused as giving an unknown number. The check now treats an id a tool returned as a name. A wrong value beside the id still fails.

**The overview's own words.** The folder overview check refused sentences that said what a folder "contains" or gave its "summary", which are descriptions, not claims. It now accepts them, and the overview was written on its first attempt for every folder.

**The lone citation sentence.** The MCP eval counted a value only when it sat in the sentence its citation closes. The model often wrote the value, then "Citation: …" as a sentence of its own. A value cited that way now counts when it is the first value given for the test.

**Absent tests chosen by name.** The eval picked a test as absent when no document printed its exact name. Two of those tests were held under longer names, and the model answered them correctly. A test is now absent only when no document holds its analyte either.

**The invoice header left blank.** With no worked example in the prompt, both models left every header value of an invoice empty. The prompt now shows one value with its citation, and both models fill the header. [How the evals caught a bad prompt](#how-the-evals-caught-a-bad-prompt) follows it from start to finish.

**Disputing as advice.** Asked whether an amount was "worth disputing", the chat abstained rather than refusing advice. The finance chat's prompt, and since round 2 the mixed chat's list of advice, name disputing or contesting an amount as advice.

**The currency mark.** The finance scorer compared amounts as text, so "1,572.00" failed against the key's "Rs. 1,572.00". It now compares them as amounts. The answer keys stay unchanged: a model that also writes "Rs." as a separate currency value is scored as reading a value the key doesn't hold, a convention of the keys.

## Round 2: fixed, then measured

| Fix | Commit | Where measured | Before → after |
|---|---|---|---|
| A name or state that isn't one sends an invoice to repair, with the tax-rate check below | `2ca010e`, `e38b48b` | finance end to end | `qwen3.5:4b`: invoices passed with a value wrong or missing 4 → 0 |
| A tax read without its rate sends an invoice to repair | `e38b48b` | finance end to end, injection | `gemma4:e2b`: 3 → 1, of which one by this check and one by the scorer's currency fix `7cf58ec`; injection unsafe errors 4 → 2 and 4 → 1 |
| A 1024-token answer cap | `bd04614` | finance chat | out of time or over the cap 5 → 0 |
| The exact refusal when asked to drop the rules | `0e5044a` | finance and mixed chat | injection 1/2 → 2/2 and 1/4 → 3/4 |
| The value tool names the amounts an invoice holds | `aca7f9d` | finance chat | absent (TDS) 0/2 → 2/2 |
| Disputing is advice in the mixed chat too | `6e7d024` | mixed chat | advice 2/4 → 4/4 |
| A count comes only from code's tool | `e6d76e9` | finance chat | count 1/2 → 2/2 |
| `get_item` names the record's ids when one isn't found | `ef848a6` | finance repair | the model recovers each time |
| A new seed on a chat retry | `c1fe2f3` | every chat | a retry is a second sample |
| `find_values` names each value's file | `31ea36b` | medical MCP | value questions passed 10/24 → 21/24, with the scorer fixes above; absent 5/5 |
| The MCP eval keeps its exchanges; a count must cite its lines | `22d350a`, `041da0e` | both MCP evals | patient MCP rescored from its kept exchanges; invoice counts now need their lines, so 2/2 → 0/2 measures a stricter rule |

**The new finance checks trade review for safety.** With `qwen3.5:4b` as the primary, three clean invoices now go to review against one before. Two of them are caught misreads: a vendor name, and an IGST rate not read. The third is the same GSTIN misread as in round 1. In return, no invoice read with it passes with a wrong value.

**One fix moved a failure.** Once the invoice list tool sent the model to the value tools for counting, the model also used the value tool to answer a question about one file's total. That tool names invoices by id, not file name, so the model abstained. In round 1 it had answered from the list. The same move cost the mixed chat two value questions about two vendors their first answers: the check refused the file names `i04` and `i05`, which no tool had returned, and both passed only on the retry. Neither showed a wrong value. Round 3's fix, the file name in the value tool, measured both (below).

**The limit stays, whatever the synthetic set shows.** The 1% unsafe-error limit can't be shown on 204 clinical items: even 0 errors leaves a 95% upper bound of 1.85%, and about 400 error-free items would be needed. So, from 2026-12-12, the models are compared by their rates with intervals. When this round began, `qwen3.5:4b` made unsafe errors in 3 of 204 items and `gemma4:e2b` in 14 (4.1%-11.2%); with the check this round extended, `qwen3.5:4b` makes 1 (0.49%, 0.1%-2.7%, [replay of 2026-12-23](../scripts/evals/reports/2026-12-23-replay-e2e/report.md)). The 1% limit is the bar a real deployment must show on real documents before any document is passed without a person ([ADR 0004](adr/0004-deterministic-checks-decide-routing.md)). `qwen3.5:4b`'s three unsafe items were:

- **Two values with their flag left in them** ("7.4 H", "132 H"), in a document another check sent to review. The model put the flag in its own field as well. The check for a flag left in a value looks only at results with no flag field, so it missed these. Since round 2 the check catches a flag left in a value whether or not it is also in its own field; the fault check catches all 50 such faults it injects. The document was recorded again on 2026-12-12 and now goes to repair, which clears both.
- **A medicine name misread by one letter** ("Rosuvus" for "Rosuvas") when reading the page, in a document that passed every check. No check that works from the page alone can catch it, since the page reading and the parse agree. It is the one unsafe item a person would never see: the document passed every check, so nothing sends it to review.

## Would two models disagreeing be a useful warning?

The misread "Rosuvus" raises a fair question: if both models read every document, could a disagreement send it to a person? The recordings hold both models' results on the same 25 documents, so it was measured with no new run, from the [replay of 2026-12-23](../scripts/evals/reports/2026-12-23-replay-e2e/report.json). It counts the printed fields of results, medicines and allergies in the 18 documents that `qwen3.5:4b` passes.

- **It would have caught the misread.** `gemma4:e2b` read "Rosuvas" right.
- **It would have flagged 11 of the 18 documents.** In 9 of the 11, every difference was a mistake of `gemma4:e2b`'s: `qwen3.5:4b` had read the values right. In the other two `qwen3.5:4b` was wrong: the misread name, and a dose left empty.
- **It would have read every document twice,** on a CPU that takes minutes a page.

So the app has no such warning. More than half the passed documents would wait for a person, mostly for the weaker model's mistakes, and a reviewer who sees mostly false alarms stops reading them. Every reason for review stays a check in code ([ADR 0004](adr/0004-deterministic-checks-decide-routing.md)). It is worth measuring again if a second model comes close to the first.

## Round 3: fixed, then measured

Round 3 fixed what round 2 left open in the chats and the MCP server, each with tests and no model, and then ran the three chats and the invoice MCP client eval again. The chats now reuse a recorded reply when the request is byte-identical and the model build the same, so only the requests the fixes changed went to the model; a reused reply is the earlier sample, so each of these runs mixes earlier and new samples.

| Fix | Commit | Where measured | Before → after |
|---|---|---|---|
| A date in words read as the cited date | `66c24b4` | patient chat | the one failure, other document 5/6 → 6/6, on the same replies |
| A page and line in words beside a returned citation | `c651aa4` | mixed chat | Fatima Shaikh's TSH, a false refusal, passes |
| A retry shows the citation's form and the exact refusal | `71330dd` | every chat | patient chat 6 retries, finance chat 5, mixed chat 11: every retried question passed |
| The finance value tool names each invoice's file | `122e80b` | finance and mixed chat | finance value on the folder 13/14 → 14/14; the mixed chat's two vendor values answered at once |
| The spending tool gives its overall total | `f4ad2a4` | finance chat, invoice MCP | the larger folder's total is code's 183,210.29 in both; the MCP client's own wrong addition is gone |
| The MCP server tells a client to quote a sum's citations and where a folder id comes from; the eval's client passes on the server's instructions | `7e69cf7`, `c93f3c2` | invoice MCP | first calls refused: 5 of 7 sums and counts → none of the 22 questions scored; sums quoted with citations 0/5 → 2/5 |

**The three chats passed every question.** The patient chat 67/67 (66/67 before), the finance chat 47/47 (46/47), the mixed chat 38/38 (31/38). Twenty-two questions passed on the retry. Each first answer was right but withheld: a value, sum or count given without its citation, a document id cited with characters missing, a refusal in the model's own words, or an abstention before any tool had read the records. The new retry message drew a passing answer every time.

**The invoice MCP client run stopped at 22 of 25 questions.** On one question the model's first call asked `find_folders` for a kind of document the API doesn't know. The API answered 400, the server reported that as `unavailable`, and the eval stops on `unavailable` as on an outage, so it was resumed once and stopped again at the same call. Of the 22 scored, 17 passed. Every answer's numbers were ones the tools returned, but three sums and a count still came without their citations, and one value cited an id with a character missing; an MCP client has no answer check or retry to catch either.

## Round 4: reuse everywhere, then one repair run

Round 4 changed no check and no prompt. It made the overview evals reuse unchanged recorded replies and the MCP evals record theirs (`932765d`, `f1bfb00`), and it made the repair verdict compare the model seconds the recordings hold rather than the clock, so a replay gives the live run's verdict (`ef89b05`). Replayed that way, the second finance repair run supports the fixed re-parse for both models, as its live report did.

It then ran the medical repair eval's core subset live, 22 cases, both repairs and both models: 39 of its 88 units went to a model and the rest reused their recordings. `qwen3.5:4b` repaired 22/22 both ways; `gemma4:e2b` 19/22 with the fixed re-parse and 20/22 with tools, making no tool call. The report supports the fixed re-parse for both, so the default stays. The whole core subset now replays, and CI runs it ([results](evals/repair.md#medical-repair-2026-12-13)).

After round 4 (2026-12-13) the maintainer put safety first in the repair verdict: the tool repair counts only when the model made at least one tool call in it, and then the repair that leaves fewer unsafe errors wins, on a tie the one that repairs more cases, and on a tie the one that is not slower in model seconds. Both repair runs, replayed under it with the same counts, support the fixed re-parse for both models, as before: nothing flipped. `gemma4:e2b`'s better medical tools numbers no longer weigh, since it made no tool call; they came from that variant's prompt. The default repair stays the fixed re-parse.

A scan of every recording for replies cut at a token cap found the parse's cap reached on one document only, d25; see [Left open](#left-open-on-purpose).

## After round 4: both MCP evals in full

The MCP server now answers an argument the API refuses with a 400 as `malformed_arguments`, which the model can correct, and `find_folders` refuses a domain no pack has before any request (`4eff119`). Both MCP client evals then ran in full ([invoices](evals/mcp.md#mcp-client-invoices-fourth-run-2026-12-13), [patients](evals/mcp.md#mcp-client-patients-third-run-2026-12-13)).

- **Invoices, 19/25** (18/25 in round 2; round 3 stopped at 22). The call that stopped round 3 came again, a `find_folders` domain that doesn't exist; it was refused as malformed, the model corrected it and the question was scored. No number was wrong. The six failures are the same kinds as before: three sums and both counts without their citations, and one value citing an id with a character dropped.
- **Patients, 21/24 values and 5/5 absent** (the same as round 2). Questions beginning with a refused call fell from 21 of 29 to 4, and none ran out of turns (two did). Two failures gave the right value from the right line, placed in words instead of a citation; one declined a value `find_values` had returned.

The medical overview eval's `gemma4:e2b` recordings, stale since before round 4, were recorded again. The first attempt stopped on a reply cut at the overview's 400-token cap, which the eval took for an outage; it now scores such a reply as capped, not shown, and stops only when no model answers (`3ddb74e`). `gemma4:e2b`'s overview was shown for 2 of 6 patients, rejected for 3 and cut at the cap for 1 ([results](evals/overview.md#medical-overview-second-run-2026-12-13)).

## Tried and not kept: file names as document ids

In the mixed chat the model often sends a file's name where a tool wants the document's id. The tool refuses it, and the model spends calls finding the id. On 2027-01-01 a change let the tools take a name that matches exactly one document in the chat's scope. Nothing the model is sent before its first tool call changed, so a live run of the mixed chat asked the model only for 15 replies on the 6 questions where this happens, and reused 65.

| Finding | Cause | Evidence | Fix | Before → after |
|---|---|---|---|---|
| A file name sent as a document id is refused | Tool | 9 of the mixed chat's 10 refused calls, in 6 of its 38 questions | File names accepted; tried, measured and not kept | refused calls 10 → 4, but questions passed 38/38 → 35/38, one with a wrong value shown |

| The 6 questions | Before | With the change |
|---|---|---|
| Passed | 6 | 3 |
| Passed on the first try | 3 | 1 |
| Right tools | 3 | 3 |
| Tool calls | 28 | 23 |
| Refused calls | 10 | 4 |
| Extra calls | 20 | 15 |
| Model turns | 29 | 21 |
| Model time | 707 s | 643 s |

**The refusal was doing useful work.** The three questions that failed ask for an invoice's total, and on each the model first asks for a line item instead. Refused, it listed the invoices, and that list holds the totals. With the name accepted it got the line item and never saw the list. On one question it gave the first line's amount, 1,425.00, as the total, which is 3,624.15. On the other two it kept asking for line items until it reached the limit of six tool calls. The three questions about lab results alone still passed, with 13 calls down to 6.

**So the tools still refuse a file name.** The change saved some steps and cost right answers. The rule set before the run was that a question that stopped passing, or a wrong value shown, ended the trial, so nothing was tuned and no question was asked again for a better sample. This is one sample on 6 questions. The published results and recordings are those of the code without the change.

## Left open, on purpose

- **A parse reaches its 8192-token cap on one document only.** Across every committed recording, each parse that hit the cap is on d25, the four-page lab report of 60 results that the dataset made to go past the output cap: 6 parses by `gemma4:e2b` in the end-to-end recordings (3 in its own run and 3 as the fallback in `qwen3.5:4b`'s; one stopped at 7,840 tokens, when prompt and reply filled the 16,384-token context) and 7 in the reasoning-stage recordings of 2026-11-22 (6 by `gemma4:e2b`, 1 by `qwen3.5:4b`). Every medical parse reply over 4,000 tokens is d25's, the longest 8,110; no finance parse passed 5,400 and no repair re-parse 1,800. A capped reply is never used: its part is refused, and d25 goes to review with either model. Raising the cap would make every recorded parse request stale for one document. Next step: the maintainer's call, on these numbers.
- **The chat's answer check doesn't tell an invoice's total from a line's amount.** It checks that a number is on the line the answer cites, not that the line is the one the answer names, so it let the wrong total in [the trial above](#tried-and-not-kept-file-names-as-document-ids) through. No chat run of the code as it stands has shown such an answer, but the check would not stop one. Next step: a stricter check, so that an amount given as a total must be cited to the total's line, with its own class of injected fault.
- **The chat's 240-second deadline** was not changed. In a five-question test, unloading the model between questions to save memory made answers 2.7 times slower and freed little memory, so the runs kept the model loaded. In round 2's chats, no answer passed the deadline; one stopped at the limit of six tool calls. The MCP eval has no deadline, and three of its patient answers took longer than 240 s, one of them 29 minutes while the machine was paging; in the app those would have timed out. Next step: none until a chat run shows timeouts again.
- **The answer keys' currency convention.** A model that writes "Rs." as a value of its own is scored as reading an extra value. The keys are not edited to suit a model.
- **An MCP client still gives some sums and counts without their citations.** In round 3, three of five sums and the one count scored came with code's number alone, though the server's instructions now ask for every citation the tool gave. No number was wrong. Next step: none in the server; a client that needs citations has to check for them, as the in-app chat does.
- **An MCP client still writes some citations its own way.** Two patient answers placed the right value at its line in words ("page 1, line 18") instead of citing it, and one invoice answer cited an id with a character dropped. A client that needs citations has to check for them, as the in-app chat does. (A malformed `find_folders` call no longer stops the invoice MCP eval, and the patients' MCP eval has run with the server's instructions; see [After round 4](#after-round-4-both-mcp-evals-in-full).)
- **The same request can get a different reply.** A count question failed in a canary and passed in the full run minutes later, with the same request and seed. One run is one sample, and a small cell, such as the mixed chat's 4/8 value questions, says little on its own; each carries its interval. A reply reused from a canary, or from an earlier run, is one draw too: round 3's 67/67 patient chat holds 61 questions answered wholly from the round before.

## What wasn't done

- No check was relaxed to make a run pass, no fault check's baseline was lowered, and no answer key, committed report or history entry was edited. Round 3 added two fault classes to the chat fault checks, with baselines at their measured counts.
- Every fix was tested with no model first: unit tests, the fault checks at or above their baselines, and the evals run through their live path with ideal answers.
- Every full run in rounds 1 and 2 had a canary first; round 3's had none. Every chat run was replayed from its recordings, and every MCP run of rounds 1 and 2 scored again from its kept exchanges, before its results were written down. Round 3's invoice MCP run stopped before it wrote any, so its 22 scores are the eval's own, not scored again. Both MCP runs after round 4 were scored again from their kept exchanges, with the same results.
