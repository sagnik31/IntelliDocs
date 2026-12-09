// src/components/DesktopNotice.jsx
//
// The desktop app's first-run notice, shown once per browser until it is
// acknowledged (desktop.js keeps that).
import React, { useState } from "react";
import { Link } from "react-router";
import { markNoticeSeen, noticeSeen } from "../desktop.js";
import { NOT_A_DEVICE } from "../pages/SettingsPage.jsx";

function storage() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function DesktopNotice() {
  const [open, setOpen] = useState(() => !noticeSeen(storage()));
  if (!open) return null;
  function close() {
    markNoticeSeen(storage());
    setOpen(false);
  }
  return (
    <div role="dialog" aria-modal="true" aria-labelledby="notice-title" className="fixed inset-0 z-50 bg-scrim/40 flex items-center justify-center p-4">
      <div className="bg-surface rounded-lg border border-line shadow-card-pop p-6 max-w-lg space-y-3 text-sm">
        <h1 id="notice-title" className="text-xl font-semibold">
          Before you start
        </h1>
        <p>{NOT_A_DEVICE}</p>
        <p>
          Everything runs on this computer: the database, the documents and the models in your Ollama. Nothing is
          sent anywhere else.
        </p>
        <p>
          To try it, use the synthetic sample documents that come with it (fictional patients), not real ones. Reading
          a page takes a few minutes on a CPU.
        </p>
        <p className="text-muted">
          The <Link to="/settings" onClick={close} className="underline">Settings</Link> page says whether your models are
          the builds the evals measured.
        </p>
        <button type="button" onClick={close} className="px-4 py-2 rounded-md bg-primary text-on-primary">
          I understand
        </button>
      </div>
    </div>
  );
}

export default DesktopNotice;
