# 0005. Models run on the user's machine, with a fallback, and a cloud model only ever sees synthetic documents

Accepted 2026-11-07.

## Context

People's medical and financial documents shouldn't leave their computer, and the project pays for no infrastructure. A 4B model on a laptop CPU takes minutes a page, and it can fail, time out or loop. One dead model shouldn't cost a long timeout on every call.

## Decision

1. **Local by default.** Models run in Ollama on the same machine. A setting can point a model at another provider, such as a free hosted tier, for evals.
2. **`qwen3.5:4b` leads every step, and `gemma4:e2b` is the fallback for reading and parsing only.** There the checks judge its output. Overviews and chat answers, which people read as written, have no fallback.
3. **An embedding model helps with routing only.** It always runs locally and never reads or parses a value.
4. **Every call goes through one module.** It sets the limits, a fixed seed and temperature zero, records the call, and moves to the fallback. A reply cut off by a limit is never saved as a result.
5. **A circuit breaker per model.** Repeated outages skip the model for a while. Bad output is counted, but never trips it.
6. **A cloud model is refused unless the documents are declared synthetic.** Where a model runs decides that, not its name. Otherwise the service won't start, and the desktop app can't use one at all.
7. **Better checks before a bigger model.** Models are compared on unsafe errors first, then accuracy, then speed.

## Alternatives rejected

- **A cloud model as the main path.** Documents would leave the machine, and it costs money.
- **A larger local model.** Too slow for the target CPU, while better checks closed most of the gap.
- **`gemma4:e2b` as the primary.** It is faster, but makes more unsafe errors, and the other model had to finish most of its documents.
- **Bad output counting towards the breaker.** One hard document would switch off a healthy model for the rest.
- **Trusting each caller to keep data off a cloud model.** The guard sits where every call passes.
- **A client library per provider.** One adapter for the OpenAI chat API covers them all.

## Consequences

- The app works offline, with no account or key, and safety doesn't depend on a strong model.
- Speed is the price: minutes a page on a CPU.
- A hosted model can change behind its name, so each recorded call names its provider.
- **Revisit when** hardware makes a larger model quick enough, or an eval shows a different model is safer.

## Rationale

**What made it hard.** Privacy, cost and quality pull in different directions. Keeping documents on the machine with no paid service means small models on a CPU, and small models make more mistakes. The question was whether the system around the model could make up the difference.

**Why the strongest alternative lost.** A hosted model would probably read better and answer in seconds. It was ruled out by the first constraint, before quality was compared: the documents are the most private a person has, and a promise about a provider's data handling is weaker than never sending them. There is a design reason too. If the checks make a 4B model safe enough to use, they hold for a stronger one, while a strong model could have hidden the gaps in them.

**The evidence.** Which model leads was left to the first live evals ([numbers](../evals/pipeline.md#headlines-2026-11-22)), and safety came before speed:

- `gemma4:e2b` read pages about five times faster. With it as the primary, unsafe errors were in 27 of 204 items against 10, and the other model had to finish 23 of its 25 records.
- It followed one prompt-injection attack in six, where `qwen3.5:4b` followed none.

A larger model was the obvious next step. The evals argued against starting there: the errors came from parsing, even when the page had been read correctly, and of the 8 that had slipped into passed documents, 7 were of kinds a check could catch. Checks cost milliseconds and a larger model costs time on every document, so checks came first. Unsafe errors fell from 10 items to 1 with the same model ([under the current code](../evals/pipeline.md#under-the-current-code)). No larger model has been measured, so this shows that better checks were enough on this dataset, not that a larger model wouldn't help.

**What changed along the way.**

- The fallback used to cover every step. Then the only patient overview by `gemma4:e2b` that passed the check left out a recorded penicillin allergy. A parse is judged by the checks, but an overview is read as written, so the fallback was limited to work that something else verifies.
- A cloud model was once refused every page image, even a synthetic one. That protected nobody and kept evals on a slow CPU, so the rule now asks whether the document is real, not whether it is an image.
- Two models became three when routing needed an embedding model. It is allowed because it never touches a value ([0019](0019-intellidocs-routing-filing-and-folders.md)).

**What it gives up.** Speed, above all: minutes a page, and a full eval suite that ran for more than a day. A fixed seed also doesn't make a CPU run fully repeatable, since the same request has returned different replies. That is why results carry intervals and recorded replies are kept.

More: [providers](../setup.md#model-providers), [model recommendation](../model-recommendation.md), [design notes](../how-it-works.md#design-notes).
