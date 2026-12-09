// src/record/spend.js
//
// The spend view's plain parts: the groupings, the query, amounts written
// from the API's decimal strings without floating point, each currency's
// rows and total (never added across currencies), the bars' widths, and
// the notes for documents left out. The finance pack builds the view by
// code; this only lays it out. See docs/finance.md#spend.
import { citationQuery } from "./recordView.js";

export const SPEND_GROUPS = [
  { id: "month", label: "By month" },
  { id: "vendor", label: "By vendor" },
  { id: "tax", label: "By tax head" },
];

const DATE = /^\d{4}-\d{2}-\d{2}$/;

// The grouping, from and to a link asks for, with month the default and
// anything malformed dropped.
export function spendParams(search) {
  const p = new URLSearchParams(search || "");
  const group = SPEND_GROUPS.some((g) => g.id === p.get("group")) ? p.get("group") : "month";
  const from = DATE.test(p.get("from") || "") ? p.get("from") : "";
  const to = DATE.test(p.get("to") || "") ? p.get("to") : "";
  return { group, from, to };
}

// The query string for GET /spend (and the page's own link).
export function spendQuery({ group = "month", from = "", to = "" } = {}) {
  const q = new URLSearchParams({ group });
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  return `?${q}`;
}

// A decimal string as hundredths in a BigInt; null when it isn't one.
export function toCents(text) {
  const m = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(String(text ?? "").trim());
  if (!m) return null;
  const cents = BigInt(m[2]) * 100n + BigInt((m[3] || "").padEnd(2, "0") || "0");
  return m[1] ? -cents : cents;
}

function groupDigits(whole, indian) {
  if (!indian || whole.length <= 3) return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const head = whole.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return `${head},${whole.slice(-3)}`;
}

const SYMBOLS = { INR: "₹" };

// An amount as the page shows it: rupees grouped the Indian way
// (₹1,23,456.00), any other currency after its code (USD 1,234.50).
export function formatAmount(text, currency = "INR") {
  const cents = toCents(text);
  if (cents === null) return String(text ?? "");
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  const whole = groupDigits((abs / 100n).toString(), currency === "INR");
  const body = `${whole}.${(abs % 100n).toString().padStart(2, "0")}`;
  const sym = SYMBOLS[currency];
  const amount = sym ? `${sym}${body}` : `${currency} ${body}`;
  return negative ? `-${amount}` : amount;
}

// The view's rows by currency, in the order they come, each with its
// total and every row's bar width (a whole percent of the currency's
// largest row; at least 1 for a row above zero). By tax head the total is
// the tax only: the untaxed row is invoice totals, not tax.
export function currencyTables(view) {
  const taxOnly = view?.group === "tax";
  const tables = [];
  for (const row of view?.rows || []) {
    let t = tables.find((x) => x.currency === row.currency);
    if (!t) {
      t = { currency: row.currency, rows: [], total: 0n };
      tables.push(t);
    }
    t.rows.push(row);
    if (!(taxOnly && row.key === "untaxed")) t.total += toCents(row.sum) ?? 0n;
  }
  return tables.map((t) => {
    const max = t.rows.reduce((m, r) => {
      const c = toCents(r.sum) ?? 0n;
      return c > m ? c : m;
    }, 0n);
    const rows = t.rows.map((r) => {
      const c = toCents(r.sum) ?? 0n;
      let width = max > 0n && c > 0n ? Number((c * 100n) / max) : 0;
      if (c > 0n && width < 1) width = 1;
      return { ...r, width };
    });
    const whole = t.total / 100n;
    const part = (t.total < 0n ? -t.total : t.total) % 100n;
    return { currency: t.currency, rows, total: `${whole}.${part.toString().padStart(2, "0")}` };
  });
}

// Where a document's cited total opens: its page, at the total's lines.
export function amountLink(doc) {
  const page = `/documents/${encodeURIComponent(doc.document_id)}`;
  if (!doc.page || !doc.first_line) return page;
  return page + citationQuery({ page: doc.page, first_line: doc.first_line, last_line: doc.last_line || doc.first_line });
}

const REASONS = {
  duplicate: "left out: the same invoice as one already counted",
};

// The notes under the table: each document left out of the totals, why,
// and the one it repeats; then how many documents could not be placed.
export function leftOutNotes(view) {
  const notes = (view?.left_out || []).map((d) => ({
    document_id: d.document_id,
    name: d.name,
    text: REASONS[d.reason] || "left out of the totals",
    duplicate_of: d.duplicate_of || "",
  }));
  return notes;
}

// What the counts under the table say, in plain words; empty parts left
// out.
export function countsSentence(view, group) {
  if (!view) return "";
  const parts = [];
  const n = view.counted || 0;
  parts.push(`${n} ${n === 1 ? "invoice" : "invoices"} counted`);
  if (view.needs_review) parts.push(`${view.needs_review} still in review, marked`);
  if (view.no_total) parts.push(`${view.no_total} with no total`);
  if (group === "month" && view.undated) parts.push(`${view.undated} with no date, not in any month`);
  if (view.currencies?.length > 1) parts.push(`${view.currencies.length} currencies, each totalled on its own`);
  return parts.join(" · ");
}
