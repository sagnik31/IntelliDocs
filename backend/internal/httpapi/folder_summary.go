package httpapi

import (
	"context"
	"fmt"
	"log"
	"net/http"
	"time"

	"backend/internal/db"
)

// A patient's or a vendor's folder summary: built by the AI service through
// the folder's pack, stored and read as the patient summary is, behind the
// same permissions, and audited with the same actions on the folder. A
// custom or system folder has none. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.

type folderSummaryResponse struct {
	FolderID     string     `json:"folder_id"`
	Status       string     `json:"status"`                  // "none" | "processing" | "completed" | "failed"
	InsightsHTML *string    `json:"insights_html,omitempty"` // the latest summary, kept while a new one is built
	ErrorMessage *string    `json:"error_message,omitempty"` // present when failed
	UpdatedAt    *time.Time `json:"updated_at,omitempty"`
	TraceID      *string    `json:"trace_id,omitempty"` // the last finished build's trace
}

// loadSummaryFolder is loadFolder for the summary routes: an entity
// folder, else 404.
func (s *Server) loadSummaryFolder(w http.ResponseWriter, r *http.Request, id string) *db.Folder {
	f := s.loadFolder(w, r, id)
	if f == nil {
		return nil
	}
	if f.Kind != "entity" || f.Domain == nil {
		http.Error(w, "this folder has no summary", http.StatusNotFound)
		return nil
	}
	return f
}

// ----- GET /folders/{id}/summary -----

func (s *Server) handleGetFolderSummary(w http.ResponseWriter, r *http.Request, id string) {
	if s.loadSummaryFolder(w, r, id) == nil {
		return
	}
	summary, err := s.db.GetFolderSummary(r.Context(), callerOrg(r.Context()), id)
	if err != nil {
		internalError(w, "GetFolderSummary", err)
		return
	}
	resp := folderSummaryResponse{FolderID: id, Status: "none", UpdatedAt: summary.UpdatedAt, TraceID: summary.TraceID}
	if summary.HTML != nil && *summary.HTML != "" {
		resp.InsightsHTML = summary.HTML
	}
	if summary.Status != nil {
		resp.Status = *summary.Status
	}
	if resp.Status == "failed" {
		resp.ErrorMessage = summary.Error
	}
	if s.recordAudit(w, r, s.folderEvent(r, actSummaryViewed, id)) {
		writeJSON(w, http.StatusOK, resp)
	}
}

// ----- POST /folders/{id}/summary -----

func (s *Server) handleGenerateFolderSummary(w http.ResponseWriter, r *http.Request, id string) {
	f := s.loadSummaryFolder(w, r, id)
	if f == nil {
		return
	}
	// Recorded before the AI service is asked, as it writes no audit row.
	if !s.recordAudit(w, r, s.folderEvent(r, actSummaryRequested, id)) {
		return
	}
	if err := s.requestSummary(r, *f.Domain, id); err != nil {
		log.Printf("insights service error: %v", err)
		http.Error(w, "insights service unavailable", http.StatusBadGateway)
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]string{"status": "accepted", "folder_id": id})
}

// folderSummaryPrintHTML is the folder's stored summary in its print
// layout, with the current state of each document filed in it;
// errNothingToPrint when there is no summary yet.
func (s *Server) folderSummaryPrintHTML(ctx context.Context, f *db.Folder) (string, error) {
	summary, err := s.db.GetFolderSummary(ctx, f.OrgID, f.ID)
	if err != nil {
		return "", err
	}
	if summary.HTML == nil || *summary.HTML == "" {
		return "", errNothingToPrint
	}
	statuses, err := s.db.FolderStatuses(ctx, f.OrgID, f.ID)
	if err != nil {
		return "", err
	}
	var out printResponse
	code, detail, err := s.callInsightsServiceJSON(ctx, "/internal/print-view/summary", map[string]any{
		"html": *summary.HTML, "statuses": statuses, "version": s.printVersion(), "printed_at": s.now(),
		"domain": *f.Domain,
	}, &out)
	if err != nil {
		return "", err
	}
	if code != http.StatusOK || out.HTML == "" {
		return "", fmt.Errorf("insights service refused the summary: %s", detail)
	}
	return out.HTML, nil
}

// ----- GET /folders/{id}/summary/print -----

func (s *Server) handlePrintFolderSummary(w http.ResponseWriter, r *http.Request, id string) {
	f := s.loadSummaryFolder(w, r, id)
	if f == nil {
		return
	}
	html, err := s.folderSummaryPrintHTML(r.Context(), f)
	if err != nil {
		printFailed(w, "the summary of folder "+id, err)
		return
	}
	if s.recordAudit(w, r, s.folderEvent(r, actSummaryPrinted, id)) {
		writeJSON(w, http.StatusOK, printResponse{HTML: html})
	}
}

// refreshFolderSummaries asks for the summary of each of the
// organisation's folders that has one to be rebuilt, after a change to
// what it holds or shows (a document reviewed, moved, merged, split or
// deleted). A folder whose summary was never asked for is left alone. A
// failure is logged and never fails the request: the AI service's worker
// finds a summary left behind its documents.
func (s *Server) refreshFolderSummaries(r *http.Request, orgID string, folderIDs ...string) {
	ctx := r.Context()
	for _, id := range folderIDs {
		if id == "" {
			continue
		}
		summary, err := s.db.GetFolderSummary(ctx, orgID, id)
		if err != nil || summary.Status == nil {
			continue
		}
		f, err := s.db.GetFolder(ctx, orgID, id)
		if err != nil || f == nil || f.Domain == nil {
			continue
		}
		if err := s.requestSummary(r, *f.Domain, id); err != nil {
			log.Printf("could not rebuild the summary of folder %s: %v", id, err)
		}
	}
}
