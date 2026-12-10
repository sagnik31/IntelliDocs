# 0015. Patient records on the desktop: one list of every document, deleting hides, the MRN is optional, records can be exported

- **Status:** Accepted, 2026-11-30, by the owner. Built 2026-11-30 to 2026-12-01: the documents list `d1eab41`, soft delete of documents and patients `fb3b1af`, the optional MRN `b8b6813`, several uploads with progress and Try again `7d0ce00`, printing `5cb3820` and the export `0af01ad`. The print and save dialogs are not yet tried by hand. Amended 2026-12-07: a folder of invoices (a case of the finance pack, [0018](0018-domain-packs.md)) exports by the same rules, from the folder's page (`GET /cases/{id}/export`, audited `case_exported`). Superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) (2026-12-09): patient records and the MRN become entity folders and their details. Amended 2026-12-10: an export is of a folder (`GET /folders/{id}/export`, audited `folder_exported`) or of documents picked by hand (`POST /export`, audited `documents_exported`), each document with its decision trail; the patient and case exports are gone.

## Context

The desktop app ([0014](0014-desktop-release.md)) is for one person on one computer, who sees every patient and every document and holds every right. The app was shaped for a ward, and four things don't fit that person:

- Documents are reached only through their patient. There is no list of every document, and the only cross-patient list is the review queue.
- A document can be deleted (softly: hidden, with its rows and file kept, [0010](0010-staff-access-and-security.md)), but a patient can't. Removing one takes a purge at the database ([0008](0008-patient-data-protection.md)).
- Every patient needs an MRN, a hospital's number. Someone keeping their own or their family's records often has none, and would type a made-up one.
- Nothing takes a patient's records out of the app: a summary to take to a doctor, or the files to keep elsewhere.

## Decision

- **One list of every document.** A documents page lists every document the person may see, across patients, newest first, with its patient, status and date. It filters by patient, by status, and by "needs attention" ([0011](0011-clinician-review.md)). It shows patients' names without a search, so its audit row keeps their ids in `details.patient_ids`, as the review queue's does ([0010](0010-staff-access-and-security.md)). The patient pages stay as they are.
- **Deleting a patient hides them, as deleting a document does.** `DELETE /patients/{id}` (permission `patient.delete`, held by clinicians, scoped to the organisation in SQL) sets the patient's `deleted_at` and `deleted_by`, and soft-deletes each of their documents still shown with the same time and actor, in one transaction with its audit row (`patient_deleted`, with the count of documents). A deleted patient is gone from every list, search, page and tool answer, the MCP server's included, and a request for them answers 404 as another organisation's would. Their summary is cleared in the same transaction and never rebuilt: the worker's check for a summary left behind skips deleted patients. A job open for one of their documents stops: the worker checks that its document is still shown before each write, as it checks its lease, and ends without writing once it isn't. Until now only a job's start checked. Nothing is removed: the rows, the files and the audit trail stay, and the purge at the database still removes everything ([0008](0008-patient-data-protection.md)). There is no undelete in the app yet; nothing is lost, so one can be added.
- **The MRN is optional.** A patient needs a name; the MRN becomes optional, like the date of birth or age and the sex. An MRN that is given is still unique in the organisation, ignoring case and spaces, but only among patients not deleted, so a deleted patient's number can be given to a new record. Adding a patient with the same name and date of birth as one already there is warned about, not refused.
- **No check gets weaker without an MRN.** The patient-match check compares a printed hospital ID with the MRN, and without one it can't. So for a patient with no MRN, a document on which the only thing naming the patient is a hospital ID (no name or date of birth read) can't be tied to them: it goes to review as one on which nothing naming the patient was read (LC-22). The name, sex, age and date-of-birth comparisons are unchanged. The fault check gains the case.
- **Pages print with their citations.** The patient summary and each document page have a print layout, built by code like the page ([0007](0007-pages-built-by-code.md)): every value with the page and lines it was read from, a header with the app's version and the date printed, and each document's state in words (verified by a person, passed every check but read by no person, or awaiting review). The print dialog saves it as a PDF.
- **A patient's records can be exported.** **Export** on the patient page writes one zip file, saved where the person chooses, holding each document's original file, the summary and each document's page in their print layout as self-contained HTML, and each document's reviewed record as JSON with its citations. Deleted documents are left out. The export is audited (`patient_exported`, with counts and never names). The dialog says that the file holds the patient's data and that the app can't protect it once it is saved elsewhere. A folder of invoices exports the same way from its page (2026-12-07): the same zip, with `folder.json` in place of `patient.json`, audited as `case_exported`.
- **Several files at once.** The patient page takes several files in one go, by picking or by dragging them in. Each is its own upload, with its own checks, duplicate detection and job, so one bad file doesn't stop the others.

## Alternatives rejected

- **Hard-deleting a patient.** The API's database role can't hard-delete by design, the audit trail would point at nothing, and a mistaken delete couldn't be undone. The purge at the database stays for someone who needs the data gone.
- **Keeping deleted patients' MRNs reserved.** A record deleted by mistake and added again would be refused for its own number.
- **An MRN made up by the app.** A number that looks like a hospital's would be compared with real hospital IDs and could match one by chance.
- **Skipping the ID comparison without a fallback.** A document that names the patient only by another hospital's ID would pass as theirs.
- **A PDF library in the API or the AI service.** A new dependency, and a second renderer whose output could differ from the page the person checked. The print layout is the page; the print dialog makes the PDF.
- **Exporting deleted documents.** They were deleted so they would stop appearing; an export that brings them back would surprise.

## Consequences

- Deleting doesn't free disk space or remove the data: the rows and files stay until a purge at the database. The desktop documentation says so, and how to purge.
- Patient matching without an MRN rests on the name and date of birth; more documents go to review for patients without one, which is the safe direction.
- An export is patient data outside the app. The audit row records that it happened, not where the file went.
- The documents list and the deleted state add to every query that lists patients or documents, each scoped in SQL as before; tests check that no list, tool or summary shows a deleted patient.

## What would change it

People who need their data really gone from the app, which would mean a purge from the app and an amendment of [0008](0008-patient-data-protection.md); a need to restore what was deleted, which would add an undelete; patients identified by something other than name, date of birth and MRN (a national ID, say), which would need its own comparison.
