package httpapi

import (
	"encoding/json"
	"log"
	"net/http"
	"strings"
	"unicode/utf8"

	"backend/internal/authz"
	"backend/internal/db"
)

// Cases are what the documents of a domain pack other than the medical
// one are uploaded to: a folder of invoices for the finance pack. A case's
// domain is chosen when it is created and picks the pack that reads its
// documents. Like a patient, a case of another organisation answers 404,
// the store filters on the caller's organisation in SQL, and every read is
// audited with ids and counts only: a case's name is the owner's words
// and stays out of the log. See docs/adr/0018-domain-packs.md.
//
//	GET    /cases?domain=finance    the domain's cases, newest first
//	POST   /cases                   create {"domain", "name"}
//	GET    /cases/{id}              details
//	DELETE /cases/{id}              delete it and its documents (softly)
//	GET    /cases/{id}/documents    the case's documents
//	POST   /cases/{id}/documents    upload one (multipart, field "file")
//	GET    /cases/{id}/chat         questions about the case (chat.go)
//	POST   /cases/{id}/chat
//	GET    /cases/{id}/export       its documents as a zip (export.go)
//	GET    /cases/{id}/summary      the case's summary and its status
//	POST   /cases/{id}/summary      (re)build it in the background
//	GET    /cases/{id}/summary/print  the summary in its print layout

// maxCaseName is the longest name a case can have, in characters
// (db/schema.sql checks the same).
const maxCaseName = 200

func (s *Server) handleCaseByID(w http.ResponseWriter, r *http.Request) {
	parts := strings.Split(strings.TrimPrefix(r.URL.Path, "/cases/"), "/")
	if parts[0] == "" || len(parts) > 3 {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	if !validUUID(parts[0]) {
		http.Error(w, "invalid case id", http.StatusBadRequest)
		return
	}
	id := parts[0]
	var routes map[string]methodRoute
	switch {
	case len(parts) == 1:
		routes = map[string]methodRoute{
			http.MethodGet:    {authz.CaseRead, func(w http.ResponseWriter, r *http.Request) { s.handleGetCase(w, r, id) }},
			http.MethodDelete: {authz.CaseDelete, func(w http.ResponseWriter, r *http.Request) { s.handleDeleteCase(w, r, id) }},
		}
	case len(parts) == 2 && parts[1] == "documents":
		routes = map[string]methodRoute{
			http.MethodGet:  {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handleListCaseDocuments(w, r, id) }},
			http.MethodPost: {authz.DocumentUpload, func(w http.ResponseWriter, r *http.Request) { s.handleUploadCaseDocument(w, r, id) }},
		}
	case len(parts) == 2 && parts[1] == "chat":
		routes = s.chatRoutes(db.ChatOwner{CaseID: id})
	case len(parts) == 3 && parts[1] == "summary" && parts[2] == "print":
		routes = map[string]methodRoute{
			http.MethodGet: {authz.SummaryRead, func(w http.ResponseWriter, r *http.Request) { s.handlePrintCaseSummary(w, r, id) }},
		}
	case len(parts) == 2 && parts[1] == "summary":
		routes = map[string]methodRoute{
			http.MethodGet:  {authz.SummaryRead, func(w http.ResponseWriter, r *http.Request) { s.handleGetCaseSummary(w, r, id) }},
			http.MethodPost: {authz.SummaryGenerate, func(w http.ResponseWriter, r *http.Request) { s.handleGenerateCaseSummary(w, r, id) }},
		}
	case len(parts) == 2 && parts[1] == "export":
		routes = map[string]methodRoute{
			http.MethodGet: {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handleExportCase(w, r, id) }},
		}
	default:
		w.WriteHeader(http.StatusNotFound)
		return
	}
	s.byMethod(routes)(w, r)
}

