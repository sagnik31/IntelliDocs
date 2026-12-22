# 0019. Code decides what a document is and whose it is, and asks a person when it isn't sure

Accepted 2026-12-09.

## Context

People have a pile of mixed documents and want to put them in, find them and ask about them, not sort them first. But the domain decides which checks a document gets, and the folder decides whose record a value joins. Both are safety decisions, and a silent mistake in either is worse than a question.

## Decision

1. **Rules first.** Each pack scores the document's text with its own rules, and a clear winner decides.
2. **Then a small local embedding model.** It decides only when its score clears a measured threshold and leads by a margin. A person confirms every such document.
3. **Then a person.** An unclear or mixed document is transcribed and kept, and the person chooses its domain.
4. **Filed by the printed name.** The name, with case, punctuation, titles and company suffixes evened out, must match a folder's name exactly. Otherwise a new folder is made.
5. **No name, no guess.** Such a document goes to Unassigned, and a person looks.
6. **A person's choice wins.** A document placed by hand is never filed again by its name. Folders can be merged, split and renamed.
7. **Every decision is kept with its evidence:** who decided (a rule, a model or a person), the rules matched and the scores, never the name itself.

## Alternatives rejected

- **A language model as the classifier.** A model would then choose which checks a document gets, more slowly than rules do.
- **Fuzzy name matching.** Silently merging two people's records is far worse than an extra folder that takes one action to merge.
- **Splitting a mixed document by page.** There is no reliable boundary for a person to check.
- **Asking for the domain on every upload.** That is the chore this removes.
- **Folders by document type.** They don't say whose document it is, which is what people ask first.

## Consequences

- There is no setup: upload, browse and ask.
- A misspelt name makes a second folder until someone merges it.
- Two people with exactly the same name share a folder until someone splits it.
- Doubt costs a click. The router leaves a document to a person rather than risk the wrong domain.
- **Revisit when** people correct routing more often than they confirm it, or shared names are common in real use.

More: [routing and filing](../how-it-works.md#the-document-pipeline), [folders](../how-it-works.md#folders), [routing eval](../evals/routing.md).
