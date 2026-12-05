// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { entryLabel, entryLink, filterSearch, readFilter } from "./documents.js";

const P = "11111111-2222-4333-8444-555555555555";

test("the filter is read from the address, and anything unknown is dropped", () => {
  assert.deepEqual(readFilter(new URLSearchParams(`?patient=${P}&status=failed&attention=1`)), {
    patient: P,
    status: "failed",
    attention: true,
    audit: false,
  });
  assert.deepEqual(readFilter(new URLSearchParams("?patient=../x&status=done&attention=yes&audit=1")), {
    patient: "",
    status: "",
    attention: false,
    audit: true,
  });
  // Needs attention and the audit samples are separate filters.
  assert.equal(readFilter(new URLSearchParams("?attention=1&audit=1")).audit, false);
});

test("the filter is written back as a search string", () => {
  assert.equal(filterSearch({ patient: "", status: "", attention: false, audit: false }), "");
  assert.equal(filterSearch({ patient: P, status: "verified", attention: true, audit: true }), `?patient=${P}&status=verified&attention=1`);
  assert.equal(filterSearch({ patient: "", status: "", attention: false, audit: true }), "?audit=1");
  const f = { patient: P, status: "needs_review", attention: false, audit: false };
  assert.deepEqual(readFilter(new URLSearchParams(filterSearch(f))), f);
});

test("each entry says where it stands, and a document that passed every check is never called verified", () => {
  assert.equal(entryLabel({ status: "needs_review", flagged: 3 }), "Needs review: 3 values");
  assert.equal(entryLabel({ status: "needs_review", flagged: 1 }), "Needs review: 1 value");
  assert.equal(entryLabel({ status: "needs_review", flagged: 0 }), "Reviewed, waiting for a sign-off");
  assert.equal(entryLabel({ status: "failed" }), "Failed: try again");
  assert.equal(entryLabel({ status: "checks_passed", audit_open: false }), "Passed every check, not read by a person");
  assert.equal(
    entryLabel({ status: "checks_passed", audit_open: true }),
    "Passed every check, not read by a person · Audit sample (optional): check every value"
  );
  assert.equal(entryLabel({ status: "verified" }), "Verified by a person");
});

test("an entry with something to review opens in review mode", () => {
  assert.equal(entryLink({ document_id: "d1", status: "needs_review" }), "/insights/d1?review=1");
  assert.equal(entryLink({ document_id: "d1", status: "checks_passed", audit_open: true }), "/insights/d1?review=1");
  assert.equal(entryLink({ document_id: "d1", status: "checks_passed", audit_open: false }), "/insights/d1");
  assert.equal(entryLink({ document_id: "d/1", status: "failed" }), "/insights/d%2F1");
});
