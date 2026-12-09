package httpapi

import (
	"log"
	"net/http"
	"strings"
	"time"

	"github.com/jackc/pgx/v5/pgtype"

	"backend/internal/db"
)

const actAllDocumentsListed = "documents_listed"

// documentStatuses are the statuses the list filters by.
var documentStatuses = map[string]bool{
	"not_started": true, "processing": true, "checks_passed": true,
	"verified": true, "needs_review": true, "failed": true,
}

// ----- GET /documents[?patient=|case=|folder=][&domain=][&status=][&needs=][&q=][&attention=1|audit=1][&before=&before_id=] -----

type documentsPage struct {
	Documents []db.DocumentEntry `json:"documents"`
	// When the page is full, pass as ?before= and ?before_id= for the
	// next: the last document's upload time and id, so documents uploaded
	// at the same moment aren't skipped. Null on the last page.
	NextBefore   *time.Time `json:"next_before"`
	NextBeforeID *string    `json:"next_before_id"`
	// How many of the organisation's documents wait for each thing a
	// person does (confirm a domain, choose one, review), whatever the
	// filters; the list's "Needs you" tab shows them.
	Needs db.NeedsCounts `json:"needs"`
}

// needsValues are the needs filter's values.
var needsValues = map[string]bool{db.NeedsConfirm: true, db.NeedsChoose: true, db.NeedsReview: true}

// maxQuery caps the file-name search.
const maxQuery = 200

// handleListDocuments lists every document of the organisation, newest
// first, across patients and cases (a folder of invoices, say), filtered
// by patient, by case, by domain (the pack), by status, by "needs
// attention" (flagged documents waiting for a review and a sign-off, and
// failed ones), or by an open audit sample (optional work). See
// docs/adr/0015-patient-records-on-the-desktop.md: one list of every
// document; and docs/adr/0011-clinician-review.md: a document that passed
// every check is done and never needs attention. A page holds
// db.MaxDocumentList; the cursor gives the next.
func (s *Server) handleListDocuments(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	q := r.URL.Query()
	f := db.DocumentFilter{PatientID: q.Get("patient"), CaseID: q.Get("case"),
		Domain: q.Get("domain"), Status: q.Get("status"),
		Attention: q.Get("attention") == "1", Audit: q.Get("audit") == "1",
		FolderID: q.Get("folder"), Needs: q.Get("needs"), Query: strings.TrimSpace(q.Get("q"))}
	for _, by := range [][2]string{{"patient", f.PatientID}, {"case", f.CaseID}, {"folder", f.FolderID}} {
		name, v := by[0], by[1]
		if v == "" {
			continue
		}
		var id pgtype.UUID
		if err := id.Scan(v); err != nil {
			http.Error(w, "invalid "+name+" id", http.StatusBadRequest)
			return
		}
	}
	if f.PatientID != "" && f.CaseID != "" {
		http.Error(w, "a document belongs to a patient or a case: filter by one", http.StatusBadRequest)
		return
	}
	if f.Needs != "" && !needsValues[f.Needs] {
		http.Error(w, "needs is confirm, choose or review", http.StatusBadRequest)
		return
	}
	if len([]rune(f.Query)) > maxQuery {
		http.Error(w, "q is too long", http.StatusBadRequest)
		return
	}
	if f.Domain != "" && f.Domain != "medical" && f.Domain != "other" && !db.KnownCaseDomain(f.Domain) {
		http.Error(w, "unknown domain", http.StatusBadRequest)
		return
	}
	if v, id := q.Get("before"), q.Get("before_id"); v != "" || id != "" {
		t, err := time.Parse(time.RFC3339Nano, v)
		if err != nil || !validUUID(id) {
			http.Error(w, "before (an RFC 3339 time) and before_id (a document id) go together", http.StatusBadRequest)
			return
		}
		f.Before = &db.DocumentCursor{UploadedAt: t, DocumentID: id}
	}
	switch {
	case f.Status != "" && !documentStatuses[f.Status]:
		http.Error(w, "unknown status", http.StatusBadRequest)
		return
	case q.Get("attention") != "" && !f.Attention, q.Get("audit") != "" && !f.Audit:
		http.Error(w, "attention and audit take 1", http.StatusBadRequest)
		return
	case f.Attention && f.Audit:
		http.Error(w, "attention and audit are separate filters", http.StatusBadRequest)
		return
	}
	entries, err := s.db.ListDocuments(r.Context(), p.OrgID, f)
	if err != nil {
		log.Printf("ListDocuments error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	needs, err := s.db.CountNeeds(r.Context(), p.OrgID)
	if err != nil {
		log.Printf("CountNeeds error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	// The list shows patients' and cases' names without a search, so the
	// audit row keeps the patients and cases it showed (ids only), for the
	// audit log's filters. See docs/adr/0010-staff-access-and-security.md.
	patients, cases, folders := []string{}, []string{}, []string{}
	seen := map[string]bool{}
	for _, e := range entries {
		switch {
		case e.PatientID != nil && !seen[*e.PatientID]:
			seen[*e.PatientID] = true
			patients = append(patients, *e.PatientID)
		case e.CaseID != nil && !seen[*e.CaseID]:
			seen[*e.CaseID] = true
			cases = append(cases, *e.CaseID)
		case e.FolderID != nil && !seen[*e.FolderID]:
			seen[*e.FolderID] = true
			folders = append(folders, *e.FolderID)
		}
	}
	details := map[string]any{"documents": len(entries), "patient_ids": patients,
		"case_ids": cases, "folder_ids": folders, "attention": f.Attention, "audit": f.Audit}
	if f.Status != "" {
		details["status"] = f.Status
	}
	if f.PatientID != "" {
		details["patient_id"] = f.PatientID
	}
	if f.CaseID != "" {
		details["case_id"] = f.CaseID
	}
	if f.Domain != "" {
		details["domain"] = f.Domain
	}
	if f.FolderID != "" {
		details["folder_id"] = f.FolderID
	}
	if f.Needs != "" {
		details["needs"] = f.Needs
	}
	if f.Query != "" {
		// Whether the list was searched, never what for: a file name may
		// hold a patient's name.
		details["searched"] = true
	}
	if !s.recordAudit(w, r, with(s.auditEvent(r, actAllDocumentsListed), details)) {
		return
	}
	page := documentsPage{Documents: entries, Needs: needs}
	if len(entries) == db.MaxDocumentList {
		last := entries[len(entries)-1]
		page.NextBefore, page.NextBeforeID = &last.UploadedAt, &last.DocumentID
	}
	writeJSON(w, http.StatusOK, page)
}
