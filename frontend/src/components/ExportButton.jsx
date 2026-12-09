// src/components/ExportButton.jsx
//
// Export: says first that the file leaves the app's protection, then asks
// where to save it and saves the zip of a patient's records or a folder's
// documents there. The API audits it.
// See docs/adr/0015-patient-records-on-the-desktop.md.
import React, { useState } from "react";
import { fetchCaseExport, fetchPatientExport } from "../api/client.js";
import {
  exportDialog,
  chooseSaveTarget,
  exportFileName,
  exportSavedMessage,
  missingOriginalsOf,
  saveFile,
} from "../record/download.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

// `owner` is { patientId } or { caseId }.
function ExportButton({ owner }) {
  const dialog = exportDialog(owner);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [saved, setSaved] = useState(null); // the message once saved

  async function save() {
    setError(null);
    setSaved(null);
    try {
      const name = exportFileName(new Date());
      // Asked first, while the click still counts as the person's.
      const handle = await chooseSaveTarget(window, name);
      if (handle === null) return; // cancelled in the save dialog
      setBusy(true);
      const out = owner.caseId ? await fetchCaseExport(owner.caseId) : await fetchPatientExport(owner.patientId);
      await saveFile(handle, out.blob, handle ? name : out.name, document);
      setSaved(exportSavedMessage(missingOriginalsOf(out.headers?.get("X-IntelliDocs-Missing-Originals"))));
      setOpen(false);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button
        type="button"
        onClick={() => {
          setError(null);
          setOpen(true);
        }}
        className="text-sm text-link hover:underline"
      >
        Export
      </button>
      {saved && !open && (
        <span role="status" className={`text-sm ${saved === "Export saved." ? "text-success" : "text-warning"}`}>
          {saved}
        </span>
      )}
      {open && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="export-title"
          className="fixed inset-0 z-40 flex items-center justify-center bg-scrim/40 p-4"
        >
          <div className="bg-surface rounded-lg border border-line shadow-card-pop max-w-lg w-full p-6">
            <h2 id="export-title" className="text-lg font-semibold mb-2">
              {dialog.title}
            </h2>
            <p className="text-sm text-fg mb-4">{dialog.warning}</p>
            <ApiErrorNotice error={error} />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setOpen(false)}
                disabled={busy}
                className="px-3 py-1.5 text-sm rounded-md border bg-surface text-fg hover:bg-subtle disabled:opacity-60"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={save}
                disabled={busy}
                className="px-3 py-1.5 text-sm rounded-md bg-primary text-on-primary hover:bg-primary-hover disabled:opacity-60"
              >
                {busy ? "Preparing the export..." : "Choose where to save"}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

export default ExportButton;
