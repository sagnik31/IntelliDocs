// src/pages/PatientsPage.jsx
import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { createPatient, fetchPatients } from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import PatientForm from "../components/PatientForm.jsx";
import { describePatient } from "../patients.js";

// Waits this long after the last keystroke before searching.
const SEARCH_DELAY_MS = 250;

// The organisation's patients: search by name or MRN, open one, or add one.
function PatientsPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [patients, setPatients] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const data = await fetchPatients(query.trim());
        if (!cancelled) {
          setPatients(Array.isArray(data) ? data : []);
          setError(null);
        }
      } catch (err) {
        if (!cancelled) setError(err);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }, SEARCH_DELAY_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [query]);

  async function handleCreate(details) {
    const patient = await createPatient(details);
    navigate(`/patients/${patient.id}`, { state: { sameNameAndBirth: patient.same_name_and_birth || 0 } });
  }

  return (
    <div className="bg-surface rounded-lg border border-line shadow-card p-6">
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-xl font-semibold">Patients</h1>
        {can(user, PERM.patientWrite) && !adding && (
          <button
            type="button"
            onClick={() => setAdding(true)}
            className="px-4 py-1.5 text-sm rounded-md bg-primary text-on-primary"
          >
            New patient
          </button>
        )}
      </div>

      {adding && (
        <div className="mb-6 border rounded-md p-4">
          <h2 className="text-sm font-semibold text-fg mb-3">New patient</h2>
          <PatientForm submitLabel="Create patient" onSubmit={handleCreate} onCancel={() => setAdding(false)} />
        </div>
      )}

      <input
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="Search by name or MRN"
        aria-label="Search patients"
        maxLength={100}
        className="w-full border rounded-md px-3 py-2 text-sm mb-4 focus:outline-none focus:ring-2 focus:ring-focus"
      />

      <ApiErrorNotice error={error} />

      {loading ? (
        <p className="text-sm text-muted">Loading patients...</p>
      ) : patients.length === 0 ? (
        <p className="text-sm text-faint">
          {query.trim() ? "No patient matches this search." : "No patients yet."}
        </p>
      ) : (
        <ul className="divide-y border rounded-md">
          {patients.map((p) => (
            <li key={p.id}>
              <Link to={`/patients/${p.id}`} className="flex items-center justify-between px-3 py-2 text-sm hover:bg-subtle">
                <span className="font-medium text-fg">{p.full_name}</span>
                <span className="text-faint">
                  {p.attention > 0 && (
                    <span className="mr-2 rounded bg-warning-soft px-2 py-0.5 text-xs text-warning">
                      {p.attention} need{p.attention === 1 ? "s" : ""} attention
                    </span>
                  )}
                  {p.mrn && <span className="font-mono">{p.mrn}</span>}
                  {describePatient(p) && <>{p.mrn ? " · " : ""}{describePatient(p)}</>}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default PatientsPage;
