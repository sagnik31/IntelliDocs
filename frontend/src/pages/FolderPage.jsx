// src/pages/FolderPage.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import {
  deleteCase,
  deleteDocument,
  fetchCase,
  fetchCaseDocuments,
  isTransient,
  pollDelay,
  reprocessDocument,
  uploadCaseDocument,
} from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import ChatPanel from "../components/ChatPanel.jsx";
import ExportButton from "../components/ExportButton.jsx";
import { deleteFolderDocumentQuestion, deleteFolderQuestion } from "../record/cases.js";
import { statusLabel } from "../record/review.js";
import { progressLine, splitFiles, uploadSummary } from "../record/uploads.js";

const BADGE_CLASSES = {
  not_started: "bg-slate-100 text-slate-600",
  processing: "bg-yellow-100 text-yellow-800",
  checks_passed: "bg-sky-100 text-sky-800",
  verified: "bg-emerald-100 text-emerald-800",
  needs_review: "bg-amber-100 text-amber-800",
  failed: "bg-red-100 text-red-700",
};

// Processing starts at upload, so a new document may briefly have no job yet.
const isPending = (doc) => doc.insight_status === "processing" || doc.insight_status === "not_started";

// One folder of invoices: upload several at once or by dropping them,
// follow each one's progress, try a failed one again, open, delete; and
// delete the folder. Each invoice is read by the finance pack, which also
// compares it with the folder's other invoices for duplicates.
function FolderPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const [folder, setFolder] = useState(null);
  const [documents, setDocuments] = useState(null); // null: not loaded yet
  const [listError, setListError] = useState(null);
  const deleted = useRef(new Set());
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [error, setError] = useState(null);
  const [files, setFiles] = useState([]);
  const [uploading, setUploading] = useState("");
  const [uploadNote, setUploadNote] = useState("");
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef(null);

  const showDocuments = useCallback((list) => {
    setDocuments((list ?? []).filter((d) => !deleted.current.has(d.id)));
    setListError(null);
  }, []);

  const loadDocuments = useCallback(async () => {
    try {
      showDocuments(await fetchCaseDocuments(id));
    } catch (err) {
      setListError(err);
    }
  }, [id, showDocuments]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    fetchCase(id)
      .then(async (f) => {
        if (cancelled) return;
        setFolder(f);
        await loadDocuments();
      })
      .catch((err) => !cancelled && setLoadError(err))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [id, loadDocuments]);

  // Refresh quietly while any document is still being processed, as the
  // patient page does.
  const [polls, setPolls] = useState(0);
  const pending = (documents ?? []).some(isPending) || (listError !== null && isTransient(listError));
  useEffect(() => {
    if (!pending) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const data = await fetchCaseDocuments(id, { background: true });
        if (!cancelled) showDocuments(data);
      } catch (err) {
        if (!isTransient(err)) {
          if (!cancelled) setListError(err);
          return;
        }
      }
      if (!cancelled) setPolls((n) => n + 1);
    }, pollDelay(polls));
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [id, pending, polls, showDocuments]);

  async function uploadFiles(picked) {
    const { accepted, refused } = splitFiles(picked);
    setError(null);
    setUploadNote("");
    let uploaded = 0;
    const failed = [];
    let lastError = null;
    for (const [i, f] of accepted.entries()) {
      setUploading(`Uploading ${i + 1} of ${accepted.length}...`);
      try {
        await uploadCaseDocument(id, f);
        uploaded++;
      } catch (err) {
        failed.push(f.name);
        lastError = err;
      }
    }
    setUploading("");
    setFiles([]);
    if (fileInput.current) fileInput.current.value = "";
    setError(lastError);
    setUploadNote(uploadSummary({ uploaded, failed, refused }));
    if (uploaded > 0) {
      setPolls(0);
      await loadDocuments();
    }
  }

  function handleUpload(e) {
    e.preventDefault();
    if (files.length > 0) uploadFiles(files);
  }

  function handleDrop(e) {
    e.preventDefault();
    setDragging(false);
    if (!uploading) uploadFiles(e.dataTransfer.files);
  }

  async function handleTryAgain(doc) {
    setError(null);
    try {
      await reprocessDocument(doc.id);
      setPolls(0);
      await loadDocuments();
    } catch (err) {
      setError(err);
    }
  }

  async function handleDelete(doc) {
    if (!window.confirm(deleteFolderDocumentQuestion(doc))) return;
    setError(null);
    try {
      await deleteDocument(doc.id);
      deleted.current.add(doc.id);
      setDocuments((docs) => docs.filter((d) => d.id !== doc.id));
    } catch (err) {
      setError(err);
    }
  }

  async function handleDeleteFolder() {
    if (!window.confirm(deleteFolderQuestion(folder, documents?.length ?? 0))) return;
    setError(null);
    try {
      await deleteCase(id);
      navigate("/folders", { replace: true });
    } catch (err) {
      setError(err);
    }
  }

  if (loading) return <p className="text-sm text-slate-600">Loading folder...</p>;
  if (loadError) {
    return (
      <div className="bg-white rounded-xl shadow p-6">
        <ApiErrorNotice error={loadError} backTo="/folders" backLabel="Back to folders" />
      </div>
    );
  }

  return (
    <div className="bg-white rounded-xl shadow p-6">
      <div className="flex items-start justify-between mb-4">
        <div>
          <h1 className="text-xl font-semibold">{folder.name}</h1>
          <p className="text-sm text-slate-500">Invoices and receipts</p>
        </div>
        <div className="flex items-center gap-4">
          {can(user, PERM.documentRead) && <ExportButton owner={{ caseId: id }} />}
          {can(user, PERM.caseDelete) && (
            <button onClick={handleDeleteFolder} className="text-red-600 hover:underline text-sm font-medium">
              Delete folder
            </button>
          )}
        </div>
      </div>
      <ApiErrorNotice error={error} />

      {can(user, PERM.documentUpload) && (
        <form
          onSubmit={handleUpload}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={handleDrop}
          className={`mb-2 flex flex-wrap items-center gap-3 rounded-md border-2 border-dashed px-3 py-3 ${
            dragging ? "border-indigo-400 bg-indigo-50" : "border-slate-200"
          }`}
        >
          <input
            ref={fileInput}
            type="file"
            multiple
            accept=".pdf,.jpg,.jpeg,.png"
            aria-label="Invoices to upload"
            onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
            className="block text-sm text-slate-700 file:mr-4 file:py-1.5 file:px-3 file:rounded file:border-0 file:text-sm file:font-medium file:bg-slate-100 file:text-slate-700 hover:file:bg-slate-200"
          />
          <button
            type="submit"
            disabled={uploading !== "" || files.length === 0}
            className="px-4 py-1.5 text-sm rounded-md bg-slate-900 text-white disabled:opacity-60"
          >
            {uploading || (files.length > 1 ? `Upload ${files.length} files` : "Upload")}
          </button>
          <span className="text-xs text-slate-500">or drop PDF, JPEG or PNG files here</span>
        </form>
      )}
      {uploadNote && (
        <p role="status" className="mb-4 text-xs text-slate-600">
          {uploadNote}
        </p>
      )}

      <h2 className="text-sm font-semibold text-slate-700 mb-2">Documents</h2>
      <ApiErrorNotice error={listError} />
      {documents === null ? (
        !listError && <p className="text-sm text-slate-500">Loading documents...</p>
      ) : documents.length === 0 ? (
        <p className="text-sm text-slate-500">No documents in this folder yet.</p>
      ) : (
        <ul className="space-y-2">
          {documents.map((doc) => {
            const status = doc.insight_status || "not_started";
            const mine = doc.uploaded_by === user.id;
            return (
              <li key={doc.id} className="flex items-center justify-between text-sm border rounded-md px-3 py-2">
                <div className="flex flex-col">
                  <span className="font-medium text-slate-800">{doc.original_name}</span>
                  <span className="text-xs text-slate-500">
                    {new Date(doc.uploaded_at).toLocaleString()}
                    {doc.uploaded_by_name && <> · uploaded by {mine ? "you" : doc.uploaded_by_name}</>}
                    {doc.duplicate_of && <> · same file as an earlier upload</>}
                  </span>
                  {progressLine(doc) && <span className="text-xs text-yellow-800">{progressLine(doc)}...</span>}
                </div>
                <div className="flex items-center gap-3">
                  <span className={`text-xs font-medium px-2 py-0.5 rounded ${BADGE_CLASSES[status] || BADGE_CLASSES.not_started}`}>
                    {statusLabel(status)}
                  </span>
                  {status === "failed" && can(user, PERM.documentReprocess) && (
                    <button onClick={() => handleTryAgain(doc)} className="text-blue-600 hover:underline text-xs font-medium">
                      Try again
                    </button>
                  )}
                  <Link to={`/insights/${doc.id}`} className="text-blue-600 hover:underline text-xs font-medium">
                    Open
                  </Link>
                  {can(user, PERM.documentDelete) && (
                    <button onClick={() => handleDelete(doc)} className="text-red-600 hover:underline text-xs font-medium">
                      Delete
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {can(user, PERM.summaryRead) && (
        <div className="mt-8 pt-6 border-t">
          <Link
            to={`/folders/${id}/summary`}
            className="block w-full text-center px-4 py-2 bg-indigo-600 text-white rounded-md font-medium hover:bg-indigo-700 transition-colors"
          >
            Folder summary
          </Link>
        </div>
      )}

      {folder && can(user, PERM.documentRead) && <ChatPanel key={id} owner={{ caseId: id }} />}

      <div className="mt-6">
        <Link to="/folders" className="text-blue-600 hover:underline text-sm font-medium">
          ← Back to folders
        </Link>
      </div>
    </div>
  );
}

export default FolderPage;
