package httpapi

import (
	"context"
	"encoding/json"
	"log"
	"net/http"
	"regexp"
	"strings"
	"time"

	"backend/internal/authz"
	"backend/internal/db"
)

// Traces: what one request set off, as one timeline, from the API's request
// to the model calls, and a list to find the slow and failed ones. Admins
// only, the caller's organisation, and no content: ids, names, statuses,
// counts and timings. See docs/adr/0006-durable-traceable-runs.md.

const (
	actTracesListed   = "traces_listed"
	actOneTraceViewed = "request_trace_viewed"
	targetTrace       = "trace"
)

var (
	traceIDRE     = regexp.MustCompile(`^[0-9a-f]{32}$`)
	traceKinds    = map[string]bool{"": true, "work": true, "document": true, "question": true, "recheck": true, "summary": true, "request": true}
	traceStatuses = map[string]bool{"": true, "ok": true, "failed": true, "running": true}
)

type tracesOut struct {
	Window string            `json:"window"`
	Traces []db.TraceSummary `json:"traces"`
	More   bool              `json:"more"` // older ones in the window are left out
}

// ----- GET /admin/traces?window=hour|day|month&kind=&status= -----

func (s *Server) handleListTraces(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	window, kind, status := q.Get("window"), q.Get("kind"), q.Get("status")
	if window == "" {
		window = "day"
	}
	length, ok := metricsWindows[window]
	if !ok {
		http.Error(w, "window must be hour, day or month", http.StatusBadRequest)
		return
	}
	if !traceKinds[kind] {
		http.Error(w, "kind must be work, document, question, recheck, summary or request", http.StatusBadRequest)
		return
	}
	if !traceStatuses[status] {
		http.Error(w, "status must be ok, failed or running", http.StatusBadRequest)
		return
	}
	traces, more, err := s.db.ListTraces(r.Context(), callerOrg(r.Context()),
		db.TraceFilter{Since: s.now().Add(-length), Kind: kind, Status: status})
	if err != nil {
		internalError(w, "ListTraces", err)
		return
	}
	if !s.recordAudit(w, r, with(on(s.auditEvent(r, actTracesListed), targetTrace, ""),
		map[string]any{"window": window, "entries": len(traces)})) {
		return
	}
	if traces == nil {
		traces = []db.TraceSummary{}
	}
	writeJSON(w, http.StatusOK, tracesOut{Window: window, Traces: traces, More: more})
}

// ----- GET /admin/traces/{trace_id} -----

func (s *Server) handleTraceByID(w http.ResponseWriter, r *http.Request) {
	// The permission comes first, so a reviewer learns nothing about
	// which ids exist.
	if !s.permit(w, r, authz.RunsRead) {
		return
	}
	id := strings.TrimPrefix(r.URL.Path, "/admin/traces/")
	if !traceIDRE.MatchString(id) {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodGet {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	spans, more, err := s.db.GetTrace(r.Context(), callerOrg(r.Context()), id)
	if err != nil {
		internalError(w, "GetTrace", err)
		return
	}
	if len(spans) == 0 {
		http.NotFound(w, r)
		return
	}
	if p, _ := principalFromContext(r.Context()); p == nil || !authz.Can(p.Roles, authz.DocumentRead) {
		if err := withoutCases(spans); err != nil {
			internalError(w, "withoutCases", err)
			return
		}
	}
	if !s.recordAudit(w, r, with(on(s.auditEvent(r, actOneTraceViewed), targetTrace, id),
		map[string]any{"spans": len(spans)})) {
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"trace_id": id, "at": s.now().UTC(), "spans": spans, "more": more})
}

// withoutCases takes out of the spans which document or question they were
// for: as on the runs page, someone who may not read documents isn't told.
func withoutCases(spans []db.TraceSpan) error {
	for i := range spans {
		if len(spans[i].Attributes) == 0 {
			continue
		}
		var attrs map[string]json.RawMessage
		if err := json.Unmarshal(spans[i].Attributes, &attrs); err != nil {
			return err
		}
		for _, key := range []string{"intellidocs.document_id", "intellidocs.turn_id"} {
			delete(attrs, key)
		}
		raw, err := json.Marshal(attrs)
		if err != nil {
			return err
		}
		spans[i].Attributes = raw
	}
	return nil
}

// PurgeOldSpans removes the stored spans older than keep. The server runs it
// at startup and once a day.
func (s *Server) PurgeOldSpans(ctx context.Context, keep time.Duration) {
	n, err := s.db.DeleteSpansBefore(ctx, s.now().Add(-keep))
	if err != nil {
		log.Printf("DeleteSpansBefore error: %v", err)
		return
	}
	if n > 0 {
		log.Printf("removed %d trace spans past their retention", n)
	}
}
