package db

import (
	"context"
	"testing"
	"time"
)

// A document a person stopped is a status of its own: the list filters by
// it, it never needs attention and it never becomes a desktop
// notification. See docs/adr/0006-durable-traceable-runs.md.
func TestAStoppedDocumentIsAStatusOfItsOwn(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "ST-1")
	since := time.Now().UTC().Add(-time.Hour)
	stopped := mustDocument(t, s, p, me, "a.pdf")
	failed := mustDocument(t, s, p, me, "b.pdf")
	for id, status := range map[string]string{stopped.ID: "stopped", failed.ID: "failed"} {
		if _, err := s.pool.Exec(ctx, `INSERT INTO insights (document_id, status) VALUES ($1, $2)`, id, status); err != nil {
			t.Fatal(err)
		}
	}

	listed, err := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Status: "stopped"})
	if err != nil {
		t.Fatal(err)
	}
	if len(listed) != 1 || listed[0].DocumentID != stopped.ID || listed[0].Status != "stopped" {
		t.Errorf("status=stopped lists %+v", listed)
	}
	attention, err := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true})
	if err != nil {
		t.Fatal(err)
	}
	if len(attention) != 1 || attention[0].DocumentID != failed.ID {
		t.Errorf("needs attention = %+v, want only the failed one", attention)
	}
	events, _, err := s.DocumentEvents(ctx, me.OrgID, since)
	if err != nil {
		t.Fatal(err)
	}
	if len(events) != 1 || events[0].DocumentID != failed.ID {
		t.Errorf("events = %+v, want only the failed one", events)
	}
}

// The schema takes the new status on a job, an insight and a run.
func TestTheSchemaTakesStopped(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	doc := mustDocument(t, s, mustPatient(t, s, me.OrgID, me.ID, "ST-2"), me, "a.pdf")
	for _, sql := range []string{
		`INSERT INTO jobs (document_id, status, stop_requested_at) VALUES ($1, 'stopped', now())`,
		`INSERT INTO insights (document_id, status) VALUES ($1, 'stopped')`,
		`INSERT INTO pipeline_runs (document_id, graph_version, ended_at, end_state) VALUES ($1, 'g', now(), 'stopped')`,
	} {
		if _, err := s.pool.Exec(ctx, sql, doc.ID); err != nil {
			t.Errorf("%s: %v", sql, err)
		}
	}
}
