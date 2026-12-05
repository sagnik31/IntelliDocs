// src/pages/FoldersPage.jsx
import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { createCase, fetchCases } from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import { INVOICES, MAX_CASE_NAME, checkCaseName, folderCounts } from "../record/cases.js";

// The organisation's folders of invoices and receipts: open one, or add
// one. A folder is a case of the invoice pack (docs/adr/0018-domain-packs.md).
function FoldersPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [folders, setFolders] = useState(null); // null: not loaded yet
  const [error, setError] = useState(null);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [nameError, setNameError] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchCases(INVOICES)
      .then((data) => !cancelled && setFolders(Array.isArray(data) ? data : []))
      .catch((err) => !cancelled && setError(err));
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleCreate(e) {
    e.preventDefault();
    const checked = checkCaseName(name);
    setNameError(checked.error);
    if (checked.error) return;
    setSaving(true);
    setError(null);
    try {
      const folder = await createCase(INVOICES, checked.name);
      navigate(`/folders/${folder.id}`);
    } catch (err) {
      setError(err);
      setSaving(false);
    }
  }

  return (
    <div className="bg-white rounded-xl shadow p-6">
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-xl font-semibold">Invoice folders</h1>
        {can(user, PERM.caseWrite) && !adding && (
          <button
            type="button"
            onClick={() => setAdding(true)}
            className="px-4 py-1.5 text-sm rounded-md bg-slate-900 text-white"
          >
            New folder
          </button>
        )}
      </div>
      <p className="text-sm text-slate-600 mb-4">
        GST invoices and receipts, read and checked: every amount is worked out again by code, and anything
        that doesn&apos;t add up goes to a person.
      </p>

      {adding && (
        <form onSubmit={handleCreate} className="mb-6 border rounded-md p-4 flex flex-wrap items-start gap-3">
          <label className="flex-1 min-w-[12rem] text-sm">
            <span className="block text-slate-700 mb-1">Folder name</span>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={MAX_CASE_NAME * 2}
              aria-invalid={nameError !== ""}
              className="w-full border rounded-md px-3 py-1.5 text-sm"
              autoFocus
            />
            {nameError && <span className="block mt-1 text-xs text-red-700">{nameError}</span>}
          </label>
          <div className="flex gap-2 pt-6">
            <button
              type="submit"
              disabled={saving}
              className="px-4 py-1.5 text-sm rounded-md bg-slate-900 text-white disabled:opacity-60"
            >
              Create folder
            </button>
            <button
              type="button"
              onClick={() => {
                setAdding(false);
                setName("");
                setNameError("");
              }}
              className="px-4 py-1.5 text-sm rounded-md border"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      <ApiErrorNotice error={error} />

      {folders === null ? (
        !error && <p className="text-sm text-slate-600">Loading folders...</p>
      ) : folders.length === 0 ? (
        <p className="text-sm text-slate-500">No folders yet.</p>
      ) : (
        <ul className="divide-y border rounded-md">
          {folders.map((f) => (
            <li key={f.id}>
              <Link to={`/folders/${f.id}`} className="flex items-center justify-between px-3 py-2 text-sm hover:bg-slate-50">
                <span className="font-medium text-slate-800">{f.name}</span>
                <span className={f.attention > 0 ? "text-amber-800" : "text-slate-500"}>{folderCounts(f)}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default FoldersPage;
