package httpapi

import (
	"fmt"
	"net/http"
	"time"
	"unicode/utf8"

	"backend/internal/db"
)

// checkMedicalDetails says what is wrong with a patient's folder details,
// or "". Each is optional: without an MRN, the patient-match check sends a
// document named only by a hospital ID to review. See
// docs/adr/0004-deterministic-checks-decide-routing.md.
func checkMedicalDetails(mrn string, dateOfBirth *string, ageYears *int, sex *string, today time.Time) string {
	switch {
	case utf8.RuneCountInString(mrn) > 64:
		return "mrn is too long (max 64 characters)"
	case dateOfBirth != nil && ageYears != nil:
		return "give a date_of_birth or an age_years, not both"
	case ageYears != nil && (*ageYears < 0 || *ageYears > 130):
		return "age_years must be between 0 and 130"
	case sex != nil && *sex != "F" && *sex != "M" && *sex != "O":
		return `sex must be "F", "M" or "O"`
	}
	if dateOfBirth != nil {
		// Compared as calendar dates in the API's time zone: today's date
		// is a valid birth date from its first minute to its last.
		dob, err := time.ParseInLocation("2006-01-02", *dateOfBirth, today.Location())
		if err != nil {
			return "date_of_birth must be a date, YYYY-MM-DD"
		}
		y, m, d := today.Date()
		if dob.After(time.Date(y, m, d, 0, 0, 0, 0, today.Location())) {
			return "date_of_birth is in the future"
		}
	}
	return ""
}

// requestSummary asks the AI service to (re)build the summary of one
// folder of the pack `domain`. The service serves every pack at one route.
func (s *Server) requestSummary(r *http.Request, domain, folderID string) error {
	if folderID == "" {
		return nil
	}
	err := s.callInsightsService(r.Context(), "/internal/generate-summary",
		map[string]string{"domain": domain, "owner_id": folderID})
	if err != nil {
		return fmt.Errorf("%s summary: %w", domain, err)
	}
	return nil
}

// requestSummaryOf rebuilds the summary of the folder a document is filed
// in, if it has one (refreshFolderSummaries).
func (s *Server) requestSummaryOf(r *http.Request, doc *db.Document) error {
	s.refreshFolderSummaries(r, callerOrg(r.Context()), deref(doc.FolderID))
	return nil
}

// deref is the string a pointer holds, or "".
func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}
