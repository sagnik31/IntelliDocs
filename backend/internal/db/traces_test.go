package db

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"

	"backend/internal/trace"
)

// Traces from stored spans and rows: the tree of an upload, the list and its
// filters, the organisation, the retention, and the ids the database derives.

const (
	traceA = "4bf92f3577b34da6a3ce929d0e0e4736"
	traceB = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
)

func TestDerivedIDsMatchTheSharedFixture(t *testing.T) {
	s := store(t)
	raw, err := os.ReadFile(filepath.Join("..", "..", "..", "db", "trace-ids.json"))
	if err != nil {
		t.Fatal(err)
	}
	var ids struct{ Spans, Traces map[string]string }
	if err := json.Unmarshal(raw, &ids); err != nil || len(ids.Spans) == 0 || len(ids.Traces) == 0 {
		t.Fatalf("fixture: %v", err)
	}
	for sql, want := range map[string]map[string]string{
		`SELECT trace_span_id($1)`: ids.Spans, `SELECT trace_id_of(NULL, $1)`: ids.Traces,
	} {
		for key, id := range want {
			var got string
			if err := s.pool.QueryRow(context.Background(), sql, key).Scan(&got); err != nil || got != id {
				t.Errorf("%s of %s = %q, %v; want %s", sql, key, got, err, id)
			}
		}
	}
}

func TestATraceIsAssembledFromStoredSpansAndRows(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	m := metricsSeed{t, s}
	me := mustUser(t, s, "me@hospital.test")
	otherOrg, _ := mustOtherOrg(t, s)
	doc := mustDocument(t, s, mustPatient(t, s, me.OrgID, me.ID, "SH-1"), me, "a.pdf").ID
	if _, err := s.pool.Exec(ctx, `DELETE FROM jobs`); err != nil {
		t.Fatal(err)
	}
	at := time.Now().UTC().Truncate(time.Second).Add(-10 * time.Minute)
	const server, client = "1111111111111111", "2222222222222222"
	old := at.Add(-40 * 24 * time.Hour)
	spans := []trace.StoredSpan{
		{TraceID: traceA, SpanID: server, OrgID: me.OrgID, Name: "POST /documents", Kind: "server", Start: at,
			End: at.Add(time.Second), Attributes: map[string]any{"http.response.status_code": 201}},
		{TraceID: traceA, SpanID: client, ParentID: server, OrgID: me.OrgID, Name: "POST /internal/x", Kind: "client",
			Start: at, End: at.Add(time.Second), Attributes: map[string]any{}},
		{TraceID: traceB, SpanID: server, OrgID: me.OrgID, Name: "GET /folders", Kind: "server", Start: at.Add(time.Minute),
			End: at.Add(time.Minute), Failed: true, Attributes: map[string]any{}},
		{TraceID: traceB, SpanID: client, OrgID: me.OrgID, Name: "old", Kind: "server", Start: old, End: old,
			Attributes: map[string]any{}},
	}
	for range 2 { // a batch written again changes nothing
		if err := s.InsertSpans(ctx, spans); err != nil {
			t.Fatal(err)
		}
	}
	m.id(`INSERT INTO jobs (document_id, status, traceparent, created_at, claimed_at)
VALUES ($1, 'done', $2, $3, $4)`, doc, "00-"+traceA+"-"+client+"-01", at.Add(time.Second), at.Add(5*time.Second))
	run := m.id(`INSERT INTO pipeline_runs (document_id, graph_version, started_at, ended_at, end_state, trace_id, parent_span_id)
VALUES ($1, 'g', $2, $3, 'needs_review', $4, $5)`, doc, at.Add(5*time.Second), at.Add(time.Minute), traceA, client)
	step := m.step(run, 1, "parse", at.Add(6*time.Second), time.Second, `{}`)
	m.call(run, step, 1, "primary", "failed", at.Add(6*time.Second), 10)

	got, more, err := s.GetTrace(ctx, me.OrgID, traceA)
	if err != nil || more || len(got) != 6 {
		t.Fatalf("trace = %+v, %v, %v", got, more, err)
	}
	byName, name := map[string]TraceSpan{}, map[string]string{}
	for _, sp := range got {
		byName[sp.Name], name[sp.SpanID] = sp, sp.Name
	}
	for child, parent := range map[string]string{
		"POST /internal/x": "POST /documents", "queue wait": "POST /internal/x", "pipeline run": "POST /internal/x",
		"parse": "pipeline run", "chat a-model": "parse",
	} {
		if p := byName[child].ParentSpanID; p == nil || name[*p] != parent {
			t.Errorf("the parent of %s is %v, want %s", child, p, parent)
		}
	}
	if w := byName["queue wait"]; w.EndedAt == nil || w.EndedAt.Sub(w.StartedAt) != 4*time.Second {
		t.Errorf("queue wait = %+v", w)
	}

	// The other organisation has neither trace, in the list or by id.
	if got, _, err := s.GetTrace(ctx, otherOrg, traceA); err != nil || len(got) != 0 {
		t.Errorf("another organisation's trace = %+v, %v", got, err)
	}
	list := func(org string, f TraceFilter) []TraceSummary {
		t.Helper()
		f.Since = at.Add(-time.Hour)
		out, _, err := s.ListTraces(ctx, org, f)
		if err != nil {
			t.Fatal(err)
		}
		return out
	}
	if out := list(otherOrg, TraceFilter{}); len(out) != 0 {
		t.Errorf("another organisation's traces = %+v", out)
	}
	if out := list(me.OrgID, TraceFilter{}); len(out) != 2 {
		t.Errorf("traces = %+v", out)
	}
	work := list(me.OrgID, TraceFilter{Kind: "work"})
	if len(work) != 1 || work[0].TraceID != traceA || work[0].Kind != "document" || work[0].Root != "POST /documents" ||
		work[0].Status != "ok" || work[0].Spans != 6 || work[0].FailedSpans != 1 ||
		work[0].EndedAt == nil || work[0].EndedAt.Sub(work[0].StartedAt) != time.Minute {
		t.Errorf("work = %+v", work)
	}
	if out := list(me.OrgID, TraceFilter{Status: "failed"}); len(out) != 1 || out[0].TraceID != traceB || out[0].Kind != "request" {
		t.Errorf("failed = %+v", out)
	}

	// Retention takes only the old stored span, never a row's.
	if n, err := s.DeleteSpansBefore(ctx, at.Add(-30*24*time.Hour)); err != nil || n != 1 {
		t.Errorf("purged %d, %v", n, err)
	}
	if n, err := s.DeleteSpansBefore(ctx, at.Add(time.Hour)); err != nil || n != 3 {
		t.Errorf("purged %d, %v", n, err)
	}
	if got, _, err := s.GetTrace(ctx, me.OrgID, traceA); err != nil || len(got) != 4 {
		t.Errorf("after the retention = %d spans, %v", len(got), err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET deleted_at = now() WHERE id = $1`, doc); err != nil {
		t.Fatal(err)
	}
	if got, _, err := s.GetTrace(ctx, me.OrgID, traceA); err != nil || len(got) != 0 {
		t.Errorf("a deleted document's trace = %+v, %v", got, err)
	}
}
