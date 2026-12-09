// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { decidedBy, decisionRows, decisionSentence, ruleWord } from "./decisions.js";

const F = "11111111-2222-4333-8444-555555555555";

test("a routing decision by the rules names them", () => {
  const d = { kind: "route", decided_by: "rule", outcome: "finance", evidence: { rules: ["finance.bill_number", "finance.gstin", "finance.total"] } };
  assert.equal(decisionSentence(d), "Routed to Finance by the rules (bill number, GSTIN, total)");
  assert.equal(ruleWord("medical.reference_range"), "reference range");
  assert.match(decisionSentence({ kind: "route", decided_by: "model", outcome: "medical", evidence: { scores: { medical: 0.8, finance: 0.4 } } }), /embedding model: Medical 0.80 against Finance 0.40/);
  assert.match(decisionSentence({ kind: "route", decided_by: "rule", outcome: "undecided", evidence: { rules: [] } }), /Choose its domain/);
  assert.equal(decisionSentence({ kind: "route", decided_by: "user", outcome: "finance", actor_name: "Dr A", evidence: { source: "chosen" } }), "Finance: chosen by Dr A");
});

test("each filing outcome and decider", () => {
  const ev = { entity: "vendor", key_hash: "abcdef0123456789" };
  assert.equal(decisionSentence({ kind: "file", decided_by: "rule", outcome: "new_folder", evidence: ev }), "Filed into a new folder by the printed vendor name");
  assert.equal(decisionSentence({ kind: "file", decided_by: "rule", outcome: "folder", target_id: F, evidence: ev }, { [F]: "Lotus Print" }), 'Filed into "Lotus Print" by the printed vendor name');
  assert.equal(decisionSentence({ kind: "file", decided_by: "rule", outcome: "folder", target_id: F, evidence: { ...ev, after_correction: true } }), "Filed into a folder by the printed vendor name, after its printed name was corrected");
  assert.match(decisionSentence({ kind: "file", decided_by: "rule", outcome: "unassigned", evidence: { entity: "patient" } }), /^Not filed: no patient name could be read/);
  assert.match(decisionSentence({ kind: "file", decided_by: "rule", outcome: "other", evidence: {} }), /no pack reads it/);
  assert.equal(decisionSentence({ kind: "file", decided_by: "user", outcome: "folder", target_id: F, actor_name: "Dr A", evidence: { source: "moved" } }, { [F]: "Asha Rao" }), 'Moved into "Asha Rao" by Dr A');
  assert.match(decisionSentence({ kind: "file", decided_by: "user", outcome: "folder", evidence: { source: "hint" } }), /the folder it was uploaded to/);
  assert.equal(decidedBy({ decided_by: "model" }), "Embedding model");
});

test("evidence fields outside the known list are never shown", () => {
  const planted = { kind: "file", decided_by: "rule", outcome: "new_folder", evidence: { entity: "vendor", name: "Lotus Print", text: "SECRET 123" } };
  const s = decisionSentence(planted);
  assert.ok(!s.includes("Lotus") && !s.includes("SECRET"), s);
  const r = decisionSentence({ kind: "route", decided_by: "rule", outcome: "medical", evidence: { rules: ["medical.mrn"], note: "SECRET" } });
  assert.ok(!r.includes("SECRET"), r);
});

test("the trail newest first, a replaced decision marked", () => {
  const rows = decisionRows(
    [
      { id: "a", kind: "file", decided_by: "rule", outcome: "unassigned", evidence: {}, created_at: "2026-12-09T10:00:00Z" },
      { id: "b", kind: "file", decided_by: "user", outcome: "folder", supersedes: "a", actor_name: "Dr A", evidence: { source: "moved" }, created_at: "2026-12-09T11:00:00Z" },
    ],
    {},
    "UTC"
  );
  assert.deepEqual(rows.map((r) => [r.id, r.superseded]), [["b", false], ["a", true]]);
  assert.equal(rows[0].when, "9 Dec 2026, 11:00");
});
