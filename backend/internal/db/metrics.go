package db

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
)

// The metrics page: one organisation's queue, latency, model calls, review
// rate, routing, filing and re-checks over a window, counted from the
// metrics_* views, which hold no content. See
// docs/adr/0006-durable-traceable-runs.md.

// QueueMetrics is the job queue of one kind: queued, running and the oldest
// queued job's age are now; parked, failed, done, stopped (by a person) and
// takeovers (jobs picked up more than once) are jobs last changed in the
// window.
type QueueMetrics struct {
	Kind             string   `json:"kind"`
	Queued           int      `json:"queued"`
	Running          int      `json:"running"`
	OldestQueuedSecs *float64 `json:"oldest_queued_s"`
	Done             int      `json:"done"`
	Failed           int      `json:"failed"`
	Parked           int      `json:"parked"`
	Stopped          int      `json:"stopped"`
	Takeovers        int      `json:"takeovers"`
}

// StepMetrics is one node's latency in the window, beside the baseline: the
// same percentiles over all the organisation's steps. A page is one
// transcribe step, so that node's figures are per page.
type StepMetrics struct {
	Node          string   `json:"node"`
	Steps         int      `json:"steps"`
	Failed        int      `json:"failed"`
	P50MS         *float64 `json:"p50_ms"`
	P95MS         *float64 `json:"p95_ms"`
	BaselineSteps int      `json:"baseline_steps"`
	BaselineP50MS *float64 `json:"baseline_p50_ms"`
	BaselineP95MS *float64 `json:"baseline_p95_ms"`
}

// ModelMetrics is the calls to one model in one role, from runs or chats.
type ModelMetrics struct {
	Source       string   `json:"source"`
	Model        string   `json:"model"`
	Role         string   `json:"role"`
	Calls        int      `json:"calls"`
	Failed       int      `json:"failed"`
	Capped       int      `json:"capped"`
	InputTokens  int64    `json:"input_tokens"`
	OutputTokens int64    `json:"output_tokens"`
	P95MS        *float64 `json:"p95_ms"`
}

// ReviewMetrics is how the documents of one domain ended: each document
// once, by its last run that ended in the window. Documents counts the
// runs that finished (the review rate's base); one a person stopped is
// counted apart, in Stopped.
type ReviewMetrics struct {
	Domain      string `json:"domain"`
	Documents   int    `json:"documents"`
	NeedsReview int    `json:"needs_review"`
	Failed      int    `json:"failed"`
	Stopped     int    `json:"stopped"`
}

// SignalMetrics is how many documents a signal sent to review.
type SignalMetrics struct {
	Signal    string `json:"signal"`
	Documents int    `json:"documents"`
}

// RoutingMetrics is who chose each document's domain, by its last routing
// decision in the window; waiting is a document no one has chosen for yet.
// The Model* counts are decisions: the routes the embedding model made,
// those a person confirmed and those a person changed.
type RoutingMetrics struct {
	Rule           int `json:"rule"`
	Model          int `json:"model"`
	User           int `json:"user"`
	Waiting        int `json:"waiting"`
	ModelRoutes    int `json:"model_routes"`
	ModelConfirmed int `json:"model_confirmed"`
	ModelChanged   int `json:"model_changed"`
}

// FilingMetrics is where automatic filing put documents, and how many of
// its decisions a person then replaced by moving the document.
type FilingMetrics struct {
	Folder     int `json:"folder"`
	NewFolder  int `json:"new_folder"`
	Unassigned int `json:"unassigned"`
	Other      int `json:"other"`
	Moved      int `json:"moved"`
}

// RecheckMetrics is the finished re-check jobs of one reason.
type RecheckMetrics struct {
	Reason        string `json:"reason"`
	Rechecks      int    `json:"rechecks"`
	ChangedStatus int    `json:"changed_status"`
	Failed        int    `json:"failed"`
}

// Metrics is everything the metrics page reads from the database.
type Metrics struct {
	Queue    []QueueMetrics   `json:"queue"`
	Steps    []StepMetrics    `json:"steps"`
	Models   []ModelMetrics   `json:"models"`
	Review   []ReviewMetrics  `json:"review"`
	Signals  []SignalMetrics  `json:"signals"`
	Routing  RoutingMetrics   `json:"routing"`
	Filing   FilingMetrics    `json:"filing"`
	Rechecks []RecheckMetrics `json:"rechecks"`
}

// MaxTopSignals is how many signals the metrics page lists.
const MaxTopSignals = 8

