// src/shell/UploadDialog.jsx
//
// The one place files are uploaded: drop or pick several, each checked for
// its type and size before it is sent (record/uploads.js), then sent one at
// a time to the organisation. The run routes and files each one; "For
// patient" names the patient folder a file is uploaded for, which the
// patient-match check reads. Each finished upload tells the open page
// (UPLOADED_EVENT), so the documents list shows it at once. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
import React, { useEffect, useMemo, useRef, useState } from "react";
import { fetchFolders, uploadToOrganisation } from "../api/client.js";
import Button from "../ui/Button.jsx";
import Dialog from "../ui/Dialog.jsx";
import Dropzone from "../ui/Dropzone.jsx";
import Icon from "../ui/Icon.jsx";
import { Field, Input, Select } from "../ui/Field.jsx";
import { ACCEPTED_EXTENSIONS, rowsSummary, uploadRows } from "../record/uploads.js";

export const UPLOADED_EVENT = "intellidocs:uploaded";

const STATE_LOOK = {
  ready: { icon: "dot", tone: "text-muted", word: "Ready" },
  uploading: { icon: "spinner", tone: "text-muted", word: "Uploading" },
  uploaded: { icon: "check", tone: "text-success", word: "Uploaded" },
  failed: { icon: "alert", tone: "text-danger", word: "Not uploaded" },
  refused: { icon: "alert", tone: "text-warning", word: "Can't be uploaded" },
};

function PatientPicker({ value, onChange }) {
  const [folders, setFolders] = useState(null);
  const [query, setQuery] = useState("");
  useEffect(() => {
    let cancelled = false;
    fetchFolders({ kind: "entity", domain: "medical" })
      .then((list) => !cancelled && setFolders(Array.isArray(list) ? list : []))
      .catch(() => !cancelled && setFolders([]));
    return () => {
      cancelled = true;
    };
  }, []);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (folders || []).filter((f) => !q || f.name.toLowerCase().includes(q) || (f.mrn || "").toLowerCase().includes(q));
  }, [folders, query]);
  if (folders && folders.length === 0) return null;
  return (
    <Field label="For patient (optional)" hint="Files read as medical records go into this patient's folder, and are checked against their details.">
      <div className="flex flex-col gap-2">
        <Input type="search" placeholder="Search patients" value={query} onChange={(e) => setQuery(e.target.value)} aria-label="Search patients" />
        <Select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Patient">
          <option value="">No patient: file each by the name printed on it</option>
          {shown.map((f) => (
            <option key={f.id} value={f.id}>
              {f.mrn ? `${f.name} (${f.mrn})` : f.name}
            </option>
          ))}
        </Select>
      </div>
    </Field>
  );
}

export default function UploadDialog({ open, onClose }) {
  const [rows, setRows] = useState([]);
  const [forFolder, setForFolder] = useState("");
  const [sending, setSending] = useState(false);
  const added = useRef(0);

  useEffect(() => {
    if (!open) {
      setRows([]);
      setForFolder("");
      added.current = 0;
    }
  }, [open]);

  function addFiles(files) {
    const next = uploadRows(files, added.current);
    added.current += next.length;
    setRows((prev) => [...prev, ...next]);
  }

  function setRow(key, change) {
    setRows((prev) => prev.map((r) => (r.key === key ? { ...r, ...change } : r)));
  }

  async function send() {
    setSending(true);
    for (const row of rows.filter((r) => r.state === "ready" || r.state === "failed")) {
      setRow(row.key, { state: "uploading", message: "" });
      try {
        const doc = await uploadToOrganisation(row.file, forFolder);
        setRow(row.key, { state: "uploaded", message: doc?.duplicate_of ? "Already uploaded once: kept as a copy" : "" });
        window.dispatchEvent(new CustomEvent(UPLOADED_EVENT, { detail: { id: doc?.id } }));
      } catch (err) {
        setRow(row.key, { state: "failed", message: err?.message || "The upload failed" });
      }
    }
    setSending(false);
  }

  const toSend = rows.filter((r) => r.state === "ready" || r.state === "failed").length;
  const summary = rowsSummary(rows);

  return (
    <Dialog
      open={open}
      onClose={() => !sending && onClose()}
      title="Upload documents"
      wide
      footer={
        <>
          {summary && <span className="mr-auto self-center text-xs text-muted">{summary}</span>}
          <Button onClick={onClose} disabled={sending}>
            {toSend === 0 && rows.length > 0 ? "Done" : "Cancel"}
          </Button>
          <Button variant="primary" icon="upload" onClick={send} loading={sending} disabled={toSend === 0}>
            {toSend > 1 ? `Upload ${toSend} files` : "Upload"}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="text-muted">
          Upload anything: each file is read, sorted by its kind (medical, finance or other) and filed by the name printed on it. No setup
          needed.
        </p>
        <Dropzone onFiles={addFiles} accept={ACCEPTED_EXTENSIONS.join(",")} disabled={sending} hint="PDF, JPEG or PNG, up to 20 MB each" />
        {rows.length > 0 && (
          <ul className="divide-y divide-line rounded-md border border-line" aria-label="Files">
            {rows.map((r) => {
              const look = STATE_LOOK[r.state];
              return (
                <li key={r.key} className="flex items-start gap-2 px-3 py-2">
                  <Icon name={look.icon} className={`mt-0.5 h-4 w-4 shrink-0 ${look.tone}`} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{r.name}</div>
                    <div className={`text-xs ${r.state === "uploaded" ? "text-muted" : look.tone}`}>
                      {look.word}
                      {r.message ? `: ${r.message}` : ""}
                    </div>
                  </div>
                  {(r.state === "ready" || r.state === "refused") && !sending && (
                    <button
                      type="button"
                      className="text-xs text-link hover:underline"
                      onClick={() => setRows((prev) => prev.filter((x) => x.key !== r.key))}
                    >
                      Remove
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        <PatientPicker value={forFolder} onChange={setForFolder} />
      </div>
    </Dialog>
  );
}
