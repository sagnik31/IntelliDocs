// src/pages/ReviewQueuePage.jsx
//
// The organisation's documents that need attention, longest waiting first:
// those with flagged values to review and sign off, and those whose run
// failed. A document that passed every check is done and is not listed;
// audit samples are optional and have a filter of their own. Any clinician
// of the organisation may review any of them. See
// docs/adr/0011-clinician-review.md.
import React, { useEffect, useState } from "react";
import { Link } from "react-router";
import { fetchReviewQueue } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { queueLabel, reviewLink } from "../record/review.js";

const QUEUE_COLOURS = { audit: "text-purple-700", failed: "text-red-700" };

const TYPE_LABELS = { lab_report: "Lab report", prescription: "Prescription", other: "Other" };

function ReviewQueuePage() {
  const [entries, setEntries] = useState(null);
  const [error, setError] = useState(null);
  const [audits, setAudits] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setEntries(null);
    setError(null);
    fetchReviewQueue({ audits })
      .then((data) => !cancelled && setEntries(data.documents))
      .catch((err) => !cancelled && setError(err));
    return () => {
      cancelled = true;
    };
  }, [audits]);

  return (
    <div className="bg-white rounded-xl shadow p-6">
      <h1 className="text-xl font-semibold mb-1">Needs attention</h1>
      <div className="flex gap-2 text-sm mb-3" role="group" aria-label="Show">
        <button type="button" onClick={() => setAudits(false)} aria-pressed={!audits}
          className={`px-3 py-1 rounded border ${audits ? "border-slate-300" : "border-blue-600 bg-blue-50"}`}>
          Flagged or failed
        </button>
        <button type="button" onClick={() => setAudits(true)} aria-pressed={audits}
          className={`px-3 py-1 rounded border ${audits ? "border-blue-600 bg-blue-50" : "border-slate-300"}`}>
          Audit samples (optional)
        </button>
      </div>
      <p className="text-sm text-slate-600 mb-4">
        {audits
          ? "Documents that passed every check, drawn at random for a person to read in full. Checking them is optional; it measures how often a wrong value passes the checks."
          : "Documents with values the checks could not confirm, and runs that failed, longest waiting first. Open one, compare each flagged value with the original upload, confirm or correct it, then sign it off. Documents that passed every check are not listed: they need no sign-off."}
      </p>
      <ApiErrorNotice error={error} />
      {!entries && !error && <p className="text-sm text-slate-600">Loading…</p>}
      {entries && entries.length === 0 && <p className="text-sm text-slate-600">{audits ? "No audit sample is open." : "Nothing needs attention."}</p>}
      {entries && entries.length > 0 && (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-slate-500 border-b">
              <th className="py-1 pr-2">Waiting since</th>
              <th className="py-1 pr-2">Patient</th>
              <th className="py-1 pr-2">Document</th>
              <th className="py-1">Why</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((e) => (
              <tr key={e.document_id} className="border-b border-slate-100 align-top">
                <td className="py-2 pr-2 whitespace-nowrap">{(e.queued_at || "").slice(0, 10)}</td>
                <td className="py-2 pr-2">
                  <Link to={`/patients/${e.patient_id}`} className="text-blue-600 hover:underline">
                    {e.patient_name}
                  </Link>
                  <div className="text-xs text-slate-500 font-mono">{e.patient_mrn}</div>
                </td>
                <td className="py-2 pr-2">
                  <Link to={reviewLink(e)} className="text-blue-600 hover:underline">
                    {e.original_name}
                  </Link>
                  <div className="text-xs text-slate-500">
                    {TYPE_LABELS[e.document_type] || "Not yet read"}
                    {e.document_date ? ` · ${e.document_date}` : " · undated"}
                  </div>
                </td>
                <td className={`py-2 ${QUEUE_COLOURS[e.reason] || "text-amber-800"}`}>
                  {queueLabel(e)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export default ReviewQueuePage;
