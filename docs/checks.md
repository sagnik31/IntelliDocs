# Checks and review codes

What code checks on every document, and what each code on a review screen or in an eval report means. A model never decides whether a document needs a person; the checks below do ([ADR 0004](adr/0004-deterministic-checks-decide-routing.md)).

## From a check to a person

Each check reads the finished record against the page's numbered lines and returns findings. A finding's severity decides what happens next:

| Severity | What it means | What happens |
|---|---|---|
| Error | The parse may be wrong | The model parses the part again with the problem listed, then the fallback model tries. If the error survives both, the document goes to a person |
| Flag | The document itself is in doubt, so parsing again can't help | The document goes to a person at once |
| Info | Worth showing | Shown in review only |

A repair that leaves more errors than the best parse so far is discarded, so a document that runs out of tries keeps its best record.

Every reason a document can need a person has one code, the same in every domain pack, in the review screen, the database and the eval reports. A test keeps the tables below in step with the code.

- **LC-nn** sends the document to `needs_review` and marks the value it is about.
- **LC-In** is shown in review and never sends a document there.
- **OP-n** says how the run went, and never sends a document to review: the fallback model's output is judged by the same checks as the primary's.
- **MJ-n** is reserved for a model's judgement. It can be recorded, but it can't send a document to review until evals show it is calibrated.

## Codes every pack shares

| Code | Reason shown |
|---|---|
| LC-01 | The page marks this text as unreadable. |
| LC-02 | A page was not fully transcribed; content may be missing. |
| LC-03 | The value differs from the PDF's own text. |
| LC-04 | The value is not on the line it cites. |
| LC-08 | The document could not be parsed into a record. |
| LC-11 | A date is impossible, or out of order. |
| LC-12 | The document is undated. |
| LC-14 | Document type not supported; not parsed. |
| LC-15 | The model's document type and the keyword check disagree. |
| LC-18 | A model's input may have been cut short; content may be missing. |
| LC-19 | This item is in the record twice, read from the same lines. |
| LC-21 | The page prints the end-of-page marker; its reading may stop early. |
| LC-30 | The domain was chosen by the embedding model; confirm it. |
| LC-31 | Pages of the document read as different domains; choose its domain. |
| LC-32 | No name could be read to file the document; choose its folder. |
| LC-33 | The domain could not be decided; choose it. |
| LC-I1 | No PDF text layer, so the reading has no independent check. |
| LC-I2 | Transcription lines that no extracted item uses. |
| OP-1 | The fallback model produced the record. |
| OP-2 | The parse was repaired before it passed. |
| OP-3 | A model was switched off or back on by the circuit breaker. |
| MJ-1 | A judge model's score for the extraction (not calibrated). |
| MJ-2 | The two models read the value differently (not calibrated). |

## The medical checks

`scripts/src/domains/medical/validators/`. The numbers are the ones code comments and eval reports use.

| No. | Check | Severity | Code |
|---|---|---|---|
| 1 | Every value is on the lines it cites, as whole tokens and case-sensitive: "10" is not in "10.4", and "5" is not "<= 5". A result's panel is the heading its row is under, and a dose is on its own medicine's lines | error | LC-04 |
| 2 | Where the PDF has its own text, the value is there too, in its own row. This is the only check that sees a misread page, which is why every page's text layer is read | flag | LC-03 |
| 3 | Units and reference ranges are consistent | flag | LC-09 |
| 3b | A value isn't one of its own range's bounds, unless the row prints it again | flag | LC-16 |
| 4 | The printed flag agrees with the flag computed from the range | flag | LC-10 |
| 5 | A remark is on the test or panel it is printed beside, by position | error | LC-07 |
| 6 | Every medicine line has an entry, and every medicine is on a medicine line | error | LC-05, LC-06 |
| 6b | Every data row of a results table has a result | error | LC-17 |
| 7 | Dates are real and in order | flag | LC-11 |
| 8 | Lines no item uses are listed | info | LC-I2 |
| 9 | The printed patient matches the folder the document was uploaded for or moved into | flag | LC-13, LC-22 |
| 10 | No item is read twice from the same lines | error | LC-19 |
| 11 | Each printed part is in its own field: no strength in a medicine's name, no frequency as a dose, no flag in a value, no unit or range left out that the row prints, and an allergy's text holds its substance and reaction | error | LC-23 |
| 12 | No result is read from a table's header or separator row | error | LC-24 |