// GetMetrics counts the organisation's metrics since the given time, all
// from one snapshot.
func (s *Store) GetMetrics(ctx context.Context, orgID string, since time.Time) (*Metrics, error) {
	tx, err := s.pool.BeginTx(ctx, pgx.TxOptions{IsoLevel: pgx.RepeatableRead, AccessMode: pgx.ReadOnly})
	if err != nil {
		return nil, err
	}
	defer func() { _ = tx.Rollback(ctx) }()
	m := &Metrics{}

	if m.Queue, err = collect[QueueMetrics](ctx, tx, `
SELECT k.kind,
       count(j.job_id) FILTER (WHERE j.status = 'queued'),
       count(j.job_id) FILTER (WHERE j.status = 'running'),
       extract(epoch FROM now() - min(j.created_at) FILTER (WHERE j.status = 'queued'))::float8,
       count(j.job_id) FILTER (WHERE j.status = 'done' AND j.updated_at >= $2),
       count(j.job_id) FILTER (WHERE j.status = 'failed' AND j.updated_at >= $2),
       count(j.job_id) FILTER (WHERE j.status = 'parked' AND j.updated_at >= $2),
       count(j.job_id) FILTER (WHERE j.status = 'stopped' AND j.updated_at >= $2),
       count(j.job_id) FILTER (WHERE j.attempts > 1 AND j.updated_at >= $2)
FROM (VALUES ('process'), ('recheck')) k(kind)
LEFT JOIN metrics_jobs j ON j.kind = k.kind AND j.org_id = $1
GROUP BY k.kind ORDER BY k.kind`, orgID, since); err != nil {
		return nil, err
	}
	if m.Steps, err = collect[StepMetrics](ctx, tx, `
SELECT node,
       count(*) FILTER (WHERE ended_at >= $2),
       count(*) FILTER (WHERE ended_at >= $2 AND status = 'failed'),
       (percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE ended_at >= $2))::float8,
       (percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE ended_at >= $2))::float8,
       count(*),
       (percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms))::float8,
       (percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms))::float8
FROM metrics_steps WHERE org_id = $1
GROUP BY node HAVING count(*) FILTER (WHERE ended_at >= $2) > 0
ORDER BY node`, orgID, since); err != nil {
		return nil, err
	}
	if m.Models, err = collect[ModelMetrics](ctx, tx, `
SELECT source, model, role, count(*),
       count(*) FILTER (WHERE status = 'failed'),
       count(*) FILTER (WHERE status = 'capped'),
       COALESCE(sum(input_tokens), 0)::bigint, COALESCE(sum(output_tokens), 0)::bigint,
       (percentile_cont(0.95) WITHIN GROUP (ORDER BY wall_ms))::float8
FROM metrics_model_calls WHERE org_id = $1 AND ended_at >= $2
GROUP BY source, model, role ORDER BY source DESC, role DESC, model`, orgID, since); err != nil {
		return nil, err
	}
	const latestRuns = `
WITH latest AS (
    SELECT DISTINCT ON (document_id) document_id, domain, end_state, signals
    FROM metrics_runs WHERE org_id = $1 AND ended_at >= $2
    ORDER BY document_id, started_at DESC, run_id DESC)`
	if m.Review, err = collect[ReviewMetrics](ctx, tx, latestRuns+`
SELECT domain, count(*) FILTER (WHERE end_state <> 'stopped'),
       count(*) FILTER (WHERE end_state = 'needs_review'),
       count(*) FILTER (WHERE end_state = 'failed'),
       count(*) FILTER (WHERE end_state = 'stopped')
FROM latest GROUP BY domain ORDER BY domain`, orgID, since); err != nil {
		return nil, err
	}
	if m.Signals, err = collect[SignalMetrics](ctx, tx, latestRuns+`
SELECT x.signal, count(*)
FROM latest CROSS JOIN LATERAL unnest(signals) AS x(signal)
WHERE end_state = 'needs_review'
GROUP BY x.signal ORDER BY count(*) DESC, x.signal LIMIT $3`, orgID, since, MaxTopSignals); err != nil {
		return nil, err
	}
	// A model's route a person confirmed is still the model's choice.
	routing, err := collect[RoutingMetrics](ctx, tx, `
WITH d AS (
    SELECT * FROM metrics_decisions WHERE org_id = $1 AND kind = 'route' AND created_at >= $2),
latest AS (
    SELECT DISTINCT ON (document_id) outcome,
           CASE WHEN source = 'confirmed' THEN 'model'
                WHEN outcome IN ('undecided', 'mixed') THEN 'waiting'
                ELSE decided_by END AS who
    FROM d ORDER BY document_id, created_at DESC, decision_id DESC)
SELECT (SELECT count(*) FROM latest WHERE who = 'rule'),
       (SELECT count(*) FROM latest WHERE who = 'model'),
       (SELECT count(*) FROM latest WHERE who = 'user'),
       (SELECT count(*) FROM latest WHERE who = 'waiting'),
       (SELECT count(*) FROM d WHERE decided_by = 'model'),
       (SELECT count(*) FROM d WHERE decided_by = 'user' AND previous_decided_by = 'model'
                                 AND outcome = previous_outcome),
       (SELECT count(*) FROM d WHERE decided_by = 'user' AND previous_decided_by = 'model'
                                 AND outcome <> previous_outcome)`, orgID, since)
	if err != nil {
		return nil, err
	}
	m.Routing = routing[0]
	filing, err := collect[FilingMetrics](ctx, tx, `
SELECT count(*) FILTER (WHERE decided_by <> 'user' AND outcome = 'folder'),
       count(*) FILTER (WHERE decided_by <> 'user' AND outcome = 'new_folder'),
       count(*) FILTER (WHERE decided_by <> 'user' AND outcome = 'unassigned'),
       count(*) FILTER (WHERE decided_by <> 'user' AND outcome = 'other'),
       count(*) FILTER (WHERE decided_by = 'user' AND source = 'moved' AND previous_decided_by <> 'user')
FROM metrics_decisions WHERE org_id = $1 AND kind = 'file' AND created_at >= $2`, orgID, since)
	if err != nil {
		return nil, err
	}
	m.Filing = filing[0]
	if m.Rechecks, err = collect[RecheckMetrics](ctx, tx, `
SELECT COALESCE(reason, 'unknown'), count(*),
       count(*) FILTER (WHERE status_changes > 0),
       count(*) FILTER (WHERE status = 'failed')
FROM metrics_rechecks
WHERE org_id = $1 AND updated_at >= $2 AND status IN ('done', 'failed')
GROUP BY 1 ORDER BY 1`, orgID, since); err != nil {
		return nil, err
	}
	return m, nil
}

// collect scans every row into a T by position; no rows is an empty list.
func collect[T any](ctx context.Context, tx pgx.Tx, sql string, args ...any) ([]T, error) {
	rows, err := tx.Query(ctx, sql, args...)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[T])
}
