// src/components/DecisionsPanel.jsx
//
// A document's decision trail as sentences, newest first: how its domain
// was decided and how it was filed, by the rules, the embedding model or a
// person, and when (record/decisions.js). A decision a later one replaced
// is marked. The evidence's values are never shown. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import React, { useEffect, useState } from "react";
import { fetchDecisions } from "../api/client.js";
import { decisionRows } from "../record/decisions.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

export default function DecisionsPanel({ documentId, folders, refresh = 0 }) {
  const [trail, setTrail] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let cancelled = false;
    setError(null);
    fetchDecisions(documentId)
      .then((data) => !cancelled && setTrail(data?.decisions || []))
      .catch((err) => !cancelled && setError(err));
    return () => {
      cancelled = true;
    };
  }, [documentId, refresh]);

  if (error) return <ApiErrorNotice error={error} />;
  if (!trail) return <p className="text-sm text-muted">Loading the decisions…</p>;
  const rows = decisionRows(trail, folders);
  if (rows.length === 0) return <p className="text-sm text-muted">No decision has been made about this document yet.</p>;
  return (
    <ol className="flex flex-col gap-3" aria-label="Decisions about this document">
      {rows.map((r) => (
        <li key={r.id} className={`border-l-2 pl-3 ${r.superseded ? "border-line text-muted" : "border-primary text-fg"}`}>
          <p className="text-sm">
            <span className="mr-2 text-xs font-medium uppercase tracking-wide text-faint">{r.kind === "route" ? "Domain" : "Filing"}</span>
            {r.sentence}
            {r.superseded && <span className="ml-2 text-xs text-faint">(replaced)</span>}
          </p>
          <p className="text-xs text-faint">
            {r.by}
            {r.when ? ` · ${r.when}` : ""}
          </p>
        </li>
      ))}
    </ol>
  );
}
