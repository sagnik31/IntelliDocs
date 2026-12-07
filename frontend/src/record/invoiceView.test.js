// Run with `npm test`. The fixture is a synthetic invoice's reviewed record
// (checked against the finance pack's schema by the Python suite): its
// totals and the invoice as a whole await review, and the vendor's name
// was corrected.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { INVOICE_ACKNOWLEDGED_BY_NAME, invoiceParts, partCitations } from "./invoiceView.js";
import { acknowledgementsNeeded, awaitsSignOff, flaggedCount, holdersOf, reviewedCount } from "./review.js";
import { statusLabel } from "./recordView.js";

const record = JSON.parse(readFileSync(new URL("./fixtures/invoice.json", import.meta.url), "utf8"));
const part = (id) => invoiceParts(record).find((p) => p.id === id);

test("an invoice lists its parts in the page's order", () => {
  assert.deepEqual(
    invoiceParts(record).map((p) => p.id),
    ["document", "vendor", "buyer", "details", "line-1", "line-2", "line-3", "line-4", "totals"]
  );
  assert.equal(part("line-1").title, "A4 copier paper, 75 gsm (ream)");
});

test("the invoice as a whole is confirmed, never corrected", () => {
  const doc = part("document");
  assert.deepEqual(doc.fields, []);
  assert.equal(doc.status, "low_confidence");
  assert.deepEqual(acknowledgementsNeeded(doc.holder, INVOICE_ACKNOWLEDGED_BY_NAME), [
    { signal: "LC-48", text: INVOICE_ACKNOWLEDGED_BY_NAME["LC-48"] },
  ]);
  // The medical statements don't apply to an invoice.
  assert.deepEqual(acknowledgementsNeeded(doc.holder), []);
});

test("a corrected value is shown as reviewed, with what was read kept", () => {
  const vendor = part("vendor");
  assert.equal(vendor.fields.find((f) => f.field === "name").value, "Kaveri Office Supplies Private Limited");
  assert.equal(vendor.holder.corrections[0].original, "Kaveri Office Supplies Pvt. Ltd.");
  assert.equal(statusLabel(vendor.status, "a reviewer"), "corrected by a reviewer");
  assert.equal(statusLabel(vendor.status), "corrected by a clinician");
  assert.deepEqual(
    vendor.derived.map((d) => d.label),
    ["GSTIN", "State code"]
  );
});

test("each value cites its lines; a line's parts cite its row", () => {
  for (const p of invoiceParts(record)) {
    for (const f of p.fields) {
      if (f.value !== null) assert.ok(f.citation, `${p.id}.${f.field} has no citation`);
    }
  }
  const line = part("line-1");
  assert.deepEqual(
    line.fields.map((f) => f.field),
    ["description", "hsn_sac", "quantity", "unit_price", "tax_rate", "amount"]
  );
  assert.equal(partCitations(line).length, 1);
  assert.ok(partCitations(part("vendor")).length > 1);
});

test("a tax's rate is offered on its own path, and a total not read is not offered", () => {
  const totals = part("totals");
  const fields = totals.fields.map((f) => f.field);
  assert.ok(fields.includes("total"));
  assert.ok(fields.includes("cgst.rate"));
  for (const [name, amount] of Object.entries(record.totals.printed)) {
    if (amount === null) assert.ok(!fields.includes(name), `${name} was not read`);
  }
  assert.ok(totals.derived.some((d) => d.label === "Total"));
});

test("an undated invoice is offered its date to add", () => {
  const undated = structuredClone(record);
  undated.details.printed.invoice_date = null;
  const date = invoiceParts(undated).find((p) => p.id === "details").fields.find((f) => f.field === "invoice_date");
  assert.deepEqual(date, { field: "invoice_date", label: "Invoice date (not read; add it)", value: null });
  // A due date nobody printed can't be filled in.
  undated.details.printed.due_date = null;
  const fields = invoiceParts(undated).find((p) => p.id === "details").fields.map((f) => f.field);
  assert.ok(!fields.includes("due_date"));
});

test("an invoice's parts are counted for review and sign-off", () => {
  assert.equal(holdersOf(record).length, 9);
  assert.equal(flaggedCount(record), 2); // the invoice as a whole and its totals
  assert.equal(reviewedCount(record), 1); // the vendor
  assert.equal(awaitsSignOff("needs_review", record), false);
  const done = structuredClone(record);
  done.document.provenance.status = "clinician_confirmed";
  done.totals.provenance.status = "clinician_confirmed";
  assert.equal(awaitsSignOff("needs_review", done), true);
});
