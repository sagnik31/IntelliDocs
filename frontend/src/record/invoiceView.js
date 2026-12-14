// src/record/invoiceView.js
//
// Turns an invoice's record (the finance pack's, as reviewed: GET
// /documents/{id}/record?view=reviewed) into what the document page lists:
// each part a reviewer confirms or corrects (the invoice as a whole, the
// vendor, the buyer, the details, each line and the totals), with its
// printed values, the source of each, and what code derived from them.
// Plain functions, so `npm test` checks them. The rules a review follows
// are the medical pack's, kept by the AI service
// (scripts/src/domains/finance/review.py): this module only says what can
// be offered. See docs/adr/0011-clinician-review.md and docs/finance.md.

const PARTY_FIELDS = [
  ["name", "Name"],
  ["gstin", "GSTIN"],
  ["address", "Address"],
  ["state", "State"],
];

const DETAIL_FIELDS = [
  ["invoice_number", "Invoice number"],
  ["invoice_date", "Invoice date"],
  ["due_date", "Due date"],
  ["place_of_supply", "Place of supply"],
  ["currency", "Currency"],
];

const LINE_FIELDS = [
  ["description", "Description"],
  ["hsn_sac", "HSN/SAC"],
  ["quantity", "Quantity"],
  ["unit_price", "Unit price"],
  ["tax_rate", "Tax rate"],
  ["amount", "Amount"],
];

const TOTAL_FIELDS = [
  ["subtotal", "Subtotal"],
  ["cgst", "CGST"],
  ["sgst", "SGST"],
  ["igst", "IGST"],
  ["cess", "Cess"],
  ["round_off", "Round-off"],
  ["total", "Total"],
];

// The taxes whose printed rate can be corrected on its own (`cgst.rate`).
const RATED = new Set(["cgst", "sgst", "igst", "cess"]);

// A review of the invoice as a whole must acknowledge LC-48 by name.
export const INVOICE_ACKNOWLEDGED_BY_NAME = {
  "LC-48":
    "I have checked the folder's other invoices: this is not the same invoice uploaded twice, or I will delete the copy.",
};

function shown(value) {
  return value === null || value === undefined || value === "" ? null : String(value);
}

function derivedList(pairs) {
  return pairs.filter(([, v]) => shown(v) !== null).map(([label, v]) => ({ label, value: String(v) }));
}

function base(id, title, holder) {
  return {
    id,
    title,
    holder,
    status: holder.provenance?.status ?? null,
    reasons: holder.provenance?.low_confidence_reasons ?? [],
  };
}

function addedFields(holder) {
  return new Set((holder.corrections || []).map((c) => c.field));
}

// A party's or the details' sourced texts: one not read can't be
// corrected (there is no place it was read from), except the invoice's
// date when none was read, which a reviewer adds from the source.
function sourcedFields(holder, fields) {
  const printed = holder.printed || {};
  const added = addedFields(holder);
  const out = [];
  for (const [field, label] of fields) {
    const v = printed[field];
    if (v) out.push({ field, label, value: v.text, citation: v.citation });
    else if (field === "invoice_date" && (!printed.invoice_date || added.has(field))) {
      out.push({ field, label: `${label} (not read; add it)`, value: null });
    }
  }
  return out;
}

function party(id, title, holder) {
  const d = holder.derived || {};
  return {
    ...base(id, title, holder),
    fields: sourcedFields(holder, PARTY_FIELDS),
    derived: derivedList([
      ["GSTIN", d.gstin],
      ["State code", d.state_code],
    ]),
  };
}

function details(holder) {
  const d = holder.derived || {};
  return {
    ...base("details", "Invoice details", holder),
    fields: sourcedFields(holder, DETAIL_FIELDS),
    derived: derivedList([
      ["Invoice date", d.invoice_date],
      ["Due date", d.due_date],
      ["Place of supply code", d.place_of_supply_code],
    ]),
  };
}

function line(holder) {
  const p = holder.printed;
  const d = holder.derived || {};
  // Every part of a line cites the line's row; a part not read may be
  // entered, as a medical item's plain fields may.
  const fields = LINE_FIELDS.map(([field, label]) => ({
    field,
    label,
    value: shown(p[field]),
    citation: p.citation,
  }));
  return {
    ...base(holder.id, p.description, holder),
    fields,
    derived: derivedList([
      ["Quantity", d.quantity],
      ["Unit price", d.unit_price],
      ["Tax rate (%)", d.tax_rate],
      ["Amount", d.amount],
    ]),
  };
}

function totals(holder) {
  const p = holder.printed || {};
  const d = holder.derived || {};
  const fields = [];
  for (const [field, label] of TOTAL_FIELDS) {
    const v = p[field];
    if (!v) continue;
    fields.push({ field, label, value: v.text, citation: v.citation });
    if (RATED.has(field)) {
      fields.push({ field: `${field}.rate`, label: `${label} rate`, value: shown(v.rate), citation: v.citation });
    }
  }
  return {
    ...base("totals", "Totals", holder),
    fields,
    derived: derivedList([
      ...TOTAL_FIELDS.map(([field, label]) => [label, d[field]]),
      ["CGST rate (%)", d.cgst_rate],
      ["SGST rate (%)", d.sgst_rate],
      ["IGST rate (%)", d.igst_rate],
      ["Cess rate (%)", d.cess_rate],
    ]),
  };
}

// The parts of an invoice in the order the page lists them: [{ id, title,
// holder, status, reasons, fields: [{ field, label, value, citation? }],
// derived: [{ label, value }] }]. The invoice as a whole has no fields: it
// is confirmed, never corrected.
export function invoiceParts(record) {
  const out = [];
  if (record.document) {
    out.push({ ...base("document", "The invoice as a whole", record.document), fields: [], derived: [] });
  }
  if (record.vendor) out.push(party("vendor", "Vendor", record.vendor));
  if (record.buyer) out.push(party("buyer", "Buyer", record.buyer));
  if (record.details) out.push(details(record.details));
  for (const item of record.line_items || []) out.push(line(item));
  if (record.totals) out.push(totals(record.totals));
  return out;
}

// The citations a part's values were read from, in order, each once.
export function partCitations(part) {
  const seen = new Set();
  const out = [];
  for (const f of part.fields) {
    const c = f.citation;
    if (!c) continue;
    const key = `${c.page}:${c.first_line}-${c.last_line}`;
    if (!seen.has(key)) {
      seen.add(key);
      out.push(c);
    }
  }
  return out;
}
