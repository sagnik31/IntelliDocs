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
  reprocessDocument,
  updatePatient,
} from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import ChatPanel from "../components/ChatPanel.jsx";
import ExportButton from "../components/ExportButton.jsx";
import PatientForm from "../components/PatientForm.jsx";
import {
  changedDetails,
  deleteDocumentQuestion,
  deletePatientQuestion,
  describePatient,
  duplicateWarning,
} from "../patients.js";
import { statusLabel } from "../record/review.js";
import { progressLine } from "../record/uploads.js";

const BADGE_CLASSES = {
  not_started: "bg-sunken text-muted",
  processing: "bg-warning-soft text-warning",
  checks_passed: "bg-info-soft text-info",
  verified: "bg-success-soft text-success",
  needs_review: "bg-warning-soft text-warning",
  failed: "bg-danger-soft text-danger",
};
const STATUS_BADGES = Object.fromEntries(
  Object.entries(BADGE_CLASSES).map(([k, className]) => [k, { label: statusLabel(k), className }])
);

// Processing starts at upload, so a new document may briefly have no job yet.
const isPending = (doc) =>
  doc.insight_status === "processing" || doc.insight_status === "not_started";

// One patient: details (editable), documents (upload several at once or
// by dropping them, follow each one's progress, try a failed one again,
// open, delete), and the way to the patient summary.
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

  // Try again: the existing reprocess, a new run from the start.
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
    return <p className="text-sm text-muted">Loading patient...</p>;
  }
  if (loadError) {
    return (
      <div className="bg-surface rounded-lg border border-line shadow-card p-6">
        <ApiErrorNotice error={loadError} backTo="/patients" />
      </div>
    );
  }

  return (
    <div className="bg-surface rounded-lg border border-line shadow-card p-6">
      <Link to="/patients" className="text-sm text-muted hover:underline">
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
            <p className="text-sm text-muted">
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
              <button type="button" onClick={() => setEditing(true)} className="text-sm text-link hover:underline">
                Edit details
              </button>
            )}
            {can(user, PERM.documentRead) && <ExportButton owner={{ patientId: id }} />}
            {can(user, PERM.patientDelete) && (
              <button type="button" onClick={handleDeletePatient} className="text-sm text-danger hover:underline">
                Delete patient
              </button>
            )}
          </div>
        </div>
      )}

      {duplicate && (
        <p role="status" className="mb-4 text-sm rounded-md bg-warning-soft border border-warning-line text-warning px-3 py-2">
          {duplicate}
        </p>
      )}
      <ApiErrorNotice error={error} />

      <p className="mb-4 text-xs text-muted">
        New documents are uploaded with the Upload button at the top, and filed by the name printed on them.
      </p>

      <h2 className="text-sm font-semibold text-fg mb-2">Documents</h2>
      <ApiErrorNotice error={listError} />
      {documents === null ? (
        !listError && <p className="text-sm text-faint">Loading documents...</p>
      ) : documents.length === 0 ? (
        <p className="text-sm text-faint">No documents for this patient yet.</p>
      ) : (
        <ul className="space-y-2">
          {documents.map((doc) => {
            const badge = STATUS_BADGES[doc.insight_status] || STATUS_BADGES.not_started;
            const mine = doc.uploaded_by === user.id;
            // Any clinician deletes any document (docs/adr/0010-staff-access-and-security.md).
            return (
              <li key={doc.id} className="flex items-center justify-between text-sm border rounded-md px-3 py-2">
                <div className="flex flex-col">
                  <span className="font-medium text-fg">{doc.original_name}</span>
                  <span className="text-xs text-faint">
                    {new Date(doc.uploaded_at).toLocaleString()}
                    {doc.uploaded_by_name && <> · uploaded by {mine ? "you" : doc.uploaded_by_name}</>}
                    {doc.duplicate_of && <> · same file as an earlier upload</>}
                  </span>
                  {progressLine(doc) && <span className="text-xs text-warning">{progressLine(doc)}...</span>}
                </div>
                <div className="flex items-center gap-3">
                  <span className={`text-xs font-medium px-2 py-0.5 rounded ${badge.className}`}>{badge.label}</span>
                  {doc.insight_status === "failed" && can(user, PERM.documentReprocess) && (
                    <button onClick={() => handleTryAgain(doc)} className="text-link hover:underline text-xs font-medium">
                      Try again
                    </button>
                  )}
                  <Link to={`/insights/${doc.id}`} className="text-link hover:underline text-xs font-medium">
                    Open
                  </Link>
                  {can(user, PERM.documentDelete) && (
                    <button onClick={() => handleDelete(doc)} className="text-danger hover:underline text-xs font-medium">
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
            className="block w-full text-center px-4 py-2 bg-primary text-on-primary rounded-md font-medium hover:bg-primary-hover transition-colors"
          >
            Patient summary
          </Link>
        </div>
      )}

      {patient && can(user, PERM.documentRead) && <ChatPanel owner={{ patientId: id }} />}
    </div>
  );
}

export default PatientPage;
