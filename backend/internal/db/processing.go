package db

import (
	"context"
	"encoding/json"
	"time"
)

// ProcessingStep is one step of a document's latest pipeline run, as the
// "Processing details" panel shows it: no document content, only how the
// step went. See docs/adr/0006-durable-traceable-runs.md.
type ProcessingStep struct {
	Seq        int             `json:"seq"`
	Node       string          `json:"node"`
	Attempt    int             `json:"attempt"`
	Page       *int            `json:"page"`
	Status     string          `json:"status"`
	Model      *string         `json:"model"`
	ModelRole  *string         `json:"model_role"`
	StartedAt  time.Time       `json:"started_at"`
	EndedAt    *time.Time      `json:"ended_at"`
	DurationMS *int64          `json:"duration_ms"`
	ModelCalls int             `json:"model_calls"`
	Failures   json.RawMessage `json:"failures"` // [{validator, severity, item_id, field}]
	Error      *string         `json:"error"`    // masked
}

// ProcessingRun is a document's latest run and its steps in order.
type ProcessingRun struct {
	RunID        string           `json:"run_id"`
	GraphVersion string           `json:"graph_version"`
	StartedAt    time.Time        `json:"started_at"`
	EndedAt      *time.Time       `json:"ended_at"`
	EndState     *string          `json:"end_state"`
	ModelsUsed   []string         `json:"models_used"`
	Runs         int              `json:"runs"` // every run of the document, this one included
	Steps        []ProcessingStep `json:"steps"`
}

// GetProcessing returns the latest run of a live document of the
// organisation with its steps, or nil when it has never run or is not one
// (another organisation's, or deleted with its patient or alone). The
// organisation is checked in the SQL. See
// docs/adr/0010-staff-access-and-security.md.
func (s *Store) GetProcessing(ctx context.Context, orgID, docID string) (*ProcessingRun, error) {
	rows, err := s.pool.Query(ctx, `
SELECT v.run_id::text, v.graph_version, v.run_started_at, v.run_ended_at, v.end_state, v.models_used, v.runs,
       v.seq, v.node, v.attempt, v.page, v.status, v.model, v.model_role, v.started_at, v.ended_at, v.duration_ms,
       v.model_calls, v.failures, v.error
FROM document_processing_steps v
JOIN documents d ON d.id = v.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE v.document_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL AND p.deleted_at IS NULL
ORDER BY v.seq`, docID, orgID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var run *ProcessingRun
	for rows.Next() {
		var r ProcessingRun
		var st ProcessingStep
		var failures []byte
		if err := rows.Scan(&r.RunID, &r.GraphVersion, &r.StartedAt, &r.EndedAt, &r.EndState, &r.ModelsUsed,
			&r.Runs, &st.Seq, &st.Node, &st.Attempt, &st.Page, &st.Status, &st.Model, &st.ModelRole,
			&st.StartedAt, &st.EndedAt, &st.DurationMS, &st.ModelCalls, &failures, &st.Error); err != nil {
			return nil, err
		}
		st.Failures = json.RawMessage(failures)
		if run == nil {
			r.Steps = []ProcessingStep{}
			run = &r
		}
		run.Steps = append(run.Steps, st)
	}
	return run, rows.Err()
}
