package db

import (
	"context"
	"encoding/json"
	"math"
	"reflect"
	"strings"
	"testing"
	"time"
)

// The metrics over a window, on rows seeded with known answers: each count,
// the percentiles and their baseline, the window and the organisation.

type metricsSeed struct {
	t *testing.T
	s *Store
}

func (m metricsSeed) id(sql string, args ...any) string {
	m.t.Helper()
	var id string
	if err := m.s.pool.QueryRow(context.Background(), sql+" RETURNING id::text", args...).Scan(&id); err != nil {
		m.t.Fatalf("%s: %v", sql, err)
	}
	return id
}

func (m metricsSeed) run(doc string, start time.Time, endState string) string {
	return m.id(`INSERT INTO pipeline_runs (document_id, graph_version, started_at, ended_at, end_state)
VALUES ($1, 'g', $2, $3, $4)`, doc, start, start.Add(time.Minute), endState)
}

func (m metricsSeed) step(run string, seq int, node string, start time.Time, d time.Duration, output string) string {
	return m.id(`INSERT INTO pipeline_steps (run_id, seq, node, started_at, ended_at, status, output)
VALUES ($1, $2, $3, $4, $5, 'ok', $6::jsonb)`, run, seq, node, start, start.Add(d), output)
}

func (m metricsSeed) call(run, step string, seq int, role, status string, at time.Time, ms int) {
	m.id(`INSERT INTO pipeline_model_calls (id, step_id, run_id, seq, started_at, ended_at, model, role,
    status, error_type, input_tokens, output_tokens, wall_ms, input_chars, output_chars)
VALUES (gen_random_uuid(), $1, $2, $3, $4, $4, 'a-model', $5, $6, CASE WHEN $6 = 'failed' THEN 'TimeoutError' END,
    CASE WHEN $6 <> 'failed' THEN 100 END, CASE WHEN $6 <> 'failed' THEN 10 END, $7, 1, 1)`,
		step, run, seq, at, role, status, ms)
}

func (m metricsSeed) decision(doc, kind, outcome, by, source, supersedes string, at time.Time) string {
	evidence := "{}"
	if source != "" {
		evidence = `{"source": "` + source + `"}`
	}
	return m.id(`INSERT INTO decisions (document_id, kind, outcome, decided_by, evidence, supersedes, created_at)
VALUES ($1, $2, $3, $4, $5::jsonb, NULLIF($6, '')::uuid, $7)`, doc, kind, outcome, by, evidence, supersedes, at)
}

func (m metricsSeed) job(doc, kind, status, reason string, attempts int, at time.Time) string {
	return m.id(`INSERT INTO jobs (document_id, kind, status, reason, attempts, created_at, updated_at)
VALUES ($1, $2, $3, NULLIF($4, ''), $5, $6, $6)`, doc, kind, status, reason, attempts, at)
}

func near(p *float64, want float64) bool { return p != nil && math.Abs(*p-want) < 0.01 }

