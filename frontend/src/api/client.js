// src/api/client.js
//
// Every call goes through apiRequest. The session lives in an HttpOnly
// cookie that this code never sees; the browser sends it. In development,
// Vite serves the app and proxies /api to the Go server, so the cookie is
// first-party (see vite.config.js).

import {
  ApiError,
  ReviewFindings,
  apiRequest as requestAt,
  findingsOf,
  isTransient,
  onSessionExpiry,
  onUnauthorized,
  pollDelay,
} from "./request.js";

export { ApiError, ReviewFindings, isTransient, onSessionExpiry, onUnauthorized, pollDelay };

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api";

const apiRequest = (path, options) => requestAt(API_BASE_URL, path, options);

// ---------- Auth API ----------

// The logged-in account, or null when there is no live session.
// `{ background: true }` for a check the app makes on its own.
export async function fetchMe({ background = false } = {}) {
  try {
    return await apiRequest("/auth/me", { signalUnauthorized: false, background });
  } catch (err) {
    if (err.status === 401) return null;
    throw err;
  }
}

// A failed login is a 401 too, but not a lost session: no event.
export async function login(email, password) {
  try {
    return await apiRequest("/auth/login", {
      method: "POST",
      json: { email, password },
      signalUnauthorized: false,
    });
  } catch (err) {
    // Show the server's message without the "Unauthorized:" prefix.
    if (err.status === 401) throw new ApiError(401, err.message.replace(/^Unauthorized: /, ""));
    throw err;
  }
}

// "desktop" in the desktop build, which signs its one owner in with a
// launch token instead of a password; "standard" otherwise. Asked before
// anyone is signed in.
export async function fetchMode() {
  const out = await apiRequest("/auth/mode", { signalUnauthorized: false });
  return out?.mode === "desktop" ? "desktop" : "standard";
}

// Swaps the launcher's single-use token for a session.
export async function desktopLaunch(token) {
  try {
    return await apiRequest("/auth/desktop-launch", {
      method: "POST",
      json: { token },
      signalUnauthorized: false,
    });
  } catch (err) {
    if (err.status === 401) throw new ApiError(401, err.message.replace(/^Unauthorized: /, ""));
    throw err;
  }
}

// { environment, desktop, version?, data_folder? }
export function fetchEnvironment() {
  return apiRequest("/environment");
}

// { ollama_reachable, models: [{ role, name, installed, digest,
// evaluated_digest, evaluated_build }] }
export function fetchModels() {
  return apiRequest("/models");
}

export function logout() {
  return apiRequest("/auth/logout", { method: "POST", signalUnauthorized: false });
}

export function changePassword(currentPassword, newPassword) {
  return apiRequest("/auth/password", {
    method: "POST",
    json: { current_password: currentPassword, new_password: newPassword },
  });
}

// Whose account a setup or reset link is for.
export function fetchSetupInfo(token) {
  return apiRequest("/auth/setup/info", {
    method: "POST",
    json: { token },
    signalUnauthorized: false,
  });
}

export function setPasswordWithLink(token, password) {
  return apiRequest("/auth/setup", {
    method: "POST",
    json: { token, password },
    signalUnauthorized: false,
  });
}

// Your own sessions: [{id, current, created_at, last_seen_at, expires_at, ip, user_agent}]
export function fetchSessions() {
  return apiRequest("/auth/sessions");
}

// Ends every session of yours except this one.
export function endOtherSessions() {
  return apiRequest("/auth/sessions", { method: "DELETE" });
}

