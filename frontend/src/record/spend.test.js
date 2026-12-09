// Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  amountLink,
  countsSentence,
  currencyTables,
  formatAmount,
  leftOutNotes,
  spendParams,
  spendQuery,
  toCents,
} from "./spend.js";

test("a link's grouping and dates, malformed parts dropped", () => {
  assert.deepEqual(spendParams(""), { group: "month", from: "", to: "" });
  assert.deepEqual(spendParams("?group=vendor&from=2026-04-01&to=2026-04-30"), {
    group: "vendor",
    from: "2026-04-01",
    to: "2026-04-30",
  });
  assert.deepEqual(spendParams("?group=weekday&from=01/04/2026"), { group: "month", from: "", to: "" });
  assert.equal(spendQuery({ group: "tax" }), "?group=tax");
  assert.equal(spendQuery({ group: "month", from: "2026-01-01", to: "" }), "?group=month&from=2026-01-01");
});

test("amounts are written from the decimal string, never a float", () => {
  assert.equal(toCents("0.1"), 10n);
  assert.equal(toCents("12.05"), 1205n);
  assert.equal(toCents("abc"), null);
  // 0.1 + 0.2 in floating point is 0.30000000000000004; in cents it is 30.
  assert.equal(toCents("0.1") + toCents("0.2"), toCents("0.30"));
  assert.equal(formatAmount("1234567.5"), "₹12,34,567.50");
  assert.equal(formatAmount("999.00"), "₹999.00");
  assert.equal(formatAmount("123456789012345678.99"), "₹1,23,45,67,89,01,23,45,678.99");
  assert.equal(formatAmount("1234.5", "USD"), "USD 1,234.50");
  assert.equal(formatAmount("-50", "INR"), "-₹50.00");
});

test("each currency has its own rows and total, with bar widths", () => {
  const view = {
    rows: [
      { key: "a", currency: "INR", sum: "1000.00" },
      { key: "b", currency: "USD", sum: "10.10" },
      { key: "c", currency: "INR", sum: "250.05" },
      { key: "d", currency: "INR", sum: "0.01" },
    ],
  };
  const [inr, usd] = currencyTables(view);
  assert.equal(inr.currency, "INR");
  assert.equal(inr.total, "1250.06");
  assert.deepEqual(
    inr.rows.map((r) => r.width),
    [100, 25, 1]
  );
  assert.equal(usd.total, "10.10");
  assert.deepEqual(currencyTables({ rows: [] }), []);
  const [tax] = currencyTables({
    group: "tax",
    rows: [
      { key: "cgst", currency: "INR", sum: "9.00" },
      { key: "untaxed", currency: "INR", sum: "100.00" },
    ],
  });
  assert.equal(tax.total, "9.00");
  assert.deepEqual(currencyTables(null), []);
});

test("a cited total opens its document at its lines", () => {
  assert.equal(amountLink({ document_id: "d 1", page: 2, first_line: 7, last_line: 8 }), "/documents/d%201?page=2&lines=7-8");
  assert.equal(amountLink({ document_id: "d1" }), "/documents/d1");
});

test("the left-out notes name each document and the one it repeats", () => {
  const notes = leftOutNotes({
    left_out: [{ document_id: "d2", name: "bill copy.pdf", reason: "duplicate", duplicate_of: "d1" }],
  });
  assert.deepEqual(notes, [
    {
      document_id: "d2",
      name: "bill copy.pdf",
      text: "left out: the same invoice as one already counted",
      duplicate_of: "d1",
    },
  ]);
  assert.deepEqual(leftOutNotes({}), []);
});

test("the counts sentence leaves out what is zero", () => {
  assert.equal(countsSentence({ counted: 1 }, "month"), "1 invoice counted");
  assert.equal(
    countsSentence({ counted: 12, needs_review: 3, no_total: 1, undated: 2, currencies: ["INR", "USD"] }, "month"),
    "12 invoices counted · 3 still in review, marked · 1 with no total · 2 with no date, not in any month · 2 currencies, each totalled on its own"
  );
  assert.equal(countsSentence({ counted: 2, undated: 2 }, "vendor"), "2 invoices counted");
});
