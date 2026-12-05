package httpapi

import (
	"encoding/json"
	"errors"
	"log"
	"net/http"
	"strings"
	"time"

	"backend/internal/authz"
	"backend/internal/db"
)

// The trace screen: how the pipeline produced a document's record.
// Clinicians of the organisation see a document's runs in full (inputs,
// outputs, prompts, findings), each view audited as a read of patient data.
// Admins see their organisation's runs with no content at all, on routes of
// their own. A clinician can replay a step that can be replayed: the AI
// service runs it in the worker's turn, one at a time and never beside a
// document, writes nothing, and keeps the comparison in memory; each
// request and each result read is audited, since the result is document
// content. The command an operator runs (python -m pipeline.replay, from
// scripts/src) is still shown. Admins can't replay. See
// docs/adr/0006-durable-traceable-runs.md.

const (
	actTraceViewed = "trace_viewed"
	actRunsListed  = "pipeline_runs_listed"
	actRunViewed   = "pipeline_run_viewed"
	// A replay asked for from the trace screen, and its result read.
	actReplayRequested = "step_replay_requested"
	actReplayViewed    = "step_replay_viewed"
	targetRun          = "pipeline_run"
)

// replayCommand is the command that replays a step, for steps that can be.
func replayCommand(stepID string, replayable bool) *string {
	if !replayable {
		return nil
	}
	c := "python -m pipeline.replay " + stepID
	return &c
}

type traceStepOut struct {
	db.TraceStep
	ReplayCommand *string `json:"replay_command"`
}

type orgStepOut struct {
	db.OrgStep
	ReplayCommand *string `json:"replay_command"`
}

// ----- GET /documents/{id}/trace[?run=<run id>] -----

// handleGetTrace returns the document's runs, newest first, and one of
// them in full: the latest, or the one ?run= names.
func (s *Server) handleGetTrace(w http.ResponseWriter, r *http.Request, docID string) {
	runID := r.URL.Query().Get("run")
	if runID != "" && !validUUID(runID) {
		http.Error(w, "run must be a run id", http.StatusBadRequest)
		return
	}
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	t, ok, err := s.db.GetDocumentTrace(r.Context(), docID, runID)
	if err != nil {
		log.Printf("GetDocumentTrace error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if !ok {
		http.Error(w, "this document has no such run", http.StatusNotFound)
		return
	}
	ev := s.documentEvent(r, actTraceViewed, doc)
	if t.Run != nil {
		ev = with(ev, map[string]any{"run_id": t.Run.RunID})
	}
	if !s.recordAudit(w, r, ev) {
		return
	}
	steps := make([]traceStepOut, len(t.Steps))
	for i, st := range t.Steps {
		steps[i] = traceStepOut{st, replayCommand(st.StepID, st.Replayable)}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"document_id": docID,
		"runs":        t.Runs,
		"run":         t.Run,
		"steps":       steps,
		"prompts":     t.Prompts,
	})
}

// ----- GET /admin/runs[?before=<RFC 3339 time>[&before_run=<run id>]] -----

type runsPage struct {
	Runs []db.OrgRun `json:"runs"`
	// For older runs, pass as ?before= and ?before_run=: the last run's
	// start and id, so runs that started together aren't skipped.
	NextBefore    *time.Time `json:"next_before"`
	NextBeforeRun *string    `json:"next_before_run"`
}

// handleListRuns lists the organisation's runs, newest first, without
// any document, patient or content.
func (s *Server) handleListRuns(w http.ResponseWriter, r *http.Request) {
	var before *db.RunCursor
	q := r.URL.Query()
	if v := q.Get("before"); v != "" {
		t, err := time.Parse(time.RFC3339Nano, v)
		if err != nil {
			http.Error(w, "before must be a time (RFC 3339)", http.StatusBadRequest)
			return
		}
		before = &db.RunCursor{StartedAt: t}
	}
	if v := q.Get("before_run"); v != "" {
		if before == nil || !validUUID(v) {
			http.Error(w, "before_run must be a run id, with before", http.StatusBadRequest)
			return
		}
		before.RunID = v
	}
	p, _ := principalFromContext(r.Context())
	runs, err := s.db.ListOrgRuns(r.Context(), p.OrgID, before)
	if err != nil {
		log.Printf("ListOrgRuns error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if !s.recordAudit(w, r, with(on(s.auditEvent(r, actRunsListed), targetRun, ""),
		map[string]any{"entries": len(runs)})) {
		return
	}
	page := runsPage{Runs: runs}
	if page.Runs == nil {
		page.Runs = []db.OrgRun{}
	}
	if len(runs) == db.MaxRunsPage {
		last := runs[len(runs)-1]
		page.NextBefore, page.NextBeforeRun = &last.StartedAt, &last.RunID
	}
	writeJSON(w, http.StatusOK, page)
}

