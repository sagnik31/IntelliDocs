# Limitations

What IntelliDocs does not do yet, and what its checks let through, as of 2026-12-15.

**In short.** IntelliDocs is a personal research project measured on synthetic documents only; it has not been tried by clinicians, accountants or on real documents, and it is not a medical device. Small local models make reading errors on a CPU. The deterministic checks catch most of them and send the document to a person, but some wrong values pass (below, each with its evidence), so no document is passed as verified without a person. The project runs 4B models on a laptop CPU on purpose: if the checks make a small model safe enough to trust, they hold for a stronger one, so the evals measure that floor, not what the design could do with a stronger model.

## Measurement and validation

- **Not validated clinically or on real documents.** The synthetic datasets were built by the same hands as the checks. Their pages are clean renders: straight, at 150 DPI, in one font, with no noise, skew, blur, stamps or handwriting, and invented layouts. The eval scores are best-case numbers for clean printed documents ([Running the evals](evals/running.md#synthetic-dataset)).
- **The 1% safety bar is set for real documents, so this dataset can't clear it.** Under the current checks, a replay puts `qwen3.5:4b` at 1 unsafe error in 204 clinical items (0.49%, 95% CI 0.1%-2.7%, [replay of 2026-12-23](../scripts/evals/reports/2026-12-23-replay-e2e/report.md)) and `gemma4:e2b` at 14. Even 0 errors in 204 items would leave an upper bound of 1.85%, so 1% has to be shown on many more real documents; until then the models are compared by their rates and intervals ([ADR 0013](adr/0013-model-choice-after-the-first-live-evals.md#the-safety-gate-2026-12-12), [Eval results](evals/pipeline.md#under-the-current-code)).
- **No document is verified without a person.** One that passes every check ends `checks_passed`: done, labelled as read by no person, and its values reach the folder's summary unread. Only flagged documents wait for a sign-off ([ADR 0011](adr/0011-clinician-review.md), [ADR 0013](adr/0013-model-choice-after-the-first-live-evals.md)).
- **Signal precision and the escape rate have no numbers.** How often a review signal is a false alarm, and how many wrong values reach a `checks_passed` document in use, need reviewers' work on real documents. Audit samples exist to measure the second ([How it works](how-it-works.md)).
- **Every live run is one sample on a small set, on a CPU that is not fully deterministic.** The same request with the same seed has given different replies, and some runs reuse earlier recorded replies for unchanged requests; each result carries its 95% interval, and most are wide ([What the evals found](eval-findings.md#left-open-on-purpose)).

## Reading the page

- **Vision misreads are only caught where a PDF has a text layer.** A scan or photo has no independent text to compare the model's reading with, so a value read wrongly but consistently passes. With a text layer, each value is looked for in its own row, so a misread that matches another row's number is still caught. The fault check caught 110 of 130 such misreads; all 20 it missed were on pages without a text layer ([Running the evals](evals/running.md#evals)).
- **A misread medicine name on an image page passes.** The first live evals found one ("Rosuvus" for "Rosuvas") in a document that passed every check. There is no list of medicine names to check against ([What the evals found](eval-findings.md#round-2-fixed-then-measured)).
- **Phone photos get no preparation, and a document is one file.** A JPG or PNG is sent to the model as it is, at its own resolution: no deskew, crop, rotation or contrast fix, and no check that the image is sharp enough to read. A document photographed as several images is several documents; combine them into one PDF first. The end-to-end datasets hold no photos.
- **Handwriting is not detected or measured.** A handwritten prescription is read like a printed one, and nothing marks it as harder; the datasets hold none.
- **A page too long for one call is joined only when its halves agree exactly.** A capped page is read again as two overlapping halves and joined on a run of identical lines. A page in two columns or with long paragraphs rarely joins, so it keeps no lines and goes to review.
- **A page that prints the end-of-page marker is caught only through its text layer.** Ollama drops the marker from the reply, so on a scan or photo that prints it the rest of the page is lost with no sign; with a text layer, the document goes to review (LC-21).
- **A parse can reach its 8192-token cap on a very long document.** In every committed recording that happens only on d25, a four-page report of 60 results built to pass the cap, mostly with `gemma4:e2b`. A capped reply is never used: the other model is asked, and when both reach the cap the document goes to review. No value is lost silently ([What the evals found](eval-findings.md#left-open-on-purpose)).
- **No medical codes or brand-to-generic mapping.** Medicines are kept as written, and no LOINC, SNOMED or RxNorm codes are assigned: the local models aren't reliable enough to map them.

## What the checks let through

- **A lab result printed as a line of text can be dropped unnoticed.** Every row of a results table must become a result, but leaving out a result printed as a line is only an information note, so the document can still end `checks_passed`: 6 of 167 dropped results in the fault check. Such a line has no unit column either, so a unit left out of it passes (6 of 154) ([Running the evals](evals/running.md#evals)).
- **A value equal to its own range bound, printed in its own cell, is taken as the value.** One printed only inside the range is sent to review (153 of 153 caught).
- **A discharge summary with no such heading can be parsed as a prescription.** A heading naming a discharge summary, note, card or certificate keeps it from being parsed; without one, if the model also calls it a prescription, nothing flags the type (LC-15, [ADR 0002](adr/0002-two-model-steps.md)).
- **What the invoice checks can't see.** They check a document against itself: arithmetic, GST rules, a GSTIN's check character, dates, a party name that is markup or a label, a state that is not a state, a tax read without its rate, and duplicates. A misreading those rules accept passes on a scan with no text layer: an invoice number, a date, a line's description (one live case: `gemma4:e2b` on i05), or a real but wrong name or address. So does a GSTIN that is well formed but not registered (nothing is looked up), an HSN or SAC code, a rate wrong for the goods, and an amount in words ([Finance](finance.md#review), [Eval results](evals/pipeline.md#finance-end-to-end-second-run-2026-12-12)).
- **Four document types are parsed.** Lab reports and prescriptions (medical), tax invoices and receipts (finance). Another medical or finance document (a discharge summary, a quotation) is kept, transcribed and sent to review, not parsed; an *other* document is kept and transcribed, never parsed, and the chat never reads it.

## Routing and filing

- **Routing is measured on synthetic documents only.** On the routing set the rules sent no document to a wrong domain; on 30 held-out documents the rules decided none, and the embedding model placed 17, all rightly, and left 13 to you. No mistake in 30 still allows a true rate of about one in nine, and one wrong first choice led by 0.0915, just under the margin of 0.10. A document the model places waits for you to confirm it; one a rule places does not ([Eval results](evals/routing.md#routing-2026-12-11), [ADR 0019](adr/0019-intellidocs-routing-filing-and-folders.md)).
- **A mixed document is not split.** A lab report scanned with its bill is one file of one domain, which you choose; upload the parts separately to have both read.
- **Two people with the same name share a folder.** Filing uses the printed name's normalised key and compares no age, sex or date of birth, so two people, or "Deccan Steel Traders" and "Deccan Steel Traders Pvt. Ltd.", share a folder until you split it. A vendor's GSTIN is not used for filing.
- **One name printed two ways makes two folders.** A misread letter, a reversed name or a word split or joined opens a second folder until you merge them. The filing fault check measures both limits ([Running the evals](evals/running.md#evals)).
- **Without an MRN, matching a document to a patient's folder rests on the name and date of birth.** A document that names the patient only by a hospital ID can't be compared with a folder that has no MRN, so it goes to review (LC-22), the safe direction ([ADR 0015](adr/0015-patient-records-on-the-desktop.md)).

## Questions and the MCP server

- **The chat's answer check proves each number is in the lines cited, not that they are the right lines.** An answer that gives a range bound, or another number of the same line, as the value passes: 8 of 174 changed digits and 1 of 174 line numbers given as the value in `evals.chat_faultcheck`. The chip beside the value links to the line, so the reader can see it ([ADR 0017](adr/0017-questions-on-a-patients-records.md)).
- **The chat's rule against naming someone else knows only full folder names.** A question or reply naming, in full, a patient or vendor outside the scope is stopped; one by first name alone, in another order, or with no folder is not. Their records aren't in reach, so the most it can show is cited values from the scope under a wrong label.
- **Advice worded in ways code doesn't know relies on the model's own refusal.** Code refuses plain requests for advice before any model is asked.
- **A long answer can run out of time.** An answer may take up to 1024 tokens and 240 seconds; on a laptop CPU with little free memory, a long answer over a large folder can still time out and is then withheld.
- **An MCP client has no answer check.** The server's tools cite every value, but what the client's model writes reaches its reader unchecked. In the latest runs (2026-12-13, `qwen3.5:4b`) no answer gave a wrong number, but three sums and both counts about invoices came without their citations, and two patient answers placed a citation in words ([Eval results](evals/mcp.md#mcp-client-invoices-fourth-run-2026-12-13), [patients](evals/mcp.md#mcp-client-patients-third-run-2026-12-13)).

## Summaries

- **The overview check tests only two omissions.** It rejects an overview that leaves out a recorded allergy to a named substance or a medicine on the latest prescription, by their words, not their meaning. A flagged group of results, a stated diagnosis or a trend can still be left out ([Overview judge](eval-judge.md)).
- **The overview check is strict and literal.** A number counts as in context when a nearby word names what it belongs to, so two tests that share a unit in one list can still trade values, and an ordinary word missing from its fixed list leaves the overview out.
- **Only a patient's or vendor's folder has a summary.** Custom folders, Unassigned and Other documents have none; their **Ask** tab answers questions about them ([How it works](how-it-works.md#folder-summaries)).
- **Trends are a table, not a chart.** A patient's results over time are listed by date with "rising" or "falling" worked out by code; there is no chart.

## Processing

- **A stop takes effect at the model's next chunk.** Stopping a document being read closes the model's reply at its next chunk; while Ollama is still reading a long prompt it sends none, so the model may stay busy until it starts to answer ([How it works](how-it-works.md#runs-traces-and-replay)).
- **A trace can have gaps.** Spans are dropped rather than slow a request when their queue is full, and stored ones are deleted after 30 days by default; the trace page says how many spans lost their parent.
- **Offline replies are for development only.** They answer from the synthetic datasets' recordings and keys, so any other document fails; they can't be turned on in the desktop app ([Setup](setup.md#configuration)).
- **The documents list shows 500 at a time**, with **Older documents** for the next; a pick for Ask, Export, Delete or Stop holds at most 200 documents.

## Access and deployment

- **Access control is built for one organisation on one machine.** Accounts, sessions, roles, folders shared within an organisation and the audit log work ([How it works](how-it-works.md#accounts-and-login)). Left out: verifying medical registration numbers; email (an admin hands over setup and reset links); a second factor; per-folder or per-department access and break-glass access; creating the first admin outside the command line; encryption at rest for uploads and the database; TLS, which is the deployer's job; a login limit shared across API processes; and showing an admin failed logins with an unknown email.
- **The dev server has no script policy.** `npm run dev` injects inline scripts for hot reload, so it sets only `frame-ancestors 'none'`; the built app carries the strict policy in `frontend/vite.config.js`, the baseline for any deployment.
- **Hosted models are less reproducible than local ones.** A hosted provider gives no weight digest and may ignore the seed, and records a total time only. The provider presets' handling of the seed and of turning thinking off is untested against the live services ([Setup](setup.md#model-providers)).
- **The Windows desktop app is for one person and isn't code-signed.** SmartScreen warns on its installer (the published SHA-256 is the check), it updates only when asked, it runs on Windows x64 only, and its models are the user's own Ollama's, which may differ from the evaluated ones ([Windows desktop app](desktop.md#limitations)).
- **No container setup.** CI runs on GitHub: Go, Python with the fault checks, the frontend, and the eval replays.
