package db

import (
	"context"
	"testing"
)

// A document being processed shows how far its running run has got: the
// latest step, and for a per-page step the page and the page count the
// open step stored. Nothing for a finished document or one not started.
func TestTheDocumentListSaysHowFarProcessingHasGot(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	running := mustDocument(t, s, p, me, "a.pdf")
	queued := mustDocument(t, s, p, me, "b.pdf")
	done := mustDocument(t, s, p, me, "c.pdf")
	setInsight(t, s, running.ID, "processing", nil)
	setInsight(t, s, queued.ID, "processing", nil)
	setInsight(t, s, done.ID, "checks_passed", nil)

	exec := func(sql string, args ...any) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, sql, args...); err != nil {
			t.Fatal(err)
		}
	}
	newRun := func(docID string, ended bool) string {
		t.Helper()
		var id string
		q := `INSERT INTO pipeline_runs (document_id, graph_version) VALUES ($1, 'v') RETURNING id`
		if ended {
			q = `INSERT INTO pipeline_runs (document_id, graph_version, started_at, ended_at, end_state)
VALUES ($1, 'v', now() - interval '1 hour', now() - interval '59 minutes', 'failed') RETURNING id`
		}
		if err := s.pool.QueryRow(ctx, q, docID).Scan(&id); err != nil {
			t.Fatal(err)
		}
		return id
	}
	// An earlier, ended run of the same document is not the one shown.
	old := newRun(running.ID, true)
	exec(`INSERT INTO pipeline_steps (run_id, seq, node, page, status, ended_at)
VALUES ($1, 1, 'validate', NULL, 'ok', now())`, old)
	run := newRun(running.ID, false)
	exec(`INSERT INTO pipeline_steps (run_id, seq, node, status, ended_at, output)
VALUES ($1, 1, 'open', 'ok', now(), '{"pages_in_file": 3, "pages": []}')`, run)
	exec(`INSERT INTO pipeline_steps (run_id, seq, node, page, status, ended_at)
VALUES ($1, 2, 'transcribe', 1, 'ok', now())`, run)
	exec(`INSERT INTO pipeline_steps (run_id, seq, node, page) VALUES ($1, 3, 'transcribe', 2)`, run)
	// A finished document's run is ignored even if one were left open.
	exec(`INSERT INTO pipeline_steps (run_id, seq, node) VALUES ($1, 1, 'open')`, newRun(done.ID, false))

	docs, err := s.ListPatientDocuments(ctx, me.OrgID, p.ID)
	if err != nil {
		t.Fatal(err)
	}
	byID := map[string]Document{}
	for _, d := range docs {
		byID[d.ID] = d
	}
	got := byID[running.ID].Progress
	if got == nil || got.Step != "transcribe" || got.Page == nil || *got.Page != 2 || got.Pages == nil || *got.Pages != 3 {
		t.Errorf("running progress = %+v", got)
	}
	if byID[queued.ID].Progress != nil || byID[done.ID].Progress != nil {
		t.Errorf("progress without a running run: %+v, %+v", byID[queued.ID].Progress, byID[done.ID].Progress)
	}

	// Before the file is opened, the page count isn't known.
	other := mustDocument(t, s, p, me, "d.pdf")
	setInsight(t, s, other.ID, "processing", nil)
	exec(`INSERT INTO pipeline_steps (run_id, seq, node) VALUES ($1, 1, 'open')`, newRun(other.ID, false))
	docs, _ = s.ListPatientDocuments(ctx, me.OrgID, p.ID)
	for _, d := range docs {
		if d.ID == other.ID && (d.Progress == nil || d.Progress.Step != "open" || d.Progress.Pages != nil) {
			t.Errorf("opening progress = %+v", d.Progress)
		}
	}
}
