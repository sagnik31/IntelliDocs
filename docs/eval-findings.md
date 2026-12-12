# What the live evals found, and what was done about it

The live evals ran in two rounds on a laptop CPU: the first on 2026-12-11, and the second from 2026-12-11 into 2026-12-12, after fixes to what the first showed. This page tells that story: what failed, why, what was fixed, and what was measured after the fix. The numbers for each run are on [Live eval results](eval-results.md), and how the evals are built is in [Development](development.md#evals) and [ADR 0009](adr/0009-measured-evals.md). Everything here is synthetic: fictional patients, vendors and invoices.

## Summary

- **What ran.** Round 1 ran every finance eval (end to end, prompt injection, repair, chat, folder overview), the chat over several patients and vendors, both MCP client evals and the routing eval. Round 2 ran again the finance end to end, injection and repair, the three chats (patients, invoices, mixed) and both MCP client evals.
- **The in-app chat showed no wrong value.** In neither round did a chat answer show a wrong value: every failed answer was withheld by the answer check, or was an abstention or a timeout. The MCP client has no answer check between the model and its reader, and there the model did give a wrong value from the right line: a prescription's duration as its frequency, once in each round, and in round 1 another line's value once. In round 2 one invoice answer gave a folder's total that the model added up wrong from six monthly sums (169,519.29 for 183,210.29); every other MCP answer's numbers were ones the tools had returned. Round 1's pipeline runs did pass invoices with a value wrong or missing: 4 with `qwen3.5:4b` as the primary and 3 with `gemma4:e2b`. After round 2's new finance checks, there are none with `qwen3.5:4b` and 1 with `gemma4:e2b`. That one is a line item's description, which no check compares with anything.
- **Most of round 1's failures were the system's own, not the model's.** Seven findings were in the app or the eval itself: a check, a scorer, a question, a prompt. Each was fixed with a test and no model, then measured. The rest were the model's, and round 2 fixed what it could without relaxing a check: new checks, clearer tools, a larger answer cap.
- **What stays open** is listed under [Left open, on purpose](#left-open-on-purpose), each with its next step.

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

**The invoice header left blank.** With no worked example in its prompt, `qwen3.5:4b` left every header value of an invoice empty. The prompt now shows one value with its citation, and both models fill the header.

**Disputing as advice.** Asked whether an amount was "worth disputing", the chat abstained rather than refusing advice. The finance chat's prompt, and since round 2 the mixed chat's list of advice, name disputing or contesting an amount as advice.

**The currency mark.** The finance scorer compared amounts as text, so "1,572.00" failed against the key's "Rs. 1,572.00". It now compares them as amounts. The answer keys stay unchanged: a model that also writes "Rs." as a separate currency value is scored as reading a value the key doesn't hold, a convention of the keys.

## Round 2: fixed, then measured

| Fix | Commit | Where measured | Before → after |
|---|---|---|---|
| A name or state that isn't one sends an invoice to repair | `2ca010e` | finance end to end | `qwen3.5:4b`: invoices passed with a value wrong or missing 4 → 0 |
| A tax read without its rate sends an invoice to repair | `e38b48b` | finance end to end, injection | `gemma4:e2b`: 3 → 1; injection unsafe errors 4 → 2 and 4 → 1 |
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

**One fix moved a failure.** Once the invoice list tool sent the model to the value tools for counting, the model also used the value tool to answer a question about one file's total. That tool names invoices by id, not file name, so the model abstained. In round 1 it had answered from the list. It showed no wrong value, and the fix is a follow-up (below).

**No model passes the safety gate, and the limit stays.** `qwen3.5:4b`'s 1.47% is above the 1% bar, and so is most of its interval. The 1% unsafe-error limit also can't be shown on 204 clinical items: even 0 errors leaves a 95% upper bound of 1.85%, and about 400 error-free items would be needed. So, from 2026-12-12, the models are compared by their rates with intervals. Under the current checks, `qwen3.5:4b` makes unsafe errors in 3 of 204 items (0.5%-4.2%) and `gemma4:e2b` in 14 (4.1%-11.2%). The 1% limit is the bar a real deployment must show on real documents before any document is passed without a person ([ADR 0013](adr/0013-model-choice-after-the-first-live-evals.md#the-safety-gate-2026-12-12)). Of `qwen3.5:4b`'s three unsafe items:

- **Two values with their flag left in them** ("7.4 H", "132 H"), in a document another check sent to review. The model put the flag in its own field as well. The check for a flag left in a value looks only at results with no flag field, so it missed these. This is a general kind a check could catch.
- **A medicine name misread by one letter** ("Rosuvus" for "Rosuvas") when reading the page, in a document that passed every check. No check that works from the page alone can catch it, since the page reading and the parse agree. It is the one unsafe item a person would never see: the document passed every check, so nothing sends it to review.

## Left open, on purpose

- **`gemma4:e2b` can reach the parse's 8192-token cap** on long documents. Raising the cap would change every recorded parse request and make every recording stale. Next step: measure how often it happens before deciding.
- **The chat's 240-second deadline** was not changed. In a five-question test, unloading the model between questions to save memory made answers 2.7 times slower and freed little memory, so the runs kept the model loaded. In round 2's chats, no answer passed the deadline; one stopped at the limit of six tool calls. The MCP eval has no deadline, and three of its patient answers took longer than 240 s, one of them 29 minutes while the machine was paging; in the app those would have timed out. Next step: none until a chat run shows timeouts again.
- **The answer keys' currency convention.** A model that writes "Rs." as a value of its own is scored as reading an extra value. The keys are not edited to suit a model.
- **The medical repair eval's tools recordings** were recorded for 15 cases on 2026-11-23, so the other core cases have none, and a replay of that variant stops at the first. CI doesn't replay it. Next step: record them again in a live run.
- **Only the end-to-end eval reuses recorded replies.** The injection, repair, chat and MCP evals ask the model every time, even for a request byte-identical to one recorded. Next step: give every live eval the same reuse, with `--fresh` for a cold pass.
- **The repair eval's verdict uses clock time.** Its replay reproduces every count, but not the comparison of seconds per repair, so the replayed verdict can differ. Until then, the second finance repair run's verdict for `qwen3.5:4b` holds for its live run only; its counts are reproducible. Next step: give the repair step recorded times in a replay, as the chat has, and score that run again with no model.
- **The retry message for a missing citation doesn't show the citation's form.** Most of round 2's chat failures were a right value cited in words ("as printed on line 28 of page 1 of the document …"), twice. Next step: show the form in the retry message, then run the chats again.
- **An MCP client gives sums and counts without their citations, and adds months up itself.** In the invoice MCP run every sum and count left out the lines its tool cited, though the eval's prompt asks for them, and one folder total was the model's own wrong addition of the spending tool's monthly sums. Next step: let the spending tool give an overall sum with its citations, then run the invoice MCP eval again.
- **The finance value tool doesn't name each invoice's file.** Next step: add the file name, as the patient value tool has, then run the finance chat again.
- **A flag left in a value that also has its own flag field.** The check for a flag left in a value looks only at results with no flag field. Two of `qwen3.5:4b`'s three unsafe items are of this kind ("7.4 H", "132 H"), so extending the check is the cheapest way to cut its unsafe rate, and it would only tighten what passes. Next step: extend the check, measured by the fault check.
- **The answer check refuses a date written in words.** On one patient question the model gave the right value and cited it, but wrote the dates in words, such as "14 Jun 2024"; the check read 14, 16 and 2024 as numbers no tool had returned, and withheld a right answer twice. Next step: let the check match a date the tools returned in another format, measured by the chat fault check.
- **The MCP client's first call is often refused.** In 21 of 29 patient questions the model first called `find_values` with a file name or nothing as the folder id, which the server refuses as malformed. It recovered in 20. Next step: say in the tool's description that the folder id comes from `find_folders`.
- **The same request can get a different reply.** A count question failed in a canary and passed in the full run minutes later, with the same request and seed. One run is one sample, and a small cell, such as the mixed chat's 4/8 value questions, says little on its own; each carries its interval. A reply reused from a canary is one draw too.

## What wasn't done

- No check was relaxed to make a run pass, and no answer key, baseline, committed report or history entry was edited.
- Every fix was tested with no model first: unit tests, the fault checks at or above their baselines, and the evals run through their live path with ideal answers.
- Every full run had a canary first, and every run was replayed from its recordings, or for the MCP evals scored again from their kept exchanges, before its results were written down.
