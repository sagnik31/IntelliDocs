// src/components/ProcessingPanel.jsx
//
// "Processing details": the document's latest run, step by step. Loaded
// each time it is opened. See docs/adr/0006-durable-traceable-runs.md.
import React, { useRef, useState } from "react";
import { fetchProcessing } from "../api/client.js";
import { runSummary, stepRow } from "../record/processing.js";

function ProcessingPanel({ documentId }) {
  const [run, setRun] = useState(undefined); // undefined: not loaded; null: never ran
  const [error, setError] = useState(null);

  const request = useRef(0);

  function load(e) {
    if (!e.currentTarget.open) return;
    request.current += 1;
    const mine = request.current;
    setError(null);
    fetchProcessing(documentId)
      .then((data) => mine === request.current && setRun(data.run))
      .catch((err) => mine === request.current && setError(err.message || "Could not load the processing details."));
  }

  return (
    <details className="mb-4 border border-line rounded-md" onToggle={load}>
      <summary className="cursor-pointer px-3 py-2 text-sm font-semibold text-fg">Processing details</summary>
      <div className="px-3 pb-3 text-xs">
        {error && <p className="text-danger">{error}</p>}
        {run === undefined && !error && <p className="text-muted">Loading…</p>}
        {run === null && <p className="text-muted">This document has not been processed yet.</p>}
        {run && (
          <>
            <p className="text-muted mb-2">
              {runSummary(run)} · <span className="font-mono">{run.graph_version}</span>
            </p>
            <table className="w-full">
              <thead>
                <tr className="text-left text-faint border-b">
                  <th className="py-1 pr-2">#</th>
                  <th className="py-1 pr-2">Step</th>
                  <th className="py-1 pr-2">Status</th>
                  <th className="py-1 pr-2">Model</th>
                  <th className="py-1 pr-2">Time</th>
                  <th className="py-1">Checks that failed</th>
                </tr>
              </thead>
              <tbody>
                {run.steps.map(stepRow).map((s) => (
                  <tr key={s.key} className="border-b border-line align-top">
                    <td className="py-1 pr-2">{s.key}</td>
                    <td className="py-1 pr-2">
                      {s.name}
                      {s.attempt && <span className="ml-1 text-warning">({s.attempt})</span>}
                    </td>
                    <td className={`py-1 pr-2 ${s.status === "failed" ? "text-danger" : ""}`}>{s.status}</td>
                    <td className="py-1 pr-2">
                      {s.model}
                      {s.calls > 1 && <span className="text-faint"> · {s.calls} calls</span>}
                    </td>
                    <td className="py-1 pr-2 whitespace-nowrap">{s.duration}</td>
                    <td className="py-1">
                      {s.failures.length > 0 && (
                        <ul>
                          {s.failures.map((f, i) => (
                            <li key={i}>{f}</li>
                          ))}
                        </ul>
                      )}
                      {s.error && <p className="text-danger">{s.error}</p>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </div>
    </details>
  );
}

export default ProcessingPanel;
