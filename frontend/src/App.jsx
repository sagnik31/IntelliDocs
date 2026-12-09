// src/App.jsx
import React from "react";
import { Link, Routes, Route, Navigate, useParams } from "react-router";
import LoginPage from "./pages/LoginPage.jsx";
import SetPasswordPage from "./pages/SetPasswordPage.jsx";
import AccountPage from "./pages/AccountPage.jsx";
import DocumentPage from "./pages/DocumentPage.jsx";
import NotFoundPage from "./pages/NotFoundPage.jsx";
import StaffPage from "./pages/StaffPage.jsx";
import AuditPage from "./pages/AuditPage.jsx";
import RunsPage from "./pages/RunsPage.jsx";
import RunPage from "./pages/RunPage.jsx";
import DocumentsPage from "./pages/DocumentsPage.jsx";
import FoldersPage from "./pages/FoldersPage.jsx";
import FolderPage from "./pages/FolderPage.jsx";
import SettingsPage from "./pages/SettingsPage.jsx";
import SpendPage from "./pages/SpendPage.jsx";
import DesktopNotice from "./components/DesktopNotice.jsx";
import RequireAuth from "./auth/RequireAuth.jsx";
import IdleWarning from "./components/IdleWarning.jsx";
import { useAuth } from "./auth/context.js";
import { PERM, homePath, multiUserScreensShown } from "./auth/permissions.js";
import AppShell from "./shell/AppShell.jsx";
import Button from "./ui/Button.jsx";
import { Card, Notice, PageHeader } from "./ui/Card.jsx";

// "/" goes to the start page for the user's roles.
function Home() {
  const { user } = useAuth();
  return <Navigate to={homePath(user)} replace />;
}

// A link to a patient of the old kind: patients are folders now, and the
// old records stay where they were until the database is reset. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
// A folder's summary is a tab of its page.
function FolderSummaryLink() {
  const { id } = useParams();
  return <Navigate to={`/folders/${encodeURIComponent(id)}?tab=summary`} replace />;
}

// A document's page moved from /insights/:id; its links (and their
// ?page=&lines= or ?review=1) still open it.
function OldDocumentLink() {
  const { id } = useParams();
  return <Navigate to={`/documents/${encodeURIComponent(id)}${window.location.search}`} replace />;
}

function OldPatientNotice() {
  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Patients are folders now" />
      <Notice title="This patient is of the old kind">
        Its records stay where they were until the database is reset. Patients filed from new uploads are on the{" "}
        <Link to="/folders" className="text-link underline">
          Folders
        </Link>{" "}
        page.
      </Notice>
    </div>
  );
}

function AppRoutes() {
  const { desktop } = useAuth();
  return (
    <Routes>
      <Route path="/" element={<RequireAuth><Home /></RequireAuth>} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/set-password" element={<SetPasswordPage />} />
      {multiUserScreensShown(desktop) && (
        <Route path="/account" element={<RequireAuth><AccountPage /></RequireAuth>} />
      )}
      <Route path="/patients" element={<Navigate to="/folders" replace />} />
      <Route path="/patients/:id" element={<RequireAuth perm={PERM.folderRead}><OldPatientNotice /></RequireAuth>} />
      <Route path="/patients/:id/summary" element={<RequireAuth perm={PERM.folderRead}><OldPatientNotice /></RequireAuth>} />
      <Route path="/folders" element={<RequireAuth perm={PERM.folderRead}><FoldersPage /></RequireAuth>} />
      <Route path="/folders/:id" element={<RequireAuth perm={PERM.folderRead}><FolderPage /></RequireAuth>} />
      <Route path="/folders/:id/summary" element={<RequireAuth perm={PERM.folderRead}><FolderSummaryLink /></RequireAuth>} />
      <Route path="/spend" element={<RequireAuth perm={PERM.summaryRead}><SpendPage /></RequireAuth>} />
      <Route path="/insights/:id" element={<OldDocumentLink />} />
      <Route path="/documents" element={<RequireAuth perm={PERM.documentRead}><DocumentsPage /></RequireAuth>} />
      <Route path="/documents/:id" element={<RequireAuth perm={PERM.documentRead}><DocumentPage /></RequireAuth>} />
      {/* The review queue became the documents list's "needs attention" filter. */}
      <Route path="/review" element={<Navigate to="/documents?attention=1" replace />} />
      {!desktop && (
        <Route path="/admin/staff" element={<RequireAuth perm={PERM.staffManage}><StaffPage /></RequireAuth>} />
      )}
      <Route path="/settings" element={<RequireAuth><SettingsPage /></RequireAuth>} />
      <Route path="/about" element={<Navigate to="/settings" replace />} />
      <Route path="/admin/audit" element={<RequireAuth perm={PERM.auditRead}><AuditPage /></RequireAuth>} />
      <Route path="/admin/runs" element={<RequireAuth perm={PERM.runsRead}><RunsPage /></RequireAuth>} />
      <Route path="/admin/runs/:id" element={<RequireAuth perm={PERM.runsRead}><RunPage /></RequireAuth>} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}

// Shown in place of every page from the moment a logout is sent until the
// API has ended the session.
function Leaving() {
  const { status, logout } = useAuth();
  if (status === "leaving") return <p className="text-sm text-muted">Logging out...</p>;
  return (
    <Card className="max-w-md text-sm" role="alert">
      <h1 className="text-xl font-semibold mb-2">You are not logged out</h1>
      <p className="text-danger mb-4">
        The server could not be told to end your session, so it may still be open: anyone who reloads this page could
        use it. Try again before leaving this computer.
      </p>
      <Button variant="primary" onClick={logout}>
        Log out again
      </Button>
    </Card>
  );
}

function App() {
  const { status, desktop } = useAuth();
  const leaving = status === "leaving" || status === "leave_failed";
  return (
    <AppShell>
      {multiUserScreensShown(desktop) && <IdleWarning />}
      {desktop && status === "in" && <DesktopNotice />}
      {leaving ? <Leaving /> : <AppRoutes />}
    </AppShell>
  );
}

export default App;
