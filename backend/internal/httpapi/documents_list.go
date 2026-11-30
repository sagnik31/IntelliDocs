package httpapi

import (
	"log"
	"net/http"

	"github.com/jackc/pgx/v5/pgtype"

	"backend/internal/db"
)

const actAllDocumentsListed = "documents_listed"

// documentStatuses are the statuses the list filters by.
var documentStatuses = map[string]bool{
	"not_started": true, "processing": true, "checks_passed": true,
	"verified": true, "needs_review": true, "failed": true,
}

// ----- GET /documents[?patient=&status=&attention=1|audit=1] -----

// handleListDocuments lists every document of the organisation, newest
// first, across patients, filtered by patient, by status, by "needs
// attention" (flagged documents waiting for a review and a sign-off, and
// failed ones), or by an open audit sample (optional work). See
// docs/adr/0015-patient-records-on-the-desktop.md: one list of every
// document; and docs/adr/0011-clinician-review.md: a document that passed
// every check is done and never needs attention.
func (s *Server) handleListDocuments(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	q := r.URL.Query()
	f := db.DocumentFilter{PatientID: q.Get("patient"), Status: q.Get("status"),
		Attention: q.Get("attention") == "1", Audit: q.Get("audit") == "1"}
	if f.PatientID != "" {
		var id pgtype.UUID
		if err := id.Scan(f.PatientID); err != nil {
			http.Error(w, "invalid patient id", http.StatusBadRequest)
			return
		}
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
	// The list shows patients' names without a search, so the audit row
	// keeps the patients it showed (ids only), for the audit log's patient
	// filter. See docs/adr/0010-staff-access-and-security.md.
	patients := []string{}
	seen := map[string]bool{}
	for _, e := range entries {
		if !seen[e.PatientID] {
			seen[e.PatientID] = true
			patients = append(patients, e.PatientID)
		}
	}
	details := map[string]any{"documents": len(entries), "patient_ids": patients,
		"attention": f.Attention, "audit": f.Audit}
	if f.Status != "" {
		details["status"] = f.Status
	}
	if f.PatientID != "" {
		details["patient_id"] = f.PatientID
	}
	if !s.recordAudit(w, r, with(s.auditEvent(r, actAllDocumentsListed), details)) {
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"documents": entries})
}
