package httpapi

import (
	"log"
	"net/http"
	"strings"
)

// Acting on the documents picked in the documents list together:
//
//	POST /documents/delete {document_ids}  delete each, as DELETE /documents/{id} does
//	POST /documents/stop   {document_ids}  stop each one's processing, as POST /documents/{id}/stop does
//
// Each document is loaded in the caller's organisation and gets its own
// audit row; one that isn't found (another organisation's, deleted
// meanwhile, or never there) is answered as not_found, not as an error, so
// a list that changed under the person still acts on the rest. See
// docs/adr/0015-patient-records-on-the-desktop.md.

// maxPickedDocuments is the most documents one request acts on: the
// documents list's Select all picks at most this many rows.
const maxPickedDocuments = 200

// Each document's outcome of a bulk action, besides the stop's own.
const (
	bulkDeleted  = "deleted"
	bulkNotFound = "not_found"
)

// pickedDocuments reads {document_ids}: 1 to maxPickedDocuments valid,
// distinct ids, or answers 400.
func pickedDocuments(w http.ResponseWriter, r *http.Request) ([]string, bool) {
	var in struct {
		DocumentIDs []string `json:"document_ids"`
	}
	if !decodeBody(w, r, &in) {
		return nil, false
	}
	if len(in.DocumentIDs) == 0 || len(in.DocumentIDs) > maxPickedDocuments {
		http.Error(w, "pick 1 to 200 documents", http.StatusBadRequest)
		return nil, false
	}
	seen := map[string]bool{}
	for _, id := range in.DocumentIDs {
		if !validUUID(id) || seen[strings.ToLower(id)] {
			http.Error(w, "invalid or repeated document id", http.StatusBadRequest)
			return nil, false
		}
		seen[strings.ToLower(id)] = true
	}
	return in.DocumentIDs, true
}

// bulkResponse is each picked document's outcome, and how many had each.
type bulkResponse struct {
	Results map[string]string `json:"results"`
	Counts  map[string]int    `json:"counts"`
}

func bulkAnswer(results map[string]string) bulkResponse {
	counts := map[string]int{}
	for _, outcome := range results {
		counts[outcome]++
	}
	return bulkResponse{Results: results, Counts: counts}
}

// handleDeleteDocuments deletes the picked documents, each softly and in
// its own transaction with its own audit row, as handleDeleteDocument
// does; each deleted one is re-checked, and each folder that held one has
// its summary rebuilt once, after all of them.
func (s *Server) handleDeleteDocuments(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	ids, ok := pickedDocuments(w, r)
	if !ok {
		return
	}
	ctx := r.Context()
	results := make(map[string]string, len(ids))
	var folders []string
	seenFolder := map[string]bool{}
	var failed error
	for _, id := range ids {
		doc, err := s.db.GetDocument(ctx, p.OrgID, id)
		if err != nil {
			failed = err
			break
		}
		if doc == nil {
			results[id] = bulkNotFound
			continue
		}
		deleted, err := s.db.SoftDeleteDocument(ctx, p.OrgID, id, p.UserID, s.now(),
			s.documentEvent(r, actDocumentDeleted, doc))
		if err != nil {
			failed = err
			break
		}
		if !deleted {
			results[id] = bulkNotFound // deleted meanwhile
			continue
		}
		results[id] = bulkDeleted
		// Another document's duplicate finding may have named this one.
		s.requestRecheck(ctx, id, recheckDeleted)
		if f := deref(doc.FolderID); f != "" && !seenFolder[f] {
			seenFolder[f] = true
			folders = append(folders, f)
		}
	}
	// The deletions made stand, whatever happened after them.
	s.refreshFolderSummaries(r, p.OrgID, folders...)
	if failed != nil {
		log.Printf("deleting picked documents: %v (%d deleted before it)", failed, len(results))
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	writeJSON(w, http.StatusOK, bulkAnswer(results))
}

// handleStopDocuments stops the processing of the picked documents: one
// audit row for each found, then one request to the AI service with all
// of them. Each one's outcome is the single stop's (stopped, stopping,
// not_running) or not_found.
func (s *Server) handleStopDocuments(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	ids, ok := pickedDocuments(w, r)
	if !ok {
		return
	}
	ctx := r.Context()
	results := make(map[string]string, len(ids))
	var found []string
	for _, id := range ids {
		doc, err := s.db.GetDocument(ctx, p.OrgID, id)
		if err != nil {
			internalError(w, "GetDocument", err)
			return
		}
		if doc == nil {
			results[id] = bulkNotFound
			continue
		}
		// Recorded before the AI service is asked, as it writes no audit row.
		if !s.recordAudit(w, r, s.documentEvent(r, actDocumentStopped, doc)) {
			return
		}
		found = append(found, id)
	}
	if len(found) > 0 {
		outcomes, err := s.stopProcessing(ctx, found)
		if err != nil {
			writeInsightsError(w, err)
			return
		}
		for _, id := range found {
			outcome := outcomes[id]
			if outcome == stopNoDocument || outcome == "" {
				outcome = bulkNotFound // deleted meanwhile
			}
			results[id] = outcome
		}
	}
	writeJSON(w, http.StatusOK, bulkAnswer(results))
}