func TestMetricsCountTheOrganisationsWorkInTheWindow(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	m := metricsSeed{t, s}
	me := mustUser(t, s, "me@hospital.test")
	folder := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	a := mustDocument(t, s, folder, me, "a.pdf").ID
	b := mustDocument(t, s, folder, me, "b.pdf").ID
	c := mustDocument(t, s, folder, me, "c.pdf").ID
	stopped := mustDocument(t, s, folder, me, "d.pdf").ID
	if _, err := s.pool.Exec(ctx, `DELETE FROM jobs`); err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC().Truncate(time.Second)
	since := now.Add(-time.Hour)
	in, before := now.Add(-30*time.Minute), now.Add(-48*time.Hour)

	// Runs: a ended in review twice in the window (counted once, by its last
	// run's signals), b passed, c failed; a's run before the window is only
	// in the baseline.
	old := m.run(a, before, "checks_passed")
	m.step(old, 1, "transcribe", before, 10*time.Second, `{}`)
	first := m.run(a, in, "needs_review")
	m.step(first, 1, "finish", in, 0, `{"signals": [{"signal": "LC-09"}]}`)
	last := m.run(a, in.Add(5*time.Minute), "needs_review")
	m.step(last, 5, "finish", in, 0, `{"signals": [{"signal": "LC-01", "details": {"x": "secret"}},
    {"signal": "LC-01"}, {"signal": "LC-I1"}, {"signal": "OP-2"}]}`)
	var read string
	for i, d := range []time.Duration{time.Second, 2 * time.Second, 3 * time.Second} {
		read = m.step(last, i+1, "transcribe", in, d, `{}`)
	}
	m.run(b, in, "checks_passed")
	m.run(c, in, "failed")
	// A run a person stopped is counted apart, never in the review rate's base.
	m.run(stopped, in, "stopped")

	m.call(last, read, 1, "primary", "ok", in, 100)
	m.call(last, read, 2, "primary", "capped", in, 200)
	m.call(last, read, 3, "fallback", "ok", in, 300)
	m.call(last, read, 4, "primary", "ok", before, 9000)

	// Jobs: one queued ten minutes ago, one taken over, one parked, one done
	// before the window.
	m.job(a, "process", "queued", "", 0, now.Add(-10*time.Minute))
	m.job(b, "process", "done", "", 2, in)
	m.job(c, "process", "parked", "", 1, in)
	m.job(c, "process", "done", "", 3, before)
	m.job(stopped, "process", "stopped", "", 1, in)
	changed := m.job(a, "recheck", "done", "corrected", 1, in)
	m.job(b, "recheck", "done", "corrected", 1, in)
	for _, to := range []string{"checks_passed", "needs_review"} {
		if _, err := s.pool.Exec(ctx, `INSERT INTO audit_events (org_id, action, outcome, details)
VALUES ($1, 'document_rechecked', 'success', jsonb_build_object('job_id', $2::text, 'status_from', 'needs_review', 'status_to', $3::text))`,
			me.OrgID, changed, to); err != nil {
			t.Fatal(err)
		}
	}

	// Routing: a by the model and confirmed, b by the model and changed, c
	// left for a person. Filing: a moved after filing, b to a new folder.
	ra := m.decision(a, "route", "medical", "model", "", "", in)
	m.decision(a, "route", "medical", "user", "confirmed", ra, in.Add(time.Second))
	rb := m.decision(b, "route", "finance", "model", "", "", in)
	m.decision(b, "route", "medical", "user", "chosen", rb, in.Add(time.Second))
	m.decision(c, "route", "undecided", "rule", "", "", in)
	fa := m.decision(a, "file", "folder", "rule", "", "", in)
	m.decision(a, "file", "folder", "user", "moved", fa, in.Add(time.Second))
	m.decision(b, "file", "new_folder", "rule", "", "", in)
	m.decision(c, "file", "unassigned", "rule", "", "", before)

	// Another organisation's work never counts.
	otherOrg, them := mustOtherOrg(t, s)
	theirs := mustDocument(t, s, mustPatient(t, s, otherOrg, them.ID, "X-1"), them, "x.pdf").ID
	m.step(m.run(theirs, in, "needs_review"), 1, "transcribe", in, 50*time.Second, `{}`)
	m.decision(theirs, "route", "medical", "rule", "", "", in)

	got, err := s.GetMetrics(ctx, me.OrgID, since)
	if err != nil {
		t.Fatal(err)
	}
	if q := got.Queue; len(q) != 2 || q[0].Kind != "process" || q[0].Queued != 1 || q[0].Running != 0 || q[0].Done != 1 ||
		q[0].Parked != 1 || q[0].Stopped != 1 || q[0].Takeovers != 1 || q[0].OldestQueuedSecs == nil ||
		*q[0].OldestQueuedSecs < 600 || *q[0].OldestQueuedSecs > 660 ||
		q[1].Kind != "recheck" || q[1].Done != 2 || q[1].OldestQueuedSecs != nil {
		t.Errorf("queue = %+v", q)
	}
	var tr *StepMetrics
	for i := range got.Steps {
		if got.Steps[i].Node == "transcribe" {
			tr = &got.Steps[i]
		}
	}
	// 1, 2, 3 s in the window; 1, 2, 3, 10 s in all.
	if tr == nil || tr.Steps != 3 || !near(tr.P50MS, 2000) || !near(tr.P95MS, 2900) ||
		tr.BaselineSteps != 4 || !near(tr.BaselineP50MS, 2500) || !near(tr.BaselineP95MS, 8950) {
		t.Errorf("transcribe = %+v", tr)
	}
	if len(got.Models) != 2 || got.Models[0].Role != "primary" || got.Models[0].Calls != 2 || got.Models[0].Capped != 1 ||
		got.Models[0].InputTokens != 200 || got.Models[0].OutputTokens != 20 || !near(got.Models[0].P95MS, 195) ||
		got.Models[1].Role != "fallback" || got.Models[1].Calls != 1 {
		t.Errorf("models = %+v", got.Models)
	}
	if want := []ReviewMetrics{{"medical", 3, 1, 1, 1}}; !reflect.DeepEqual(got.Review, want) {
		t.Errorf("review = %+v", got.Review)
	}
	if want := []SignalMetrics{{"LC-01", 1}}; !reflect.DeepEqual(got.Signals, want) {
		t.Errorf("signals = %+v", got.Signals)
	}
	if want := (RoutingMetrics{Model: 1, User: 1, Waiting: 1, ModelRoutes: 2, ModelConfirmed: 1, ModelChanged: 1}); got.Routing != want {
		t.Errorf("routing = %+v", got.Routing)
	}
	if want := (FilingMetrics{Folder: 1, NewFolder: 1, Moved: 1}); got.Filing != want {
		t.Errorf("filing = %+v", got.Filing)
	}
	if want := []RecheckMetrics{{"corrected", 2, 1, 0}}; !reflect.DeepEqual(got.Rechecks, want) {
		t.Errorf("rechecks = %+v", got.Rechecks)
	}
	raw, _ := json.Marshal(got)
	if strings.Contains(string(raw), "secret") || strings.Contains(string(raw), a) {
		t.Errorf("the metrics hold content or a document id: %s", raw)
	}

	// Nothing in the window: empty lists, not null, and the queue as it is now.
	empty, err := s.GetMetrics(ctx, me.OrgID, now.Add(time.Hour))
	if err != nil || empty.Steps == nil || len(empty.Steps)+len(empty.Models)+len(empty.Review)+len(empty.Rechecks) != 0 ||
		empty.Queue[0].Queued != 1 || empty.Queue[0].Parked != 0 {
		t.Errorf("empty window = %+v, %v", empty, err)
	}
}