export function endSession(id) {
  return apiRequest(`/auth/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
}

// ---------- Staff API (admins) ----------

export function fetchStaff() {
  return apiRequest("/admin/users");
}

// Returns { user, link: { purpose, url, expires_at } }.
export function createStaff({ email, fullName, registrationNo, roles }) {
  return apiRequest("/admin/users", {
    method: "POST",
    json: { email, full_name: fullName, registration_no: registrationNo, roles },
  });
}

// changes: any of { roles, status: "active" | "disabled", full_name, registration_no }
export function updateStaff(id, changes) {
  return apiRequest(`/admin/users/${encodeURIComponent(id)}`, { method: "PATCH", json: changes });
}

// A new setup link (invited account) or reset link (active account).
export function issueStaffLink(id) {
  return apiRequest(`/admin/users/${encodeURIComponent(id)}/reset-link`, { method: "POST" });
}

// The organisation's audit log, newest first: { events, next_before }.
// filters: any of { actor, patient, from, to, before }; from is a time and to
// the time after the last one wanted (see localDays in audit.js).
export function fetchAuditEvents(filters = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      params.set(key, String(value).trim());
    }
  }
  const query = params.toString();
  return apiRequest(`/admin/audit${query ? `?${query}` : ""}`);
}

// The organisation's pipeline runs, newest first, with no content:
// { runs, next_before, next_before_run }. For older runs pass the cursor
// { before: next_before, beforeRun: next_before_run }: both, so runs that
// started at the same moment are not skipped.
export function fetchRuns(cursor) {
  const params = new URLSearchParams();
  if (cursor?.before) {
    params.set("before", cursor.before);
    if (cursor.beforeRun) params.set("before_run", cursor.beforeRun);
  }
  const query = params.toString();
  return apiRequest(`/admin/runs${query ? `?${query}` : ""}`);
}

// One of the organisation's runs and how each step went: { run, steps }.
export function fetchRun(id) {
  return apiRequest(`/admin/runs/${encodeURIComponent(id)}`);
}

// ---------- Patients API ----------
//
// Patients are records, not accounts. Every clinician of the organisation
// sees every patient of it; another organisation's patient answers 404.

const enc = encodeURIComponent;

// q matches part of the name or the start of the MRN; "" lists everyone.
export function fetchPatients(q = "") {
  return apiRequest(q ? `/patients?q=${enc(q)}` : "/patients");
}

// details: { mrn, full_name, date_of_birth?, age_years?, sex? }
export function createPatient(details) {
  return apiRequest("/patients", { method: "POST", json: details });
}

export function fetchPatient(id) {
  return apiRequest(`/patients/${enc(id)}`);
}

// changes: any of the details; null clears date_of_birth, age_years or sex.
export function updatePatient(id, changes) {
  return apiRequest(`/patients/${enc(id)}`, { method: "PATCH", json: changes });
}

// Delete a patient softly, with their documents (404 once deleted).
export function deletePatient(id) {
  return apiRequest(`/patients/${enc(id)}`, { method: "DELETE" });
}

// `{ background: true }` for a poll the page makes on its own.
export function fetchPatientDocuments(patientId, { background = false } = {}) {
  return apiRequest(`/patients/${enc(patientId)}/documents`, { background });
}

export function uploadDocument(patientId, file) {
  const formData = new FormData();
  formData.append("file", file);
  return apiRequest(`/patients/${enc(patientId)}/documents`, { method: "POST", body: formData });
}

// A file uploaded to the organisation, with no patient or case: its run
// routes and files it. `forFolder` is the patient folder it is uploaded
// for, or "" (docs/adr/0019-intellidocs-routing-filing-and-folders.md).
export function uploadToOrganisation(file, forFolder = "") {
  const formData = new FormData();
  if (forFolder) formData.append("for_folder", forFolder);
  formData.append("file", file);
  return apiRequest("/documents", { method: "POST", body: formData });
}

// The organisation's spend, totalled by month, vendor or tax head, from
// and to an invoice date (YYYY-MM-DD, either may be ""). See
// docs/finance.md#spend.
export function fetchSpend({ group = "month", from = "", to = "" } = {}) {
  const q = new URLSearchParams({ group });
  if (from) q.set("from", from);
  if (to) q.set("to", to);
  return apiRequest(`/spend?${q}`);
}

// The organisation's app-made folders, by kind and domain ("" for any).
export function fetchFolders({ kind = "", domain = "" } = {}) {
  const q = new URLSearchParams();
  if (kind) q.set("kind", kind);
  if (domain) q.set("domain", domain);
  const s = q.toString();
  return apiRequest(`/folders${s ? `?${s}` : ""}`);
}

// One folder with its details and the names it files by.
export function fetchFolder(id) {
  return apiRequest(`/folders/${enc(id)}`);
}

// A custom folder ({ name }) or a patient's or vendor's ({ domain, name,
// details }).
export function createFolder(folder) {
  return apiRequest("/folders", { method: "POST", json: folder });
}

// { name } or { details }, one at a time.
export function updateFolder(id, change) {
  return apiRequest(`/folders/${enc(id)}`, { method: "PATCH", json: change });
}

export function deleteFolder(id) {
  return apiRequest(`/folders/${enc(id)}`, { method: "DELETE" });
}

export function addFolderName(id, name) {
  return apiRequest(`/folders/${enc(id)}/names`, { method: "POST", json: { name } });
}

export function removeFolderName(id, key) {
  return apiRequest(`/folders/${enc(id)}/names/${enc(key)}`, { method: "DELETE" });
}

export function labelDocuments(folderId, documentIds) {
  return apiRequest(`/folders/${enc(folderId)}/documents`, { method: "POST", json: { document_ids: documentIds } });
}

export function unlabelDocument(folderId, documentId) {
  return apiRequest(`/folders/${enc(folderId)}/documents/${enc(documentId)}`, { method: "DELETE" });
}

export function mergeFolder(id, into) {
  return apiRequest(`/folders/${enc(id)}/merge`, { method: "POST", json: { into } });
}

// { name, document_ids, keys }: a new folder with those documents and names.
export function splitFolder(id, split) {
  return apiRequest(`/folders/${enc(id)}/split`, { method: "POST", json: split });
}

// A person puts a document into a patient's or vendor's folder.
export function moveDocument(documentId, folderId) {
  return apiRequest(`/documents/${enc(documentId)}/move`, { method: "POST", json: { folder_id: folderId } });
}

// A document's decision trail, oldest first: { decisions: [...] }.
export function fetchDecisions(documentId) {
  return apiRequest(`/documents/${enc(documentId)}/decisions`);
}

// Confirm the domain the embedding model chose.
export function confirmDomain(documentId) {
  return apiRequest(`/documents/${enc(documentId)}/domain`, { method: "POST", json: { action: "confirm" } });
}

// Choose a document's domain (medical, finance or other); it runs again.
export function chooseDomain(documentId, domain) {
  return apiRequest(`/documents/${enc(documentId)}/domain`, { method: "POST", json: { action: "choose", domain } });
}

// Cases of the domain packs other than the medical one: a folder of
// invoices is a case of the "finance" domain (docs/adr/0018-domain-packs.md).
export function fetchCases(domain) {
  return apiRequest(`/cases?domain=${enc(domain)}`);
}

export function createCase(domain, name) {
  return apiRequest("/cases", { method: "POST", json: { domain, name } });
}

export function fetchCase(id) {
  return apiRequest(`/cases/${enc(id)}`);
}

// Delete a case softly, with its documents (404 once deleted).
export function deleteCase(id) {
  return apiRequest(`/cases/${enc(id)}`, { method: "DELETE" });
}

// `{ background: true }` for a poll the page makes on its own.
export function fetchCaseDocuments(caseId, { background = false } = {}) {
  return apiRequest(`/cases/${enc(caseId)}/documents`, { background });
}

export function uploadCaseDocument(caseId, file) {
  const formData = new FormData();
  formData.append("file", file);
  return apiRequest(`/cases/${enc(caseId)}/documents`, { method: "POST", body: formData });
}

// A patient's or vendor's folder summary: {status, insights_html,
// error_message, updated_at}. `{ background: true }` for a poll the page
// makes on its own. Each read is audited. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
export function fetchFolderSummary(folderId, { background = false } = {}) {
  return apiRequest(`/folders/${enc(folderId)}/summary`, { background });
}

// Start (re)building the folder's summary in the background; poll
// fetchFolderSummary for the result.
export function triggerFolderSummary(folderId) {
  return apiRequest(`/folders/${enc(folderId)}/summary`, { method: "POST" });
}

// The folder's summary in print layout, as {html}. Audited.
export function fetchFolderSummaryPrint(folderId) {
  return apiRequest(`/folders/${enc(folderId)}/summary/print`);
}

// ---------- Questions about a patient's records (the chat) ----------
// See docs/adr/0017-questions-on-a-patients-records.md.

// What a conversation is about: { patientId }, { caseId } for a folder of
// invoices of the old kind (docs/adr/0018-domain-packs.md), { folderId }
// for a folder, or { documentIds } for documents picked by hand
// (docs/adr/0019-intellidocs-routing-filing-and-folders.md).
function chatOwnerPath(owner) {
  if (owner.documentIds) return "/chats";
  if (owner.folderId) return `/folders/${enc(owner.folderId)}/chats`;
  return owner.caseId ? `/cases/${enc(owner.caseId)}/chat` : `/patients/${enc(owner.patientId)}/chat`;
}

// Ask a question: a new conversation, or the next question of one. A
// selection's first question carries the picked documents; its next ones
// only the conversation.
// { question, document_id?, conversation_id? } -> { conversation_id, turn_id }
export function askChat(owner, { question, documentId, conversationId } = {}) {
  const json = { question };
  if (documentId) json.document_id = documentId;
  if (conversationId) json.conversation_id = conversationId;
  else if (owner.documentIds) json.document_ids = owner.documentIds;
  return apiRequest(chatOwnerPath(owner), { method: "POST", json });
}

// The account's own conversations about a patient or folder: dates and
// counts only.
export function fetchChats(owner) {
  return apiRequest(chatOwnerPath(owner));
}

// A conversation with its questions and answers (audited).
export function fetchChat(id) {
  return apiRequest(`/chat/${enc(id)}`);
}

// Poll a question: its status and progress line, then its outcome.
export function pollChatTurn(conversationId, turnId) {
  return apiRequest(`/chat/${enc(conversationId)}/turns/${enc(turnId)}`, { background: true });
}

export function cancelChatTurn(conversationId, turnId) {
  return apiRequest(`/chat/${enc(conversationId)}/turns/${enc(turnId)}/cancel`, {
    method: "POST",
  });
}

// Deleting is soft: the conversation is hidden from the list.
export function deleteChat(id) {
  return apiRequest(`/chat/${enc(id)}`, { method: "DELETE" });
}

// ---------- Documents API ----------

// One document: { id, patient_id, uploaded_by, uploaded_by_name, original_name, ... }
export function fetchDocument(id) {
  return apiRequest(`/documents/${enc(id)}`);
}

// Only the clinician who uploaded a document may delete it (403 otherwise).
// Deleting is soft: the document disappears from every page and summary.
export function deleteDocument(id) {
  return apiRequest(`/documents/${enc(id)}`, { method: "DELETE" });
}

// The document's structured record: { document_id, status, record,
// reviewed, citations, ... }. record holds every value as the model read
// it, what code derived from it, and the page transcriptions each value's
// citation points into; reviewed is the same record with the clinicians'
// corrections applied and their derived values computed again (by the AI
// service, never here). 404 until the pipeline has stored one; 503 when
// the reviewed view can't be computed. See docs/adr/0011-clinician-review.md.
export function fetchDocumentRecord(id) {
  return apiRequest(`/documents/${enc(id)}/record?view=reviewed`);
}

// `{ background: true }` for a poll the page makes on its own.
export function getInsight(documentId, { background = false } = {}) {
  return apiRequest(`/documents/${enc(documentId)}/insight`, { background });
}

// Ask the backend to start insight generation (it checks the organisation
// and forwards to the AI service). Fire-and-forget: poll getInsight for the result.
export function triggerInsightGeneration(documentId) {
  return apiRequest(`/documents/${enc(documentId)}/insight`, { method: "POST" });
}

// Process the document again from the start, as a new run (for when the
// pipeline has changed). Poll its insight afterwards.
export function reprocessDocument(documentId) {
  return apiRequest(`/documents/${enc(documentId)}/reprocess`, { method: "POST" });
}

// How the document's latest run went, step by step: { document_id, run }
// (run is null before any run).
export function fetchProcessing(documentId) {
  return apiRequest(`/documents/${encodeURIComponent(documentId)}/processing`);
}

// The document's full trace: { document_id, runs, run, steps, prompts }, for
// the latest run or the one runId names. Each call is audited as a read of
// patient data. See docs/adr/0006-durable-traceable-runs.md.
// A document's page in its print layout, as {html}, with every value's
// page and lines. Each read is
// audited. See docs/adr/0015-patient-records-on-the-desktop.md.
export function fetchDocumentPrint(documentId) {
  return apiRequest(`/documents/${enc(documentId)}/print`);
}

// A folder's documents as a zip, as {blob, name}: originals, pages in
// print layout, reviewed records and decision trails, and a patient's or
// vendor's details and summary. Audited. See
// docs/adr/0015-patient-records-on-the-desktop.md.
export function fetchFolderExport(folderId) {
  return apiRequest(`/folders/${enc(folderId)}/export`, { file: true });
}

// Picked documents as a zip, as {blob, name}, by fetchFolderExport's
// layout without the folder's details. Audited.
export function fetchSelectionExport(documentIds) {
  return apiRequest("/export", { method: "POST", json: { document_ids: documentIds }, file: true });
}

// Replay a step of the document's trace (the AI service runs it in the
// worker's turn); poll fetchReplay for its state and, once done, the
// comparison. See docs/adr/0006-durable-traceable-runs.md.
export function startReplay(documentId, stepId) {
  return apiRequest(`/documents/${enc(documentId)}/trace/replay`, {
    method: "POST",
    json: { step_id: stepId },
  });
}

// `{ background: true }` for the page's own polls.
export function fetchReplay(documentId, stepId, { background = false } = {}) {
  return apiRequest(`/documents/${enc(documentId)}/trace/replay?step=${enc(stepId)}`, { background });
}

export function fetchTrace(documentId, runId) {
  const q = runId ? `?run=${enc(runId)}` : "";
  return apiRequest(`/documents/${enc(documentId)}/trace${q}`);
}

// ---------- Clinician review API ----------

// The organisation's documents waiting for review, longest waiting first:
// { documents: [{ document_id, patient_id, patient_name, patient_mrn,
// original_name, document_type, document_date, queued_at, flagged, reason }] }.
// Every document of the organisation, newest first; search is the
// filter's search string from record/documents.js.
// `{ background: true }` for a poll the page makes on its own.
export function fetchDocuments(search = "", { background = false } = {}) {
  return apiRequest(`/documents${search}`, { background });
}

// Finish the audit of a document that passed its checks and was sampled
// for one; it leaves the queue, verified. 409 when it is not waiting for an
// audit.
export function completeAudit(documentId) {
  return apiRequest(`/documents/${enc(documentId)}/audit-complete`, { method: "POST" });
}

// Sign off a document that passed every check, or whose flagged values are
// all reviewed: it becomes verified.
// recordUpdatedAt is the record's updated_at as the page showing it loaded
// it. 409 when the record changed since, when the document is not waiting
// for a sign-off, or is an audit sample (finish the audit instead). See docs/adr/0013-model-choice-after-the-first-live-evals.md.
export function signOffDocument(documentId, { recordUpdatedAt }) {
  return apiRequest(`/documents/${enc(documentId)}/sign-off`, {
    method: "POST",
    json: { record_updated_at: recordUpdatedAt },
  });
}

// Confirm an item's reading ({ action: "confirm", item_id }) or correct one
// field ({ action: "correct", item_id, field, value, note }). recordUpdatedAt
// is the record's updated_at as loaded; a record changed since answers 409.
// When a corrected value fails a check, nothing is saved and this throws a
// ReviewFindings with what the checks found; send it again with
// acceptFindings to keep the value. The answer is { document_id, status,
// record_updated_at, flagged, findings }. See docs/adr/0011-clinician-review.md.
export async function reviewDocument(documentId, review, { recordUpdatedAt, acceptFindings = false }) {
  try {
    return await apiRequest(`/documents/${enc(documentId)}/review`, {
      method: "POST",
      json: { ...review, record_updated_at: recordUpdatedAt, accept_findings: acceptFindings },
    });
  } catch (err) {
    const findings = err instanceof ApiError && err.status === 422 ? findingsOf(err.message) : null;
    if (findings) throw new ReviewFindings(findings);
    throw err;
  }
}
