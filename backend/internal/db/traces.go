package db

import (
	"context"
	"encoding/json"
	"time"

	"github.com/jackc/pgx/v5"

	"backend/internal/trace"
)

// Traces in the app: the spans the services store (trace_spans) and those
// derived from the rows of runs, jobs and questions (trace_row_spans), read
// as one, for one organisation. No content: ids, names, statuses, counts
// and timings. See docs/adr/0006-durable-traceable-runs.md.

// TraceSpan is one span of a trace. EndedAt is nil and Status is running
// for work still going on.
type TraceSpan struct {
	SpanID       string          `json:"span_id"`
	ParentSpanID *string         `json:"parent_span_id"`
	Service      string          `json:"service"` // api or ai
	Name         string          `json:"name"`
	Kind         string          `json:"kind"` // server, client or internal
	StartedAt    time.Time       `json:"started_at"`
	EndedAt      *time.Time      `json:"ended_at"`
	Status       string          `json:"status"` // ok, failed or running
	Attributes   json.RawMessage `json:"attributes"`
}

// TraceSummary is one trace in the list. Kind is the work it did: document,
// question, recheck, summary, or request when it only answered one. Status
// is that of the work and the request: a model call or a step that failed
// and was recovered from counts in FailedSpans only.
type TraceSummary struct {
	TraceID     string     `json:"trace_id"`
	Root        string     `json:"root"` // its first span's name
	Kind        string     `json:"kind"`
	Status      string     `json:"status"` // ok, failed or running
	StartedAt   time.Time  `json:"started_at"`
	EndedAt     *time.Time `json:"ended_at"` // nil while running
	Spans       int        `json:"spans"`
	FailedSpans int        `json:"failed_spans"`
}

// TraceFilter narrows the list; an empty field doesn't. Kind "work" is every
// kind but request.
type TraceFilter struct {
	Since  time.Time
	Kind   string
	Status string
}

// MaxTraces is how many traces the list holds, the newest; MaxTraceSpans is
// how many spans of one trace are read, the earliest.
const (
	MaxTraces     = 100
	MaxTraceSpans = 2000
)

// InsertSpans stores the API's spans; one stored already is left as it is.
func (s *Store) InsertSpans(ctx context.Context, spans []trace.StoredSpan) error {
	b := &pgx.Batch{}
	for _, sp := range spans {
		attrs, err := json.Marshal(sp.Attributes)
		if err != nil {
			return err
		}
		status := "ok"
		if sp.Failed {
			status = "failed"
		}
		b.Queue(`
INSERT INTO trace_spans (trace_id, span_id, parent_span_id, org_id, service, name, kind, started_at, ended_at, status, attributes)
VALUES ($1, $2, NULLIF($3, ''), $4, 'api', $5, $6, $7, $8, $9, $10::jsonb)
ON CONFLICT DO NOTHING`,
			sp.TraceID, sp.SpanID, sp.ParentID, sp.OrgID, sp.Name, sp.Kind, sp.Start, sp.End, status, string(attrs))
	}
	return s.pool.SendBatch(ctx, b).Close()
}

// DeleteSpansBefore removes the stored spans that began before the time, of
// every organisation, and returns how many. The rows other spans are derived
// from are kept.
func (s *Store) DeleteSpansBefore(ctx context.Context, before time.Time) (int64, error) {
	tag, err := s.pool.Exec(ctx, `DELETE FROM trace_spans WHERE started_at < $1`, before)
	if err != nil {
		return 0, err
	}
	return tag.RowsAffected(), nil
}

// GetTrace returns the organisation's spans of a trace in the order they
// began, and whether there were more than MaxTraceSpans; none when the
// organisation has no such trace.
func (s *Store) GetTrace(ctx context.Context, orgID, traceID string) ([]TraceSpan, bool, error) {
	const columns = `span_id, parent_span_id, service, name, kind, started_at, ended_at, status, attributes`
	rows, err := s.pool.Query(ctx, `
SELECT `+columns+` FROM trace_spans WHERE org_id = $1 AND trace_id = $2
UNION ALL
SELECT `+columns+` FROM trace_row_spans WHERE org_id = $1 AND trace_id = $2
ORDER BY started_at, span_id LIMIT $3`, orgID, traceID, MaxTraceSpans+1)
	if err != nil {
		return nil, false, err
	}
	spans, err := pgx.CollectRows(rows, pgx.RowToStructByPos[TraceSpan])
	if err != nil {
		return nil, false, err
	}
	if len(spans) > MaxTraceSpans {
		return spans[:MaxTraceSpans], true, nil
	}
	return spans, false, nil
}

// ListTraces returns the organisation's traces with a span that began since
// the filter's time, newest first, and whether there were more than
// MaxTraces.
func (s *Store) ListTraces(ctx context.Context, orgID string, f TraceFilter) ([]TraceSummary, bool, error) {
	rows, err := s.pool.Query(ctx, `
WITH spans AS NOT MATERIALIZED (
    SELECT org_id, trace_id, parent_span_id, name, kind, started_at, ended_at, status, attributes FROM trace_spans
    UNION ALL
    SELECT org_id, trace_id, parent_span_id, name, kind, started_at, ended_at, status, attributes FROM trace_row_spans
), marked AS (
    SELECT *, kind = 'server' OR name IN ('queue wait', 'pipeline run', 'chat question', 'recheck', 'summary build')
              AS decides
    FROM spans
    WHERE org_id = $1
      AND trace_id IN (SELECT trace_id FROM spans WHERE org_id = $1 AND started_at >= $2)
), traces AS (
    SELECT trace_id,
           (array_agg(name ORDER BY parent_span_id IS NOT NULL, started_at, name))[1] AS root,
           CASE WHEN bool_or(name = 'pipeline run'
                             OR name = 'queue wait' AND NOT attributes ? 'intellidocs.reason') THEN 'document'
                WHEN bool_or(name = 'chat question') THEN 'question'
                WHEN bool_or(name IN ('recheck', 'queue wait')) THEN 'recheck'
                WHEN bool_or(name = 'summary build') THEN 'summary'
                ELSE 'request' END AS kind,
           CASE WHEN bool_or(decides AND status = 'running') THEN 'running'
                WHEN bool_or(decides AND status = 'failed') THEN 'failed'
                ELSE 'ok' END AS status,
           min(started_at) AS started_at, max(ended_at) AS ended_at,
           count(*) AS spans, count(*) FILTER (WHERE status = 'failed') AS failed_spans
    FROM marked GROUP BY trace_id
)
SELECT trace_id, root, kind, status, started_at, CASE WHEN status <> 'running' THEN ended_at END, spans, failed_spans
FROM traces
WHERE ($3 = '' OR kind = $3 OR $3 = 'work' AND kind <> 'request') AND ($4 = '' OR status = $4)
ORDER BY started_at DESC, trace_id LIMIT $5`, orgID, f.Since, f.Kind, f.Status, MaxTraces+1)
	if err != nil {
		return nil, false, err
	}
	traces, err := pgx.CollectRows(rows, pgx.RowToStructByPos[TraceSummary])
	if err != nil {
		return nil, false, err
	}
	if len(traces) > MaxTraces {
		return traces[:MaxTraces], true, nil
	}
	return traces, false, nil
}
