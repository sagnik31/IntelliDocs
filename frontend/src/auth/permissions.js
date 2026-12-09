// src/auth/permissions.js
//
// The permissions the API grants (backend/internal/authz). The frontend
// uses them only to show or hide pages and buttons; the API enforces them.

export const PERM = {
  patientRead: "patient.read",
  patientWrite: "patient.write",
  patientDelete: "patient.delete",
  caseRead: "case.read",
  caseWrite: "case.write",
  caseDelete: "case.delete",
  folderRead: "folder.read",
  folderWrite: "folder.write",
  folderDelete: "folder.delete",
  documentRead: "document.read",
  documentDelete: "document.delete",
  documentUpload: "document.upload",
  documentReprocess: "document.reprocess",
  reviewWrite: "review.write",
  summaryRead: "summary.read",
  summaryGenerate: "summary.generate",
  staffManage: "staff.manage",
  auditRead: "audit.read",
  runsRead: "runs.read",
};

export function can(user, perm) {
  return Boolean(user?.permissions?.includes(perm));
}

// The Staff page invites people with setup links, which the desktop app,
// with its one owner, doesn't have.
export function staffPageShown(user, desktop) {
  return !desktop && can(user, PERM.staffManage);
}

// Where a logged-in user starts: clinicians at the patient list, admins at
// the staff page.
export function homePath(user) {
  if (can(user, PERM.documentRead)) return "/documents";
  if (can(user, PERM.staffManage)) return "/admin/staff";
  return "/account";
}

// The multi-user screens: the account page (password, sessions), Log out
// and the idle warning. They stay in the code and work outside desktop
// mode; the desktop app, one person on one computer signed in by its
// launcher, hides them. See docs/adr/0014-desktop-release.md.
export function multiUserScreensShown(desktop) {
  return !desktop;
}
