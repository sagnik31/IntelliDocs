// src/components/ReopenNotice.jsx
//
// What the desktop app shows where a password would be asked for: it has
// none, so it says how to open it again (desktop.js).
import React from "react";
import { REOPEN } from "../desktop.js";

function ReopenNotice({ title, error }) {
  return (
    <div className="bg-white rounded-xl shadow p-6 max-w-md">
      <h1 className="text-xl font-semibold mb-2">{title}</h1>
      {error && (
        <div role="alert" className="mb-3 text-sm text-red-600 bg-red-50 border border-red-100 rounded-md px-3 py-2">
          {error}
        </div>
      )}
      <p className="text-sm text-slate-700">{REOPEN}</p>
    </div>
  );
}

export default ReopenNotice;
