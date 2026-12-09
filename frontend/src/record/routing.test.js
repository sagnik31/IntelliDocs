// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { domainWord, latestRoute, modelScores, needOf, routeSentence } from "./routing.js";

test("a document waits to be confirmed, to have its domain chosen, or for nothing", () => {
  const e = (by, outcome, status = "needs_review") => ({ route_decided_by: by, route_outcome: outcome, status });
  assert.equal(needOf(e("model", "finance")), "confirm");
  assert.equal(needOf(e("rule", "undecided")), "choose");
  assert.equal(needOf(e("model", "undecided")), "choose");
  assert.equal(needOf(e("rule", "mixed")), "choose");
  assert.equal(needOf(e("rule", "medical")), null);
  assert.equal(needOf(e("user", "finance")), null);
  assert.equal(needOf(e("user", "undecided")), null);
  // Nothing while it runs, and nothing for a patient's or case's document.
  assert.equal(needOf(e("model", "finance", "processing")), null);
  assert.equal(needOf({ status: "checks_passed" }), null);
});

test("each decision reads as a sentence, never with a document's value", () => {
  assert.equal(routeSentence({ decided_by: "rule", outcome: "medical" }), "Medical, chosen by the rules");
  assert.equal(
    routeSentence({ decided_by: "model", outcome: "finance", evidence: { scores: { finance: 0.8213, medical: 0.6101, other: 0.2 } } }),
    "Finance, chosen by the embedding model: Finance 0.82 against Medical 0.61. Confirm it."
  );
  assert.equal(routeSentence({ decided_by: "model", outcome: "finance" }), "Finance, chosen by the embedding model. Confirm it.");
  assert.match(routeSentence({ decided_by: "rule", outcome: "undecided" }), /couldn't tell its kind/);
  assert.match(routeSentence({ decided_by: "rule", outcome: "mixed" }), /different kinds/);
  assert.equal(
    routeSentence({ decided_by: "user", outcome: "finance", evidence: { source: "confirmed" }, actor_name: "Dr A" }),
    "Finance: confirmed by Dr A"
  );
  assert.equal(routeSentence({ decided_by: "user", outcome: "other", evidence: { source: "chosen" } }), "Other: chosen by a person");
  assert.equal(routeSentence(null), "Not routed yet");
});

test("the model's two best scores, and the latest routing decision", () => {
  assert.deepEqual(modelScores({ scores: { a: 0.1, b: 0.9, c: 0.5 } }), {
    first: "b",
    second: "c",
    firstScore: "0.90",
    secondScore: "0.50",
  });
  assert.equal(modelScores({ scores: { a: 0.1 } }), null);
  const trail = [
    { kind: "route", id: 1 },
    { kind: "file", id: 2 },
    { kind: "route", id: 3 },
  ];
  assert.equal(latestRoute(trail).id, 3);
  assert.equal(latestRoute([]), null);
  assert.equal(domainWord("mixed"), "Not chosen");
});
