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

## Rationale

**What made it hard.** An answer can be wrong while every part of it is true. In the first live tries, asked on one patient's page about another, the model gave the open patient's own values, with correct citations, under the other person's name. Every number and every citation passed. Proving that a number is real doesn't prove whose it is.

**Why the strongest alternative lost.** Retrieving text chunks by similarity is the usual design for questions over documents, and it suits prose and loosely worded questions. These documents have already been parsed into typed, cited values. "Has her HbA1c gone up?" needs *every* HbA1c, and similarity search returns the closest few with no sign of what it left out. A typed tool returns them all, each with its line, and that line is what lets code check the answer. The two were not compared in an eval. The choice follows from the data being structured already. Long letters or contracts would change it, and search could then be one more tool behind the same answer check.

**The evidence.** The latest runs passed all 67 questions about patients, 47 about invoices and 38 across both, and no recorded run has shown a wrong value ([chat evals](../evals/chat.md)). These are small synthetic sets: 67 of 67 still allows a true rate of about 95%.

**What changed along the way.**

- The first idea was to add the model's own medical knowledge to the cited facts. It was dropped because no check covers it, and a general statement beside a patient's value reads as advice. The narrow way back would be an "explain this term" action for a word on the page, given no patient values.
- Work kept moving from the model to code. The model gave the right values for all four trend questions and never stated a direction, so code now compares the values. It refused advice on one run and not on another for an identical request, so code now refuses the plain cases first. Naming another patient became a rule in code the day it was seen.
- The retry assumed that a second try is a new attempt. With a fixed seed, 12 of 13 retries repeated the failed reply word for word, so a retry now uses a new seed.
- The answer check was sometimes too strict. It refused correct answers that wrote a date in words. It now recognises the cited date in another form, and still refuses any number it can't trace.

**What it gives up.** Helpfulness, on purpose. It won't say what a result means, and it stays silent when it can't prove an answer. Withholding a correct answer is accepted as the cost of not showing a wrong one. The check also can't tell whether the model picked the right number from the right line: it misses 8 of 174 changed digits, because the wrong number is printed on the same line ([limits](../limitations.md#questions-and-the-mcp-server)). The link beside each value is there for that case.

More: [behaviour](../how-it-works.md#questions-about-the-records), [results](../evals/chat.md), [limits](../limitations.md#questions-and-the-mcp-server).
