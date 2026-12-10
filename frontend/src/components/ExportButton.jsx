// src/components/ExportButton.jsx
//
// Export: says first that the file leaves the app's protection, then asks
// where to save it and saves the zip of a folder's documents, or of
// documents picked on the documents list, there. The API audits it.
// See docs/adr/0015-patient-records-on-the-desktop.md.
import React, { useState } from "react";
import { fetchFolderExport, fetchSelectionExport } from "../api/client.js";
import Button from "../ui/Button.jsx";
import {
  exportDialog,
  chooseSaveTarget,
  exportFileName,
  exportSavedMessage,
  missingOriginalsOf,
  saveFile,
} from "../record/download.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

// `owner` is { folderId } or { documentIds }; size is the button's.
function ExportButton({ owner, size = "sm", disabled = false }) {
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
      const out = owner.documentIds ? await fetchSelectionExport(owner.documentIds) : await fetchFolderExport(owner.folderId);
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
      <Button
        size={size}
        disabled={disabled}
        onClick={() => {
          setError(null);
          setSaved(null);
          setOpen(true);
        }}
      >
        Export
      </Button>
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
