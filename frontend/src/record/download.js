// src/record/download.js
//
// Saving a file the API sends (a patient's export) where the person
// chooses. The app window and Chromium browsers offer the save dialog
// (showSaveFilePicker); elsewhere the browser's own download is used.
// See docs/adr/0015-patient-records-on-the-desktop.md.

// What the export dialog says before anything is fetched: a patient's
// export, and a folder's.
export const FOLDER_EXPORT_WARNING =
  "The export is one zip file with this folder's documents: each document's original file, its page as a " +
  "printable page with every value's page and lines, and the records as JSON. Once saved, the file is outside " +
  "IntelliDocs's protection: nothing records who opens it, and deleting the folder here doesn't delete it. Save it " +
  "only where these records may be kept.";

// The dialog's title and warning for an export's owner ({ patientId } or
// { caseId }).
export function exportDialog(owner) {
  if (owner?.caseId) return { title: "Export this folder's documents", warning: FOLDER_EXPORT_WARNING };
  return { title: "Export this patient's records", warning: EXPORT_WARNING };
}

export const EXPORT_WARNING =
  "The export is one zip file with this patient's records: each document's original file, its page and the " +
  "summary as printable pages with every value's page and lines, and the records as JSON. Once saved, the file " +
  "is outside IntelliDocs's protection: nothing records who opens it, and deleting the patient here doesn't delete " +
  "it. Save it only where patient records may be kept.";

// How many originals the export lacked, from its X-IntelliDocs-Missing-Originals
// header (a count, never a name); 0 when absent or unreadable.
export function missingOriginalsOf(header) {
  const n = Number.parseInt(header ?? "", 10);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

// What the page says once the export is saved.
export function exportSavedMessage(missing) {
  if (!missing) return "Export saved.";
  return missing === 1
    ? "Export saved, but 1 original file was missing."
    : `Export saved, but ${missing} original files were missing.`;
}

// The name offered in the save dialog, from the local date.
export function exportFileName(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return `intellidocs-export-${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}.zip`;
}

// Asks where to save, while the click's activation still holds: a file
// handle, null when the person cancelled, or undefined when there is no
// save dialog to ask with.
export async function chooseSaveTarget(win, name) {
  if (typeof win.showSaveFilePicker !== "function") return undefined;
  try {
    return await win.showSaveFilePicker({
      suggestedName: name,
      types: [{ description: "Zip file", accept: { "application/zip": [".zip"] } }],
    });
  } catch (err) {
    if (err?.name === "AbortError") return null;
    throw err;
  }
}

// Writes the blob to the chosen file, or, with no handle, hands it to the
// browser as a download.
export async function saveFile(handle, blob, name, doc) {
  if (handle) {
    const out = await handle.createWritable();
    await out.write(blob);
    await out.close();
    return;
  }
  const url = URL.createObjectURL(blob);
  try {
    const a = doc.createElement("a");
    a.href = url;
    a.download = name;
    doc.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 60000).unref?.();
  }
}
