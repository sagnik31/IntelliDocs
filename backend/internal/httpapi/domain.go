package httpapi

import (
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"

	"backend/internal/db"
)

// ----- Uploading to no case, the decision trail and a document's domain -----
//
// A document uploaded to no case is routed and filed by its run: code
// decides its domain from its pages (by rule, or by the embedding model,
// which a person then confirms), and files it by its printed name. A person
// can confirm the model's domain, or choose one, which runs the document
// again. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

const (
	actDecisionsRead       = "document_decisions_read"
	actDomainConfirmed     = "document_domain_confirmed"
	actDomainChanged       = "document_domain_changed"
	maxDomainBody          = 1 << 10
	resolvedSignalOnSwitch = "LC-30" // the embedding model chose the domain
)

// chosenDomains are the domains a person may choose: each pack's, or other
// (a document no pack reads).
var chosenDomains = map[string]bool{"medical": true, "finance": true, "other": true}

// handleUploadOrgDocument stores a file uploaded to the organisation, with
// an optional "for" patient folder (the form's for_folder), and starts its
// processing. POST /documents.
func (s *Server) handleUploadOrgDocument(w http.ResponseWriter, r *http.Request) {
	s.upload(w, r, db.NewDocument{}, on(s.auditEvent(r, actDocumentUploaded), targetDocument, ""))
}

// GET /documents/{id}/decisions: the document's decision trail, oldest
// first. Reading it is audited.
func (s *Server) handleDocumentDecisions(w http.ResponseWriter, r *http.Request, docID string) {
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	trail, err := s.db.ListDecisions(r.Context(), callerOrg(r.Context()), docID)
	if err != nil {
		log.Printf("ListDecisions error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if trail == nil {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	if !s.recordAudit(w, r, with(s.documentEvent(r, actDecisionsRead, doc), map[string]any{"decisions": len(trail)})) {
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"decisions": trail})
}

type domainRequest struct {
	Action string `json:"action"` // confirm or choose
	Domain string `json:"domain"` // for choose
}

// resolved is what the AI service's /internal/resolve returns.
type resolved struct {
	Record   json.RawMessage `json:"record"`
	EndState string          `json:"end_state"`
	HTML     string          `json:"html"`
}

// POST /documents/{id}/domain {"action": "confirm"} or {"action": "choose",
// "domain": ...}.
func (s *Server) handleDocumentDomain(w http.ResponseWriter, r *http.Request, docID string) {
	var req domainRequest
	if err := json.NewDecoder(io.LimitReader(r.Body, maxDomainBody)).Decode(&req); err != nil {
		http.Error(w, "invalid JSON body", http.StatusBadRequest)
		return
	}
	switch {
	case req.Action == "confirm" && req.Domain == "":
	case req.Action == "choose" && chosenDomains[req.Domain]:
	case req.Action == "choose":
		http.Error(w, "domain must be medical, finance or other", http.StatusBadRequest)
		return
	default:
		http.Error(w, `action must be "confirm" (with no domain) or "choose"`, http.StatusBadRequest)
		return
	}
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	if doc.OrgID == nil {
		http.Error(w, "a patient's or case's document keeps its owner's domain", http.StatusConflict)
		return
	}
	if req.Action == "confirm" {
		s.confirmDomain(w, r, doc)
		return
	}
	s.chooseDomain(w, r, doc, req.Domain)
}

// confirmDomain: the AI service resolves LC-30 on the record (it reads and
// writes nothing), and the record, its status, the person's decision and
// the audit row are stored in one transaction.
func (s *Server) confirmDomain(w http.ResponseWriter, r *http.Request, doc *db.Document) {
	ctx := r.Context()
	p, _ := principalFromContext(ctx)
	ins, err := s.db.GetInsightByDocumentID(ctx, p.OrgID, doc.ID)
	if err != nil {
		log.Printf("GetInsightByDocumentID error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if ins == nil || !insightEnded(ins.Status) {
		http.Error(w, "the document is being processed; confirm its domain when it is done", http.StatusConflict)
		return
	}
	rec, err := s.db.GetDocumentRecord(ctx, p.OrgID, doc.ID)
	if err != nil {
		log.Printf("GetDocumentRecord error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if rec == nil {
		http.Error(w, "this document has no record yet", http.StatusConflict)
		return
	}
	// The person's decision gets its id here, so the AI service can name
	// the decision that resolves the signal before it is written.
	decisionID, err := newDecisionID()
	if err != nil {
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	var out resolved
	status, detail, err := s.callInsightsWith(s.reviewClient, ctx, "/internal/resolve", map[string]any{
		"record": rec.Record, "signal_id": resolvedSignalOnSwitch, "decision_id": decisionID,
	}, &out)
	if err != nil {
		log.Printf("resolve error for document %s: %v", doc.ID, err)
		http.Error(w, "insights service unavailable", http.StatusBadGateway)
		return
	}
	if status == http.StatusUnprocessableEntity {
		// The reason names the signal, never a value.
		http.Error(w, detail, http.StatusConflict)
		return
	}
	id, err := s.db.ConfirmDomain(ctx, p.OrgID, doc.ID, db.DomainConfirmation{
		Record: out.Record, HTML: out.HTML, EndState: out.EndState,
		RecordUpdatedAt: rec.UpdatedAt, ActorID: p.UserID, DecisionID: decisionID,
	}, s.documentEvent(r, actDomainConfirmed, doc))
	switch {
	case errors.Is(err, db.ErrDomainConflict):
		http.Error(w, "only a domain the embedding model chose can be confirmed, once the document is processed", http.StatusConflict)
		return
	case errors.Is(err, db.ErrReviewConflict):
		http.Error(w, "the record changed since you opened it; reload the page", http.StatusConflict)
		return
	case err != nil:
		log.Printf("ConfirmDomain error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	case id == nil:
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"document_id": doc.ID, "decision_id": *id, "status": out.EndState,
	})
}

// newDecisionID is a random (version 4) UUID for a person's decision.
func newDecisionID() (string, error) {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:16]), nil
}

// chooseDomain stores the person's choice (their decision, the domain, the
// folder cleared, the audit row) and runs the document again: the new run's
// state names the domain, and filing files it again.
func (s *Server) chooseDomain(w http.ResponseWriter, r *http.Request, doc *db.Document, domain string) {
	ctx := r.Context()
	p, _ := principalFromContext(ctx)
	id, err := s.db.ChooseDomain(ctx, p.OrgID, doc.ID, domain, p.UserID, s.documentEvent(r, actDomainChanged, doc))
	switch {
	case errors.Is(err, db.ErrDomainConflict):
		http.Error(w, "the document is being processed; choose its domain when it is done", http.StatusConflict)
		return
	case err != nil:
		log.Printf("ChooseDomain error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	case id == nil:
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	// The choice stands if the AI service is down: Reprocess runs it later.
	queued := true
	if err := s.callInsightsService(ctx, "/internal/reprocess-document", map[string]string{"document_id": doc.ID}); err != nil {
		log.Printf("could not reprocess document %s after its domain was chosen: %v", doc.ID, err)
		queued = false
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"document_id": doc.ID, "decision_id": *id, "domain": domain, "queued": queued,
	})
}
