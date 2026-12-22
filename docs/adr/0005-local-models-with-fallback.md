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

More: [providers](../setup.md#model-providers), [model recommendation](../model-recommendation.md), [design notes](../how-it-works.md#design-notes).
