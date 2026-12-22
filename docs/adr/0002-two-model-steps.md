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

More: [the pipeline](../how-it-works.md#the-document-pipeline), [repair evals](../evals/repair.md).
