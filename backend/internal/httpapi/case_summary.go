package httpapi

import (
	"context"
	"fmt"
	"log"
	"net/http"
	"time"

	"backend/internal/db"
)

// A case's summary (a folder's, for the finance pack): built by the AI
// service through the case's pack, stored and read as the patient summary
// is, behind the same permissions, and audited with the same actions on
// the case. See docs/adr/0018-domain-packs.md.

type caseSummaryResponse struct {
	CaseID       string     `json:"case_id"`
	Status       string     `json:"status"`                  // "none" | "processing" | "completed" | "failed"
	InsightsHTML *string    `json:"insights_html,omitempty"` // the latest summary, kept while a new one is built
	ErrorMessage *string    `json:"error_message,omitempty"` // present when failed
	UpdatedAt    *time.Time `json:"updated_at,omitempty"`
}

func (s *Server) handleGetCaseSummary(w http.ResponseWriter, r *http.Request, id string) {
	if s.loadCase(w, r, id) == nil {
		return
	}
	summary, err := s.db.GetCaseSummary(r.Context(), callerOrg(r.Context()), id)
	if err != nil {
		log.Printf("GetCaseSummary error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	resp := caseSummaryResponse{CaseID: id, Status: "none", UpdatedAt: summary.UpdatedAt}
	if summary.HTML != nil && *summary.HTML != "" {
		resp.InsightsHTML = summary.HTML
	}
	if summary.Status != nil {
		resp.Status = *summary.Status
	}
	if resp.Status == "failed" {
		resp.ErrorMessage = summary.Error
	}
	if s.recordAudit(w, r, s.caseEvent(r, actSummaryViewed, id)) {
		writeJSON(w, http.StatusOK, resp)
	}
}

func (s *Server) handleGenerateCaseSummary(w http.ResponseWriter, r *http.Request, id string) {
	if s.loadCase(w, r, id) == nil {
		return
	}
	// Recorded before the AI service is asked, as it writes no audit row.
	if !s.recordAudit(w, r, s.caseEvent(r, actSummaryRequested, id)) {
		return
	}
	if err := s.requestCaseSummary(r, id); err != nil {
		log.Printf("insights service error: %v", err)
		http.Error(w, "insights service unavailable", http.StatusBadGateway)
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]string{"status": "accepted", "case_id": id})
}

// requestCaseSummary asks the AI service to (re)build a case's summary,
// by requestPatientSummary's rules: callers check the organisation first,
// and a request made during a build makes that build run once more.
func (s *Server) requestCaseSummary(r *http.Request, caseID string) error {
	if caseID == "" {
		return nil
	}
	err := s.callInsightsService(r.Context(), "/internal/generate-case-summary",
		map[string]string{"case_id": caseID})
	if err != nil {
		return fmt.Errorf("case summary: %w", err)
	}
	return nil
}

// caseSummaryPrintHTML is the case's stored summary in its print layout,
// with the current state of each document it lists; errNothingToPrint
// when there is no summary yet.
func (s *Server) caseSummaryPrintHTML(ctx context.Context, c *db.Case) (string, error) {
	summary, err := s.db.GetCaseSummary(ctx, c.OrgID, c.ID)
	if err != nil {
		return "", err
	}
	if summary.HTML == nil || *summary.HTML == "" {
		return "", errNothingToPrint
	}
	docs, err := s.db.ListCaseDocuments(ctx, c.OrgID, c.ID)
	if err != nil {
		return "", err
	}
	statuses := map[string]string{}
	for _, d := range docs {
		statuses[d.ID] = d.InsightStatus
	}
	var out printResponse
	code, detail, err := s.callInsightsServiceJSON(ctx, "/internal/print-view/summary", map[string]any{
		"html": *summary.HTML, "statuses": statuses, "version": s.printVersion(), "printed_at": s.now(),
		"domain": c.Domain,
	}, &out)
	if err != nil {
		return "", err
	}
	if code != http.StatusOK || out.HTML == "" {
		return "", fmt.Errorf("insights service refused the summary: %s", detail)
	}
	return out.HTML, nil
}

// ----- GET /cases/{id}/summary/print -----

func (s *Server) handlePrintCaseSummary(w http.ResponseWriter, r *http.Request, id string) {
	c := s.loadCase(w, r, id)
	if c == nil {
		return
	}
	html, err := s.caseSummaryPrintHTML(r.Context(), c)
	if err != nil {
		printFailed(w, "the summary of case "+id, err)
		return
	}
	if s.recordAudit(w, r, s.caseEvent(r, actSummaryPrinted, id)) {
		writeJSON(w, http.StatusOK, printResponse{HTML: html})
	}
}
