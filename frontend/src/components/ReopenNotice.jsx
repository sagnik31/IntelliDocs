// src/components/ReopenNotice.jsx
//
// What the desktop app shows where a password would be asked for: it has
// none, so it says how to open it again (desktop.js).
import React from "react";
import { REOPEN } from "../desktop.js";

function ReopenNotice({ title, error }) {
  return (
    <div className="bg-surface rounded-lg border border-line shadow-card p-6 max-w-md">
      <h1 className="text-xl font-semibold mb-2">{title}</h1>
      {error && (
        <div role="alert" className="mb-3 text-sm text-danger bg-danger-soft border border-danger-line rounded-md px-3 py-2">
          {error}
        </div>
      )}
      <p className="text-sm text-fg">{REOPEN}</p>
    </div>
  );
}

export default ReopenNotice;