**Matching a patient is strict on purpose.** A name of initials only never matches. Printed and stored hospital numbers are compared without case or spacing, and whether a printed number is the hospital's is read from its label. A folder without a hospital number doesn't weaken the check: a document that names its patient only by such a number goes to review (LC-22).

| Code | Reason shown |
|---|---|
| LC-05 | This medicine is not on a line that holds a medicine. |
| LC-06 | A medicine line has no entry in the record. |
| LC-07 | The remark is not printed by the test or panel it is on. |
| LC-09 | Units or reference ranges are inconsistent. |
| LC-10 | The printed flag differs from the flag computed from the range. |
| LC-13 | The printed patient does not match the patient uploaded to. |
| LC-16 | The value may have been read from its own reference range. |
| LC-17 | A row of a results table has no result in the record. |
| LC-20 | Pages of the document print different patient details or dates. |
| LC-22 | No patient name, ID or date of birth was read; the patient is not confirmed. |
| LC-23 | A printed part is in the wrong field: a strength in the name, a frequency as the dose, a flag in the value, a unit left out, or an allergy without its own parts. |
| LC-24 | The result is read from a table's header, not a row of results. |
| LC-I3 | A range, flag or unit that code could not read. |

## The finance checks

`scripts/src/domains/finance/validators.py`. What each one compares, with its rounding and tax rules, is on [Finance](finance.md#the-checks).

| Code | Reason shown |
|---|---|
| LC-40 | Quantity times unit price is not the line's amount. |
| LC-41 | The line amounts don't add up to the subtotal. |
| LC-42 | The subtotal, taxes, cess and round-off don't add up to the total. |
| LC-43 | A tax amount is not its rate times the taxable amount. |
| LC-44 | A GSTIN's format or check character is wrong. |
| LC-45 | The taxes don't fit the supply: CGST and SGST in equal halves within a state, IGST between states. |
| LC-46 | The due date is before the invoice date. |
| LC-47 | The invoice number, date, vendor, buyer or total was not read. |
| LC-48 | Another invoice has the same vendor and number. |
| LC-49 | A vendor's or buyer's name was read with the transcription's markup, or is a label such as "Bill To:". |
| LC-50 | A state or place of supply as read names no state. |
| LC-51 | A tax rate or its taxable base is missing or unusable. |

## What code works out from a medical value

The model copies what is printed; code derives the rest and marks it as derived ([ADR 0003](adr/0003-printed-and-derived-values.md)). Where the page leaves room for a guess, nothing is derived.

- **Numbers.** Only when the whole text is one number, in Indian or international grouping ("2,45,000" is 245000). "<0.5", "2-4" and "Nil" keep their text and get no number.
- **Flags.** Computed only when exactly one range is printed, with bounds, in the value's own unit. A sex- or age-specific range is never chosen for the reader. The printed flag is kept beside the computed one, and a disagreement goes to a person.
- **Units.** Converted from a fixed table (`domains/medical/derive/units.py`). An analyte or unit that isn't in it is never converted, so values in different units never share a trend.
- **The document date.** A lab report's report date, else its collection date; a prescription's own date only. Dates are read day first. A document with none is undated: listed last, left out of trends, and sent to a person, who can add the date as a correction.
- **Remarks.** Attached by position, never by meaning.

## How the checks are measured

`python -m evals.faultcheck` injects one mistake at a time into correct records and counts how many the checks catch: 1471 of 1503 for medical and 421 of 429 for finance. CI fails if either count drops below its committed baseline, so a check can't get weaker unnoticed ([Running the evals](evals/running.md#evals)). What the checks still let through is on [Limitations](limitations.md).
