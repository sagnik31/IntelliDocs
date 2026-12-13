# Routing eval

Routing decides which domain pack reads a document: each pack's rules first, then the embedding model `all-minilm` with a fixed floor and margin, then a person. The routing eval runs the whole cascade on the routing set, on which the floor and margin were chosen, and on 30 held-out documents nothing is tuned on, and counts each document as right, wrong or left to a person. The router's rules alone are also checked against injected faults in CI ([Development](../development.md#evals)).

## Routing (2026-12-11)

`python -m evals.routing_eval --live`, with `all-minilm` and its floor of 0.20 and margin of 0.10, took 32 seconds ([report](../../scripts/evals/routing/reports/2026-12-11-all-minilm.json)). Intervals are 95%.

| Set | Right by rule | Right by the model | Wrong | Left to you |
|---|---|---|---|---|
| Routing set (399 runs) | 333 | 10 | 0 (0.0%-1.0%) | 56 (11.0%-17.8%) |
| Held-out (30 documents) | 0 | 17 | 0 (0.0%-11.4%) | 13 (27.4%-60.8%) |

The rules decide none of the held-out documents, which are kinds chosen because the rules may not settle them. The model placed 6 of the 10 medical ones, 8 of the 10 finance ones and 3 of the 10 others.

**The margin holds, with little to spare.** For 4 of the 13 held-out documents left to you, the model's first choice was wrong, finance each time for a letter or a lease. The closest, an appointment letter, led by 0.0915, under the margin of 0.10. The largest wrong lead on the routing set is 0.078. A margin of 0.08 would still make no mistake on the routing set, but two on the held-out documents. The thresholds are unchanged, and nothing is tuned on the held-out set.

This is one run on 30 synthetic page texts: no mistake in 30 still allows a true rate of about one in nine. Documents the model places also wait for you to confirm the domain. One held-out document, a credit note, would have been decided by rule if the GSTIN made up for it had a valid check character; the set is not edited after the fact.