// loadCase returns the caller's organisation's live case, or answers 404
// (or 500) and returns nil.
func (s *Server) loadCase(w http.ResponseWriter, r *http.Request, id string) *db.Case {
	p, _ := principalFromContext(r.Context())
	c, err := s.db.GetCase(r.Context(), p.OrgID, id)
	if err != nil {
		log.Printf("GetCase error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return nil
	}
	if c == nil {
		http.Error(w, "not found", http.StatusNotFound)
		return nil
	}
	return c
}

// caseEvent is an audit event about one case.
func (s *Server) caseEvent(r *http.Request, action, caseID string) *db.AuditEvent {
	return on(s.auditEvent(r, action), targetCase, caseID)
}

func (s *Server) handleListCases(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	domain := r.URL.Query().Get("domain")
	if !db.KnownCaseDomain(domain) {
		http.Error(w, "unknown domain", http.StatusBadRequest)
		return
	}
	cases, err := s.db.ListCases(r.Context(), p.OrgID, domain)
	if err != nil {
		log.Printf("ListCases error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	// The list shows every case's name, so it keeps their ids, as the
	// patient list does.
	ids := make([]string, 0, len(cases))
	for _, c := range cases {
		ids = append(ids, c.ID)
	}
	details := map[string]any{"results": len(cases), "domain": domain, "case_ids": ids}
	if !s.recordAudit(w, r, with(s.auditEvent(r, actCasesListed), details)) {
		return
	}
	writeJSON(w, http.StatusOK, cases)
}

type caseInput struct {
	Domain string `json:"domain"`
	Name   string `json:"name"`
}

func (s *Server) handleCreateCase(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	var in caseInput
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<14))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&in); err != nil {
		http.Error(w, "invalid JSON body", http.StatusBadRequest)
		return
	}
	if !db.KnownCaseDomain(in.Domain) {
		http.Error(w, "unknown domain", http.StatusBadRequest)
		return
	}
	name := strings.Join(strings.Fields(in.Name), " ")
	if name == "" {
		http.Error(w, "name is required", http.StatusBadRequest)
		return
	}
	if !utf8.ValidString(name) || utf8.RuneCountInString(name) > maxCaseName {
		http.Error(w, "name is too long", http.StatusBadRequest)
		return
	}
	c, err := s.db.CreateCase(r.Context(), p.OrgID, p.UserID, in.Domain, name,
		with(s.caseEvent(r, actCaseCreated, ""), map[string]any{"domain": in.Domain}))
	if err != nil {
		log.Printf("CreateCase error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	writeJSON(w, http.StatusCreated, c)
}

func (s *Server) handleGetCase(w http.ResponseWriter, r *http.Request, id string) {
	c := s.loadCase(w, r, id)
	if c == nil {
		return
	}
	if s.recordAudit(w, r, s.caseEvent(r, actCaseViewed, id)) {
		writeJSON(w, http.StatusOK, c)
	}
}

// handleDeleteCase deletes a case softly with each of its documents, in
// one transaction with its audit row (the count of documents), as a
// patient is deleted. Nothing is removed.
func (s *Server) handleDeleteCase(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	if s.loadCase(w, r, id) == nil {
		return
	}
	_, ok, err := s.db.SoftDeleteCase(r.Context(), p.OrgID, id, p.UserID, s.now(),
		s.caseEvent(r, actCaseDeleted, id))
	if err != nil {
		log.Printf("SoftDeleteCase error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if !ok {
		http.Error(w, "not found", http.StatusNotFound) // deleted meanwhile
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (s *Server) handleListCaseDocuments(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	if s.loadCase(w, r, id) == nil {
		return
	}
	docs, err := s.db.ListCaseDocuments(r.Context(), p.OrgID, id)
	if err != nil {
		log.Printf("ListCaseDocuments error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if !s.recordAudit(w, r, with(s.caseEvent(r, actCaseDocsListed, id), map[string]any{"results": len(docs)})) {
		return
	}
	writeJSON(w, http.StatusOK, docs)
}

// handleUploadCaseDocument stores a file as a document of the case and
// starts its processing; the case's domain picks the pack that reads it.
func (s *Server) handleUploadCaseDocument(w http.ResponseWriter, r *http.Request, id string) {
	if s.loadCase(w, r, id) == nil {
		return
	}
	s.upload(w, r, db.NewDocument{CaseID: id},
		with(on(s.auditEvent(r, actDocumentUploaded), targetDocument, ""), map[string]any{"case_id": id}))
}
