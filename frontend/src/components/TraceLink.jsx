// src/components/TraceLink.jsx
//
// "Timeline": the trace a run, a question or a summary was part of, for
// someone who may read runs. Nothing for anyone else, or with no trace.
import React from "react";
import { Link } from "react-router";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";

export default function TraceLink({ traceId, className = "" }) {
  const { user } = useAuth();
  if (!traceId || !can(user, PERM.runsRead)) return null;
  return (
    <Link to={`/admin/traces/${traceId}`} className={`text-link hover:underline ${className}`}>
      Timeline
    </Link>
  );
}
