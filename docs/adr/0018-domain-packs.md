# 0018. One core knows no domain, and each domain is a pack that plugs into it

Accepted 2026-12-05.

## Context

The system began as a reader of medical documents, with medical rules spread through it. Yet most of what makes it trustworthy has nothing to do with medicine: citations, checks in code, durable runs, measured evals. A second domain would have meant copying all of it. Invoices were chosen to prove the split, because code can check their arithmetic and anyone can judge the result.

## Decision

1. **The core is domain-free.** It owns the graph, every model call, the queue, tracing, page reading, citations, the tool layer, the chat loop and the eval harness.
2. **A pack owns its domain.** That is its document types, prompts, record schema, derived values, checks, pages, summary, chat tools, dataset and fault-check baseline.
3. **One typed interface.** Each pack implements the `DomainPack` protocol. The graph keeps one shape, and a pack fills in hooks inside its steps.
4. **A fixed list in code.** Adding a pack is a package and one line in the registry, in a commit with its tests.
5. **The core never uses a pack's words.** It speaks of entities, folders and reviewers, and a test fails when "patient" or "vendor" appears in it.
6. **Safety rules aren't optional.** Every pack follows the same rules on citations, checks, model calls and logging, and passes its own fault check in CI.

## Alternatives rejected

- **A copy of the pipeline per domain.** Quickest for the second one. Then every fix has to be made twice, and the evals measure two systems.
- **Packs written in configuration files.** Checks are code because code can be tested. Rules in YAML would be a second language with no tests.
- **Plugins found at run time.** The desktop app ships a frozen build, and what runs must be what the tests covered.
- **A general framework for any document.** Two real packs show which parts are shared. Guessing for a third would not.

## Consequences

- The medical pack's recorded runs replayed unchanged after the split, so moving the code didn't change its behaviour.
- A fix to the core, such as a lease rule or the answer check, reaches both domains.
- A new pack needs its own dataset and fault classes before it is trusted, which is most of the work.
- **Revisit when** a domain's documents don't fit "read the page, then parse printed values with citations", or a pack needs a different model.

More: [domain packs](../how-it-works.md#domain-packs), [the finance pack](../finance.md).
