// src/pages/PatientPage.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import {
  deleteDocument,
  deletePatient,
  fetchPatient,
  fetchPatientDocuments,
  isTransient,
  pollDelay,
  updatePatient,
  uploadDocument,
} from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import PatientForm from "../components/PatientForm.jsx";
import {
  changedDetails,
  deleteDocumentQuestion,
  deletePatientQuestion,
  describePatient,
  duplicateWarning,
} from "../patients.js";
import { statusLabel } from "../record/review.js";

const BADGE_CLASSES = {
  not_started: "bg-slate-100 text-slate-600",
  processing: "bg-yellow-100 text-yellow-800",
  checks_passed: "bg-sky-100 text-sky-800",
  verified: "bg-emerald-100 text-emerald-800",
  needs_review: "bg-amber-100 text-amber-800",
  failed: "bg-red-100 text-red-700",
};
const STATUS_BADGES = Object.fromEntries(
  Object.entries(BADGE_CLASSES).map(([k, className]) => [k, { label: statusLabel(k), className }])
);

// Processing starts at upload, so a new document may briefly have no job yet.
const isPending = (doc) =>
  doc.insight_status === "processing" || doc.insight_status === "not_started";

// One patient: details (editable), documents (upload, open, delete your
// own), and the way to the patient summary.
function PatientPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  // Set by the patients page when this patient was just added.
  const duplicate = duplicateWarning(useLocation().state?.sameNameAndBirth);
  const { user } = useAuth();
  const [patient, setPatient] = useState(null);
  const [documents, setDocuments] = useState(null); // null: not loaded yet
  const [listError, setListError] = useState(null); // the documents couldn't be loaded
  // Deleted here: a list the API answered before the delete may name them.
  const deleted = useRef(new Set());
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null); // the patient couldn't be loaded
  const [error, setError] = useState(null); // an action failed
  const [editing, setEditing] = useState(false);
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);

  const showDocuments = useCallback((list) => {
    setDocuments((list ?? []).filter((d) => !deleted.current.has(d.id)));
    setListError(null);
  }, []);

  const loadDocuments = useCallback(async () => {
    try {
      showDocuments(await fetchPatientDocuments(id));
    } catch (err) {
      setListError(err);
    }
  }, [id, showDocuments]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    fetchPatient(id)
      .then(async (p) => {
        if (cancelled) return;
        setPatient(p);
        await loadDocuments();
      })
      .catch((err) => !cancelled && setLoadError(err))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [id, loadDocuments]);

  // Refresh quietly while any document is still being processed, or while
  // the list couldn't be read (an upload may be running unseen): a
  // background poll (it doesn't keep the session alive), less often as it
  // goes on, and kept going through a transient error.
  const [polls, setPolls] = useState(0);
  const pending = (documents ?? []).some(isPending) || (listError !== null && isTransient(listError));
  useEffect(() => {
    if (!pending) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const data = await fetchPatientDocuments(id, { background: true });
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

  async function handleSave(details) {
    // Only what was changed here, so a colleague's edit of another field
    // since this page loaded stays.
    const changes = changedDetails(patient, details);
    if (Object.keys(changes).length > 0) setPatient(await updatePatient(id, changes));
    setEditing(false);
  }

  async function handleUpload(e) {
    e.preventDefault();
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      await uploadDocument(id, file);
      setFile(null);
      e.target.reset();
      setPolls(0); // a new document: poll often again
      await loadDocuments();
    } catch (err) {
      setError(err);
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(doc) {
    if (!window.confirm(deleteDocumentQuestion(doc))) {
      return;
    }
    setError(null);
    try {
      await deleteDocument(doc.id);
      deleted.current.add(doc.id);
      setDocuments((docs) => docs.filter((d) => d.id !== doc.id));
    } catch (err) {
      setError(err);
    }
  }

  async function handleDeletePatient() {
    if (!window.confirm(deletePatientQuestion(patient, documents?.length ?? 0))) {
      return;
    }
    setError(null);
    try {
      await deletePatient(id);
      navigate("/patients", { replace: true });
    } catch (err) {
      setError(err);
    }
  }

  if (loading) {
    return <p className="text-sm text-slate-600">Loading patient...</p>;
  }
  if (loadError) {
    return (
      <div className="bg-white rounded-xl shadow p-6">
        <ApiErrorNotice error={loadError} backTo="/patients" />
      </div>
    );
  }

  return (
    <div className="bg-white rounded-xl shadow p-6">
      <Link to="/patients" className="text-sm text-slate-600 hover:underline">
        &larr; Patients
      </Link>

      {editing ? (
        <div className="my-4 border rounded-md p-4">
          <PatientForm initial={patient} submitLabel="Save" onSubmit={handleSave} onCancel={() => setEditing(false)} />
        </div>
      ) : (
        <div className="flex items-start justify-between my-4">
          <div>
            <h1 className="text-xl font-semibold">{patient.full_name}</h1>
            <p className="text-sm text-slate-600">
              {patient.mrn ? (
                <>
                  MRN <span className="font-mono">{patient.mrn}</span>
                </>
              ) : (
                "No MRN"
              )}
              {describePatient(patient) && <> · {describePatient(patient)}</>}
            </p>
          </div>
          <div className="flex items-center gap-4">
            {can(user, PERM.patientWrite) && (
              <button type="button" onClick={() => setEditing(true)} className="text-sm text-blue-600 hover:underline">
                Edit details
              </button>
            )}
            {can(user, PERM.patientDelete) && (
              <button type="button" onClick={handleDeletePatient} className="text-sm text-red-600 hover:underline">
                Delete patient
              </button>
            )}
          </div>
        </div>
      )}

      {duplicate && (
        <p role="status" className="mb-4 text-sm rounded-md bg-amber-50 border border-amber-200 text-amber-900 px-3 py-2">
          {duplicate}
        </p>
      )}
      <ApiErrorNotice error={error} />

      {can(user, PERM.documentUpload) && (
        <form onSubmit={handleUpload} className="mb-6 flex items-center gap-3">
          <input
            type="file"
            accept=".pdf,.jpg,.jpeg,.png"
            aria-label="Document to upload"
            onChange={(e) => setFile(e.target.files?.[0] || null)}
            className="block text-sm text-slate-700 file:mr-4 file:py-1.5 file:px-3 file:rounded file:border-0 file:text-sm file:font-medium file:bg-slate-100 file:text-slate-700 hover:file:bg-slate-200"
          />
          <button
            type="submit"
            disabled={uploading || !file}
            className="px-4 py-1.5 text-sm rounded-md bg-slate-900 text-white disabled:opacity-60"
          >
            {uploading ? "Uploading..." : "Upload"}
          </button>
        </form>
      )}

      <h2 className="text-sm font-semibold text-slate-700 mb-2">Documents</h2>
      <ApiErrorNotice error={listError} />
      {documents === null ? (
        !listError && <p className="text-sm text-slate-500">Loading documents...</p>
      ) : documents.length === 0 ? (
        <p className="text-sm text-slate-500">No documents for this patient yet.</p>
      ) : (
        <ul className="space-y-2">
          {documents.map((doc) => {
            const badge = STATUS_BADGES[doc.insight_status] || STATUS_BADGES.not_started;
            const mine = doc.uploaded_by === user.id;
            // Any clinician deletes any document (docs/adr/0010-staff-access-and-security.md).
            return (
              <li key={doc.id} className="flex items-center justify-between text-sm border rounded-md px-3 py-2">
                <div className="flex flex-col">
                  <span className="font-medium text-slate-800">{doc.original_name}</span>
                  <span className="text-xs text-slate-500">
                    {new Date(doc.uploaded_at).toLocaleString()}
                    {doc.uploaded_by_name && <> · uploaded by {mine ? "you" : doc.uploaded_by_name}</>}
                    {doc.duplicate_of && <> · same file as an earlier upload</>}
                  </span>
                </div>
                <div className="flex items-center gap-3">
                  <span className={`text-xs font-medium px-2 py-0.5 rounded ${badge.className}`}>{badge.label}</span>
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
            to={`/patients/${id}/summary`}
            className="block w-full text-center px-4 py-2 bg-indigo-600 text-white rounded-md font-medium hover:bg-indigo-700 transition-colors"
          >
            Patient summary
          </Link>
        </div>
      )}
    </div>
  );
}

export default PatientPage;
