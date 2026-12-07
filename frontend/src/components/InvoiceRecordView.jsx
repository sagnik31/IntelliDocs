// src/components/InvoiceRecordView.jsx
//
// Every part of an invoice's record (the finance pack's) with the lines
// each value was read from, and, while reviewing, the controls to confirm
// a part or correct one of its printed values. `record` is the reviewed
// view: a corrected value is shown as corrected, with what code derived
// from it worked out again by the AI service, and what was read is listed
// beside it. The same rules as a medical document's list of values
// (RecordView.jsx): a part is confirmed or corrected only while its source
// is on screen. See docs/adr/0011-clinician-review.md and docs/finance.md.
import React, { useState } from "react";
import { citationKey, sourceLines, sourceShownFor } from "../record/recordView.js";
import { INVOICE_ACKNOWLEDGED_BY_NAME, invoiceParts, partCitations } from "../record/invoiceView.js";
import { acknowledgementsNeeded } from "../record/review.js";
import { AuditMark, Fields, SourceButton, Status } from "./RecordView.jsx";
import ReviewControls, { CorrectionList } from "./ReviewControls.jsx";
import SourcePanel from "./SourcePanel.jsx";

const WHO = "a reviewer";

// The printed values of a part, each with its source.
function Printed({ fields, isSelected, onSelect }) {
  const read = fields.filter((f) => f.value !== null && f.value !== undefined);
  if (read.length === 0) return null;
  return (
    <ul className="mt-1 space-y-0.5 text-xs">
      {read.map((f) => (
        <li key={f.field} className="flex items-start justify-between gap-2">
          <span className="min-w-0 break-words">
            <span className="text-slate-500">{f.label}: </span>
            <span className="text-slate-900">{f.value}</span>
          </span>
          {f.citation && (
            <SourceButton citation={f.citation} selected={isSelected(f.citation)} onSelect={onSelect} />
          )}
        </li>
      ))}
    </ul>
  );
}

// `onReview`, `saving` and `audit` as RecordView's.
function InvoiceRecordView({ record, initialCitation, onReview, saving = false, sourceSlot, audit = null }) {
  const [selected, setSelected] = useState(() => {
    if (!initialCitation) return null;
    return sourceLines(record.pages, initialCitation).found ? initialCitation : null;
  });
  const [page, setPage] = useState(selected?.page ?? 1);

  function select(c) {
    setSelected(c);
    setPage(c.page);
  }
  const isSelected = (c) => selected !== null && citationKey(c) === citationKey(selected);
  const parts = invoiceParts(record);

  return (
    <div className="grid gap-4 md:grid-cols-2">
      <div className="space-y-2 min-w-0">
        <ul className="divide-y divide-slate-100 border border-slate-200 rounded-md">
          {parts.map((part) => {
            const citations = partCitations(part);
            const lit = citations.some(isSelected);
            return (
              <li key={part.id} className={`px-3 py-2 text-sm ${lit ? "bg-yellow-50" : ""}`}>
                <div className="font-medium break-words">{part.title}</div>
                <Printed fields={part.fields} isSelected={isSelected} onSelect={select} />
                <Fields fields={part.derived} derived />
                {part.status && <AuditMark audit={audit} id={part.id} />}
                <Status status={part.status} reasons={part.reasons} who={WHO} />
                <CorrectionList holder={part.holder} />
                {onReview && part.status && (
                  <ReviewControls
                    itemId={part.id}
                    holder={part.holder}
                    fields={part.fields}
                    onReview={onReview}
                    locked={saving}
                    confirmLabel={part.id === "document" ? "Confirm the invoice" : "Confirm"}
                    acknowledgements={acknowledgementsNeeded(part.holder, INVOICE_ACKNOWLEDGED_BY_NAME)}
                    citations={citations}
                    isShown={(cited) => sourceShownFor(cited, selected, page)}
                    onShow={(cited) => {
                      const first = cited.find(Boolean);
                      if (first) select(first);
                    }}
                  />
                )}
              </li>
            );
          })}
        </ul>
      </div>

      <div className="md:sticky md:top-4 self-start min-w-0">
        {sourceSlot && sourceSlot(page)}
        <SourcePanel pages={record.pages} page={page} citation={selected} onPage={setPage} />
      </div>
    </div>
  );
}

export default InvoiceRecordView;
