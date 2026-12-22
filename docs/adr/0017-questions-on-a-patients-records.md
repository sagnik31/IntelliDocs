# 0017. The chat answers from the records only, and code checks every answer before it is shown

Accepted 2026-12-04.

## Context

Asking is quicker than opening documents. But a model's free text is also the easiest way to show something no document says: an invented number, another person's value, or advice. No check can tell whether a 4B model's medical knowledge is right.

## Decision

1. **Records only.** An answer cites the page and lines it was read from, or says exactly "The records hold no answer." The model adds no knowledge of its own, not even a definition or a normal range.
2. **Code fixes the scope.** A conversation covers one folder, one document's page or a set of picked documents. The model can't widen it.
3. **Nothing unchecked is shown.** Every citation must be one a tool returned for this question, every number must be in the lines it cites, and no patient or vendor outside the scope may be named in full. A failed reply goes back once with the reason. After a second failure, no answer is shown.
4. **Code answers what code can.** Plain requests for advice, and questions naming someone outside the scope, never reach the model. Code works out sums, trend directions and review states.
5. **Plain text only.** Answers are never rendered as Markdown, HTML, links or images, and no tool writes. Text planted in a document can't fetch, send or change anything.
6. **One model, one budget.** Only the primary model answers, within a fixed limit of tool calls, turns, tokens and time. A question goes ahead of the next document's model call.
7. **Stored and audited.** Conversations and model calls are kept as case data. The audit row holds ids only. If it can't be written, the answer isn't shown.

## Alternatives rejected

- **Searching text chunks by similarity.** It finds lines that look alike, not every value of a test. Typed tools return each value with its citation.
- **The model's own knowledge, even in a labelled block.** Nothing can check it, and a reader would take it as advice.
- **Letting the model choose whose records to read.** An answer about the wrong person is the worst error the app can make.
- **Streaming.** Text would show before the check has passed it.
- **A fallback model.** `gemma4:e2b` followed a planted instruction in the injection eval.
- **A keyword filter as the only guard against advice.** Rewording gets past it.

## Consequences

- Questions about what a value means get a refusal or an abstention, by design.
- The check proves a number is in the cited lines, not that they are the right lines, so every citation links to its line.
- An answer takes tens of seconds to minutes on a CPU.
- **Revisit when** a chat eval supports a fallback model, or a faster one allows a larger budget.

More: [behaviour](../how-it-works.md#questions-about-the-records), [results](../evals/chat.md), [limits](../limitations.md#questions-and-the-mcp-server).
