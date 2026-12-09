package httpapi

import (
	"context"
	"errors"
	"fmt"
	"log"
	"net/http"

	"backend/internal/db"
)

// The print layouts: the document page and the patient summary as the AI
// service builds them for printing, with every value's page and lines and
// a header giving the app's version, the date printed and each document's
// state in words. The page's print dialog saves them as a PDF; an export
// holds them as files. Each read is audited, as the page's is. See
// docs/adr/0015-patient-records-on-the-desktop.md.

// errNothingToPrint is a document without a record, or a patient without
// a summary.
var errNothingToPrint = errors.New("nothing to print")

type printResponse struct {
	HTML string `json:"html"`
}

// printVersion is the version a printout names.
func (s *Server) printVersion() string {
	if s.version == "" {
		return "development build"
	}
	return s.version
}

// documentPrintHTML is a live document's page in its print layout, from
// its stored record as clinicians reviewed it; errNothingToPrint when it
// has no record yet.
func (s *Server) documentPrintHTML(ctx context.Context, doc *db.Document) (string, error) {
	rec, err := s.db.GetDocumentRecord(ctx, callerOrg(ctx), doc.ID)
	if err != nil {
		return "", err
	}
	if rec == nil {
		return "", errNothingToPrint
	}
	ins, err := s.db.GetInsightByDocumentID(ctx, callerOrg(ctx), doc.ID)
	if err != nil {
		return "", err
	}
	status := "not_started"
	if ins != nil {
		status = ins.Status
	}
	return s.printDocumentFromRecord(ctx, rec, status)
}

// printDocumentFromRecord is a document's page in its print layout from a
// record and status already read, so a caller that also uses the record
// (the export) shows one revision of it everywhere.
func (s *Server) printDocumentFromRecord(ctx context.Context, rec *db.DocumentRecord, status string) (string, error) {
	var out printResponse
	code, detail, err := s.callInsightsServiceJSON(ctx, "/internal/print-view/document", map[string]any{
		"record": rec.Record, "status": status, "version": s.printVersion(), "printed_at": s.now(),
	}, &out)
	if err != nil {
		return "", err
	}
	if code != http.StatusOK || out.HTML == "" {
		return "", fmt.Errorf("insights service refused the record: %s", detail)
	}
	return out.HTML, nil
}

// summaryPrintHTML is the patient's stored summary in its print layout,
// with the current state of each document it lists; errNothingToPrint
// when there is no summary yet.
func (s *Server) summaryPrintHTML(ctx context.Context, orgID, patientID string) (string, error) {
	summary, err := s.db.GetPatientSummary(ctx, orgID, patientID)
	if err != nil {
		return "", err
	}
	if summary.HTML == nil || *summary.HTML == "" {
		return "", errNothingToPrint
	}
	docs, err := s.db.ListPatientDocuments(ctx, orgID, patientID)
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
		"domain": "medical",
	}, &out)
	if err != nil {
		return "", err
	}
	if code != http.StatusOK || out.HTML == "" {
		return "", fmt.Errorf("insights service refused the summary: %s", detail)
	}
	return out.HTML, nil
}

// printFailed answers a print layout that couldn't be made.
func printFailed(w http.ResponseWriter, what string, err error) {
	if errors.Is(err, errNothingToPrint) {
		http.Error(w, "there is nothing to print yet", http.StatusNotFound)
		return
	}
	log.Printf("print layout of %s: %v", what, err)
	http.Error(w, "the print layout can't be made right now; try again shortly", http.StatusServiceUnavailable)
}

// ----- GET /documents/{id}/print -----

func (s *Server) handlePrintDocument(w http.ResponseWriter, r *http.Request, docID string) {
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	html, err := s.documentPrintHTML(r.Context(), doc)
	if err != nil {
		printFailed(w, "document "+doc.ID, err)
		return
	}
	if s.recordAudit(w, r, s.documentEvent(r, actDocumentPrinted, doc)) {
		writeJSON(w, http.StatusOK, printResponse{HTML: html})
	}
}

// ----- GET /patients/{id}/summary/print -----

func (s *Server) handlePrintSummary(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	if s.loadPatient(w, r, id) == nil {
		return
	}
	html, err := s.summaryPrintHTML(r.Context(), p.OrgID, id)
	if err != nil {
		printFailed(w, "the summary of patient "+id, err)
		return
	}
	if s.recordAudit(w, r, s.patientEvent(r, actSummaryPrinted, id)) {
		writeJSON(w, http.StatusOK, printResponse{HTML: html})
	}
}
