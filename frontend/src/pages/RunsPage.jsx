// src/pages/RunsPage.jsx
//
// Admins see the organisation's pipeline runs, newest first: how each went
// and, for one run, how each step went. No document, patient or content is
// shown: the API sends none. See docs/adr/0006-durable-traceable-runs.md.
import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { fetchRuns } from "../api/client.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import TraceLink from "../components/TraceLink.jsx";
import { codeLine, runLine } from "../record/trace.js";

function RunsPage() {
  const [runs, setRuns] = useState([]);
  const [next, setNext] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = useCallback(async (cursor) => {
    setLoading(true);
    setError(null);
    try {
      const page = await fetchRuns(cursor);
      setRuns((prev) => (cursor ? [...prev, ...page.runs] : page.runs));
      setNext(page.next_before ? { before: page.next_before, beforeRun: page.next_before_run } : null);
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="bg-surface rounded-lg border border-line shadow-card p-6">
      <h1 className="text-xl font-semibold mb-1">Pipeline runs</h1>
      <p className="text-sm text-muted mb-4">
        How the processing of each document went in your organisation. Which document a run was for is not
        shown, nor anything a step read or wrote.
      </p>

      <ApiErrorNotice error={error} />

      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-faint border-b">
              <th className="py-2 pr-3 font-medium">Run</th>
              <th className="py-2 pr-3 font-medium">Graph</th>
              <th className="py-2 pr-3 font-medium">Models</th>
              <th className="py-2 font-medium">Code</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.run_id} className="border-b align-top">
                <td className="py-1.5 pr-3">
                  <Link to={`/admin/runs/${r.run_id}`} className="text-link hover:underline">
                    {runLine(r)}
                  </Link>
                  {r.has_error && <span className="ml-2 text-danger">error</span>}
                  <TraceLink traceId={r.trace_id} className="ml-2 text-xs" />
                </td>
                <td className="py-1.5 pr-3 font-mono text-xs">{r.graph_version}</td>
                <td className="py-1.5 pr-3 text-xs">{(r.models_used || []).join(", ")}</td>
                <td className="py-1.5 font-mono text-xs">{codeLine(r)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {loading && <p className="text-sm text-muted mt-3">Loading...</p>}
      {!loading && runs.length === 0 && !error && <p className="text-sm text-faint mt-3">No runs yet.</p>}
      {!loading && next && (
        <button type="button" onClick={() => load(next)} className="mt-4 text-sm text-link hover:underline">
          Older runs
        </button>
      )}
    </div>
  );
}

export default RunsPage;
