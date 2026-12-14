// Run with `npm test`. The fixture is the synthetic record recordView's
// tests use (checked against the real schema by the Python suite).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  acknowledgementsNeeded,
  addableDates,
  auditMark,
  auditProgress,
  awaitsSignOff,
  pageStatus,
  correctableFields,
  correctionsOf,
  currentValue,
  flaggedCount,
  headerTarget,
  insightNotice,
  isPdfName,
  needsAttention,
  originalFileUrl,
  STATUS_LABELS,
  statusLabel,
  reprocessQuestion,
  reviewNote,
  reviewedCount,
  statusAfterReview,
} from "./review.js";

const record = JSON.parse(readFileSync(new URL("./fixtures/record.json", import.meta.url), "utf8"));

const corrected = {
  provenance: {
    status: "clinician_corrected",
    reviewed_by: "Dr. Meera Iyer",
    reviewed_at: "2025-03-05T10:00:00Z",
    low_confidence_reasons: ["LC-03: differs"],
  },
  corrections: [
    { field: "value_text", original: "10.4", corrected: "11.4", clinician: "Dr. Meera Iyer", at: "2025-03-05T10:00:00Z" },
    { field: "value_text", original: "10.4", corrected: "11.9", clinician: "Dr. Meera Iyer", at: "2025-03-06T09:00:00Z", note: "re-read" },
  ],
};

test("a result's readings and each of its ranges can be corrected", () => {
  const obs = record.observations[0];
  const fields = correctableFields("observations", obs.printed);
  const names = fields.map((f) => f.field);
  assert.deepEqual(names.slice(0, 5), ["test_name", "value_text", "unit", "flag_printed", "panel"]);
  assert.equal(names.filter((n) => n.startsWith("reference_ranges[")).length, obs.printed.reference_ranges.length);
  assert.equal(fields.find((f) => f.field === "value_text").value, obs.printed.value_text);
});

test("labels from a fixed list and citations are never offered", () => {
  for (const group of ["remarks", "conditions"]) {
    for (const item of record[group] || []) {
      const names = correctableFields(group, item.printed).map((f) => f.field);
      assert.ok(!names.includes("kind") && !names.includes("scope") && !names.includes("citation"));
    }
  }
});

test("a date nobody printed can't be corrected, a missing unit can", () => {
  const fields = correctableFields("encounters", { kind: "OPD visit", date: null, facility: null });
  assert.deepEqual(fields.map((f) => f.field), ["kind"]);
  const vital = correctableFields("vitals", { name: "BP", value_text: "120/80", unit: null });
  assert.deepEqual(vital.find((f) => f.field === "unit"), { field: "unit", label: "Unit", value: null });
});

test("an undated document offers each date nobody printed, to add", () => {
  const undated = { printed: { report_date: null, collection_date: null }, corrections: [] };
  assert.deepEqual(
    addableDates(undated).map((f) => [f.field, f.value]),
    [
      ["report_date", null],
      ["collection_date", null],
      ["prescription_date", null],
    ]
  );
  const dated = { printed: { collection_date: { text: "01/03/2025" } }, corrections: [] };
  assert.deepEqual(addableDates(dated), []);
  // A date added earlier stays correctable once the document is dated.
  const added = {
    printed: { report_date: { text: "02/03/2025" } },
    corrections: [{ field: "collection_date", original: null, corrected: "01/03/2025" }],
  };
  assert.deepEqual(addableDates(added).map((f) => f.field), ["collection_date"]);
  assert.deepEqual(addableDates(null), []);
});

test("another patient and a missing row must be acknowledged by name", () => {
  const holder = {
    provenance: {
      status: "low_confidence",
      low_confidence_reasons: ["LC-12: undated", "LC-17: a row", "LC-13: another patient", "LC-17: again"],
    },
  };
  assert.deepEqual(
    acknowledgementsNeeded(holder).map((a) => a.signal),
    ["LC-17", "LC-13"]
  );
  assert.ok(acknowledgementsNeeded(holder).every((a) => a.text.startsWith("I have checked")));
  holder.provenance.status = "clinician_confirmed";
  assert.deepEqual(acknowledgementsNeeded(holder), []);
  assert.deepEqual(acknowledgementsNeeded({ provenance: { status: "low_confidence", low_confidence_reasons: ["LC-12: x"] } }), []);
  assert.deepEqual(acknowledgementsNeeded(null), []);
});

test("header keys name the patient or the document and the field", () => {
  assert.deepEqual(headerTarget("patient.name"), { itemId: "patient", field: "name" });
  assert.deepEqual(headerTarget("document.clinicians[0]"), { itemId: "document", field: "clinicians[0]" });
});

test("corrections are listed oldest first and the latest one is shown", () => {
  const list = correctionsOf(corrected);
  assert.equal(list.length, 2);
  assert.deepEqual(list[1], {
    field: "value_text", original: "10.4", corrected: "11.9",
    clinician: "Dr. Meera Iyer", date: "2025-03-06", note: "re-read",
  });
  assert.equal(currentValue(corrected, "value_text", "10.4"), "11.9");
  assert.equal(currentValue(corrected, "unit", "g/dL"), "g/dL");
  assert.deepEqual(correctionsOf({}), []);
});

test("the review note says who and when", () => {
  assert.equal(reviewNote(corrected), "Corrected by Dr. Meera Iyer on 2025-03-06");
  assert.equal(
    reviewNote({ provenance: { status: "clinician_confirmed", reviewed_by: "Dr. A", reviewed_at: "2025-03-05T01:00:00Z" } }),
    "Confirmed by Dr. A on 2025-03-05"
  );
  assert.equal(reviewNote(record.observations[0]), null);
});

