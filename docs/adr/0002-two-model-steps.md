# 0002. Reading a page takes two model steps: transcribe it, then parse the text

Accepted 2026-11-08.

## Context

A vision model can turn a page image straight into JSON. But then the image is the only source, and no code can read it to check a value. Small models also read worse when they must fill a strict schema at the same time, and a long page can run past the output limit.

## Decision

1. **Transcribe first.** Each page image becomes numbered lines of text. That text is what every citation points at and what the checks compare with.
2. **One path for every document.** A PDF with its own text is transcribed like a scan. Its text layer is only an independent check on the reading.
3. **Then parse.** A text-only call fills the document type's schema, constrained by JSON Schema, and cites page and lines for each item. Long pages are parsed in parts cut between rows, and code merges the parts.
4. **Classify with a second opinion.** The model labels the document and a keyword check confirms it. A disagreement goes to a person.
5. **Repair parses again; it never reads the page again.** Only the parts with errors go back, with each problem listed, for a fixed number of tries.
6. **The fixed re-parse is the default repair.** A repair in which the model calls read-only tools exists behind a setting, for when the repair eval shows it is safer.
7. **An incomplete page is never taken as read.** A page cut off by the limit is read once more in two halves, joined by code on an exact match. If that fails, or a page comes back empty, a person looks.

## Alternatives rejected

- **One step, from image to JSON.** Misreads still happen, and one step hides them.
- **The PDF's text layer as the main input.** Scans have none, and it loses table layout.
- **Reading a page again when a check fails.** The same model reads the same image the same way, after minutes on a CPU.
- **Higher output limits.** They exist to stop a looping model.
- **Tools at every parse.** Every document would pay for them, where only a failed one needs them.
- **Joining page halves on a near match.** A wrong join moves lines that citations point at.

## Consequences

- Each step can be inspected, replayed and measured on its own.
- A repair costs a text call, not a vision call.
- A document of several pages makes at least one parse call per page.
- A misread on an image with no text layer can be caught by a check, but not repaired.
- **Revisit when** an eval shows one step as accurate as two, or parts lose items where they are cut.

## Rationale

**What made it hard.** A misread value and a misparsed value look the same in a finished record. From an image alone, code can't tell which happened, or that anything did. The design had to turn the page into something code can read before a model interprets it.

**Why the strongest alternative lost.** One call from image to JSON is simpler and saves a model call on every page. It lost on checkability, not on accuracy. With one step, a citation could only point at a picture, and every check that compares a value with its line would have nothing to compare with. Two steps cost more time and give each value a line of text to be checked against.

**The evidence.** The two approaches have not been compared in an eval, so this was a judgement about what can be checked. What the split made measurable supports it. Each stage has its own eval, and they showed that reading was not the weak point: `qwen3.5:4b` read 1443 of 1445 printed values, yet made unsafe errors in 10 of 204 clinical items when it parsed *correct* transcriptions ([first live suite](../evals/pipeline.md#headlines-2026-11-22)). One step would have shown only that some records were wrong. Knowing it was the parse sent the work to the parse checks ([0004](0004-deterministic-checks-decide-routing.md)).

The choice of repair was measured. On 22 medical cases `qwen3.5:4b` repaired all 22 both ways, but tools took about three times the tokens and 1.8 times the model time ([medical repair](../evals/repair.md#medical-repair-2026-12-13)). An agentic repair that costs more and fixes no more doesn't earn the default.

**What changed along the way.**

- *A page is never read twice* gained one exception. A page cut off by the output limit is known to be incomplete, and half a page needs fewer tokens, so a second reading can succeed where repeating the first can't.
- The obvious rule for classifying, that the model's "other" wins, was considered and rejected. The primary model had called a real prescription "other", and only the keyword check kept it. The opposite mistake was real too: a discharge summary lists medicines, so its keywords look like a prescription's. A heading that names one now settles it as "other".

**What it gives up.** Time, on every page. The parse also sees only what the transcription kept, so a layout lost in the first step is lost to the second. A misread on a scan is copied faithfully into the record, with a citation that agrees with it. The text layer is the only independent witness, and scans have none.

More: [the pipeline](../how-it-works.md#the-document-pipeline), [repair evals](../evals/repair.md).
