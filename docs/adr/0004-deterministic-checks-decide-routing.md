# 0004. Deterministic checks decide what a clinician must review

- **Status:** Accepted, 2026-11-07 (validators) and 2026-11-09 (signals); checks added 2026-11-13; validator 10 and LC-19 added 2026-11-17; LC-20 added 2026-11-20; validators 11 and 12, LC-23 and LC-24 added 2026-11-23 ([0013](0013-model-choice-after-the-first-live-evals.md)); holes a code review found closed 2026-11-24. Built. Amended 2026-12-05 by [0018](0018-domain-packs.md): routing on deterministic checks, the severities and the signal kinds are the core's rule for every domain pack; the validators and signals listed here are the medical pack's, and each pack lists its own.

## Context

The pipeline's safety rests on catching what the model gets wrong. A model judging a model's output is neither repeatable nor calibrated at 4B parameters, and a threshold on a confidence score can't be chosen without measured data. Plain code can check a record against the text it cites, every time, in milliseconds. "Low confidence" also has to mean the same thing to the router, the reviewer and the evals.

## Decision

**Validators are code** (`scripts/src/domains/medical/validators/`), never a model. They return findings (validator, severity, message, item, field, page, lines):

1. **Source:** every value is on its cited lines as whole tokens after Unicode (NFKC) and whitespace normalisation, case-sensitive ("10" is not in "10.4", and a "5" printed as "<= 5" is not the value). A result's panel must be the heading its row is under (or the panel carried over from an earlier page); a medicine's dose must be on its own line or on the lines that continue it, never on another medicine's. A quote may be the whole cited line or an exact whole-token part of it.
2. **Text layer:** where the PDF has one, each value is also in PyMuPDF's text of the page, **in its own row**: near the item's test or medicine name, in a window as wide as its cited row, with whitespace removed and the item's own reference ranges taken out. A number must be there whole, not as part of a longer one. This is the only check that sees a vision misread. Images have no such check, and that risk is accepted; a second model reading every page was judged too slow.
3. **Units and ranges** consistent; **3b:** a value equal to one of its own range bounds, printed nowhere else on its row, was probably read from the range.
4. **Flags:** printed against computed.
5. **Remark placement** by position.
6. **Medicines:** every medicine line in the record and every record medicine on a line; **6b:** every data row of a lab results table cited by a result.
7. **Dates** real and consistent. 8. **Coverage:** lines no item uses, shown only. 9. **Patient match:** the printed patient against the one the document was uploaded to. A name of initials only never matches. IDs are compared without case or spacing, so an organisation can't register two MRNs that differ only in those (a unique index, 2026-11-24). Whether a printed ID is the hospital's is read from the label on the cited line, not from the quote. When the patient is known but no printed name, patient ID or date of birth was read, the document can't be tied to them and goes to review (LC-22, added 2026-11-21), rather than passing its checks with no patient check at all.
10. **Duplicates:** no item read twice: two items of a kind that say exactly the same thing on overlapping cited lines are one printed item parsed twice. Different items may share a line (several vitals on one line), so only an exact copy counts.
11. **Field placement:** each printed part in its own field: no strength left in a medicine's name when its strength is empty, no frequency as the dose, no printed flag left in a value when its flag is empty (a trailing "L" with no unit is litres), no unit left out that the row's unit column prints (added 2026-11-24), no value taken from the row's reference column when the result column prints another, and no reference range left out that the row's reference column prints (both added 2026-12-04), and an allergy's text holding its own substance and reaction. 12. **Header row:** no result read from a results table's header or separator row, also when its citation takes in more lines. Both were added after the first live evals found these in records that passed every other check.

**Severity decides the route.** An **error** means the parse may be wrong, so it goes to repair (1, 5, 6, 6b, 10, 11, 12). A **flag** means the document itself is in doubt, which re-parsing can't change, so it goes to a clinician (2, 3, 3b, 4, 7, 9). An **info** finding is shown in review only.

**Low confidence is a fixed list of signals** (`SIGNALS` in `scripts/src/pipeline/signals.py`, assembled from the signals the core raises itself and each domain pack's own, its `signal_rows`), each with an id, a level (field or document) and the reason shown to the reviewer. Reasons are stored as `"LC-nn: <reason>"` or `"LC-nn [field]: <reason>"`, so they are machine-readable and the wording comes from one table.

- **Routing signals are deterministic** (LC-01 to LC-24): an unreadable line (cited or not), a page not fully read, a text-layer disagreement, a value or medicine not in the source after repair and the fallback, a dropped medicine or results row, a misplaced remark, a parse that never fit, inconsistent units, a flag mismatch, an impossible date, an undated document, a wrong patient, type `other`, a classifier disagreement, a value taken from its own range, a prompt possibly cut to fit the context, an item in the record twice, parts of a split document that print different patient details or dates (the merge keeps the first part's, so the other would otherwise vanish; every part is compared with every other, and a conflict found once is kept through every repair), a page that prints the transcription's end marker (Ollama stops a reading there, so the rest of the page would be dropped without an error; seen in the page's text layer, or as reply text after the marker), a patient not confirmed because nothing naming them was read, a printed part in the wrong field (LC-23), a result read from a table's header (LC-24). Any one ends the document in `needs_review`.
- An error becomes a signal only if it survives repair and the fallback; a flag is a signal at once; info never routes. A repair or fallback parse with more errors than the best parse validated so far is discarded: the record, its findings and its provenance stay the best parse's (the later one on a tie), while the next repair still carries on from the last reply, so no model request changes. So a document that gives up keeps its best record, never a repair that made it worse.
- **Operational signals** (fallback used, repairs needed, a model switched off or on) describe the run, are stored and shown, and never route.
- **Model-judged signals** (an LLM-as-a-judge score, the two models disagreeing) have a slot but are recorded only. Promoting one to routing is a new decision that cites eval results calibrating it.

## Alternatives rejected

- **An LLM as the judge, or the model's own confidence.** Not repeatable, not calibrated, and any threshold would be arbitrary.
- **Fuzzy value matching.** Would let "10.4" pass for "10".
- **Comparing with the text layer per page.** A misread that matched a number elsewhere on the page passed; fault injection showed it.
- **Routing on fallback use.** The fallback's output is judged on its merits by the same checks.

## Consequences

- Every flagged value has a named reason a clinician can read and an eval can count. The checks are measured as detectors ([0009](0009-measured-evals.md)), so their blind spots are known by count: misreads on pages without a text layer, a one-letter value matching inside another cell, results printed as lines rather than a table row.
- Findings quote document text, so they are masked before they are stored on telemetry rows ([0008](0008-patient-data-protection.md)).

## What would change it

A fault class the checks keep missing, a clean document they keep flagging, review outcomes showing a signal is mostly false alarms, or eval data calibrating a model-judged signal.