test("the flagged count is the values still awaiting review", () => {
  assert.equal(flaggedCount(record), 1);
  const reviewed = structuredClone(record);
  reviewed.observations[1].provenance.status = "clinician_confirmed";
  assert.equal(flaggedCount(reviewed), 0);
});

test("a document is signed off once it passed its checks or nothing flagged is left", () => {
  const reviewed = structuredClone(record);
  reviewed.observations[1].provenance.status = "clinician_confirmed";
  assert.equal(awaitsSignOff("needs_review", record), false);
  assert.equal(awaitsSignOff("needs_review", reviewed), true);
  assert.equal(awaitsSignOff("checks_passed", reviewed), true);
  assert.equal(awaitsSignOff("checks_passed", null), false);
  assert.equal(awaitsSignOff("ready", reviewed), false);
});

test("a document that passed every check is done, labelled as read by no person, never verified", () => {
  assert.equal(statusLabel("checks_passed"), "Passed every check, not read by a person");
  assert.equal(statusLabel("verified"), "Verified by a person");
  assert.doesNotMatch(Object.values(STATUS_LABELS).join(" "), /awaiting sign-off/i);
  assert.equal(needsAttention("checks_passed"), false);
  assert.equal(needsAttention("verified"), false);
  assert.equal(needsAttention("needs_review"), true);
  assert.equal(needsAttention("failed"), true);
  assert.equal(statusLabel(undefined), "Unknown");
});

test("the original opens at the cited page", () => {
  assert.equal(originalFileUrl("/api", "abc", 3), "/api/documents/abc/file#page=3");
  assert.equal(originalFileUrl("/api", "abc", null), "/api/documents/abc/file");
  assert.equal(originalFileUrl("/api", "a/b", 0), "/api/documents/a%2Fb/file");
  assert.ok(isPdfName("Report.PDF") && !isPdfName("scan.png") && !isPdfName(null));
});

test("an open audit marks each value and counts what is left", () => {
  const audit = { sampled_at: "2026-11-10T09:00:00Z", unreviewed: ["document", "obs-1"] };
  assert.equal(auditMark(audit, "obs-1"), "to check");
  assert.equal(auditMark(audit, "obs-2"), "checked");
  assert.equal(auditMark(null, "obs-1"), null);
  assert.equal(auditProgress(audit), "2 values left to check");
  assert.equal(auditProgress({ ...audit, unreviewed: ["patient"] }), "1 value left to check");
  assert.match(auditProgress({ ...audit, unreviewed: [] }), /can be finished/);
  assert.equal(auditProgress(null), null);
});

test("a saved review changes the status on the page", () => {
  const at = "2025-03-05T10:00:01.5Z";
  assert.equal(statusAfterReview({ status: "needs_review", record_updated_at: at, flagged: 1 }, "needs_review"), "needs_review");
  // No review verifies: the document awaits the sign-off.
  assert.equal(statusAfterReview({ status: "needs_review", record_updated_at: at, flagged: 0 }, "needs_review"), "needs_review");
  assert.equal(statusAfterReview({ status: "checks_passed", record_updated_at: at, flagged: 0 }, "checks_passed"), "checks_passed");
  assert.equal(statusAfterReview(null, "ready"), "ready");
});

test("reprocessing asks first and says how many reviews it discards", () => {
  assert.equal(reviewedCount(record), 0);
  assert.doesNotMatch(reprocessQuestion(record), /review/);

  const reviewed = structuredClone(record);
  reviewed.observations[0].provenance = { ...reviewed.observations[0].provenance, reviewed_by: "Dr. A" };
  reviewed.document.corrections = [{ field: "report_date", original: null, corrected: "01/03/2025" }];
  assert.equal(reviewedCount(reviewed), 2);
  assert.match(reprocessQuestion(reviewed), /The 2 reviews made on it will be discarded/);

  reviewed.document.corrections = [];
  assert.match(reprocessQuestion(reviewed), /The review made on it will be discarded/);
  assert.equal(reviewedCount(null), 0);

  // No record stored: nothing to lose. Not loaded for another reason: the
  // reviews couldn't be counted, so the question says they go too.
  assert.doesNotMatch(reprocessQuestion(null, { status: 404 }), /review/);
  const unknown = "Any reviews made on it will be discarded too; they could not be counted because its values did not load.";
  assert.ok(reprocessQuestion(null, { status: 500 }).includes(unknown));
  assert.ok(reprocessQuestion(null, null).includes(unknown));
});

test("only a reviewer makes a document ready; a run that passed its checks stays checks_passed", () => {
  assert.equal(pageStatus("verified"), "ready");
  assert.equal(pageStatus("checks_passed"), "checks_passed");
  assert.equal(pageStatus("needs_review"), "needs_review");
  assert.equal(pageStatus("processing"), null);
  assert.equal(pageStatus("failed"), null);
});

test("after a review the insight is shown only once it is read again", () => {
  assert.deepEqual(insightNotice("current"), { showHtml: true, text: null, retry: false });
  assert.deepEqual(insightNotice("updating"), {
    showHtml: false,
    text: "Updating the insight after the review…",
    retry: false,
  });
  assert.deepEqual(insightNotice("failed"), {
    showHtml: false,
    text: "The review was saved, but the insight could not be loaded again.",
    retry: true,
  });
});

test("a recheck asks only for newly raised acknowledgements", () => {
  const document = { provenance: {
    status: "low_confidence", prior_review: { accepted: ["LC-17"] },
    low_confidence_reasons: ["LC-17: earlier", "LC-13: new"],
  } };
  assert.deepEqual(acknowledgementsNeeded(document).map((a) => a.signal), ["LC-13"]);
  assert.equal(flaggedCount({ document }), 1);
});