// ----- GET /admin/runs/{id} -----

func (s *Server) handleRunByID(w http.ResponseWriter, r *http.Request) {
	// The permission comes first, so a clinician learns nothing about
	// which ids exist.
	if !s.permit(w, r, authz.RunsRead) {
		return
	}
	id := strings.TrimPrefix(r.URL.Path, "/admin/runs/")
	if !validUUID(id) {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodGet {
		w.WriteHeader(http.StatusMethodNotAllowed)
		return
	}
	p, _ := principalFromContext(r.Context())
	run, steps, err := s.db.GetOrgRun(r.Context(), p.OrgID, id)
	if err != nil {
		log.Printf("GetOrgRun error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if run == nil {
		http.NotFound(w, r)
		return
	}
	if !s.recordAudit(w, r, on(s.auditEvent(r, actRunViewed), targetRun, id)) {
		return
	}
	out := make([]orgStepOut, len(steps))
	for i, st := range steps {
		out[i] = orgStepOut{st, replayCommand(st.StepID, st.Replayable)}
	}
	writeJSON(w, http.StatusOK, map[string]any{"run": run, "steps": out})
}

// ----- POST /documents/{id}/trace/replay {step_id}
// ----- GET  /documents/{id}/trace/replay?step=<step id> -----

// replayState is the AI service's answer: queued (with how many are ahead
// and whether a document is being read), running, done (with the
// comparison) or failed (with why, never document content).
type replayState struct {
	StepID             string          `json:"step_id"`
	Status             string          `json:"status"`
	Ahead              *int            `json:"ahead,omitempty"`
	WaitingForDocument *bool           `json:"waiting_for_document,omitempty"`
	Result             json.RawMessage `json:"result,omitempty"`
	Error              *string         `json:"error,omitempty"`
}

// handleReplay starts a replay of one of the document's steps (POST) or
// reads where it has got (GET). The step must belong to the document,
// which loadDocument checked is the caller's organisation's.
func (s *Server) handleReplay(w http.ResponseWriter, r *http.Request, docID string) {
	var stepID string
	if r.Method == http.MethodPost {
		var body struct {
			StepID string `json:"step_id"`
		}
		if !decodeAuthBody(w, r, &body) {
			return
		}
		stepID = body.StepID
	} else {
		stepID = r.URL.Query().Get("step")
	}
	if !validUUID(stepID) {
		http.Error(w, "step_id must be a step id", http.StatusBadRequest)
		return
	}
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	found, replayable, err := s.db.StepOfDocument(r.Context(), docID, stepID)
	if err != nil {
		log.Printf("StepOfDocument error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if !found {
		http.Error(w, "this document has no such step", http.StatusNotFound)
		return
	}
	var st replayState
	if r.Method == http.MethodPost {
		if !replayable {
			http.Error(w, "this step can't be replayed", http.StatusConflict)
			return
		}
		if !s.recordAudit(w, r, with(s.documentEvent(r, actReplayRequested, doc), map[string]any{"step_id": stepID})) {
			return
		}
		code, detail, err := s.callInsightsServiceJSON(r.Context(), "/internal/replay", map[string]string{"step_id": stepID}, &st)
		if err != nil || code != http.StatusOK {
			log.Printf("insights service replay error: %v %s", err, detail)
			http.Error(w, "insights service unavailable", http.StatusBadGateway)
			return
		}
		writeJSON(w, http.StatusAccepted, st)
		return
	}
	if err := s.getInsights(r.Context(), "/internal/replay/"+stepID, &st); err != nil {
		if errors.Is(err, errInsightsNotFound) {
			http.Error(w, "no replay of this step was asked for", http.StatusNotFound)
			return
		}
		log.Printf("insights service replay error: %v", err)
		http.Error(w, "insights service unavailable", http.StatusBadGateway)
		return
	}
	// The result is document content: reading it is audited.
	if st.Status == "done" &&
		!s.recordAudit(w, r, with(s.documentEvent(r, actReplayViewed, doc), map[string]any{"step_id": stepID})) {
		return
	}
	writeJSON(w, http.StatusOK, st)
}
