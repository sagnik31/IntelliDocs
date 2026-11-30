package db

import (
	"context"
	"testing"
	"time"
)

func TestDocumentEventsListOnlyEndedLiveDocumentsOfTheOrganisation(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "EV-1")
	gone := mustPatient(t, s, me.OrgID, me.ID, "EV-2")
	otherOrg, them := mustOtherOrg(t, s)
	theirs := mustPatient(t, s, otherOrg, them.ID, "OT-1")

	since := time.Date(2026, 11, 30, 9, 0, 0, 0, time.UTC)
	at := func(id, status string, when time.Time) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, `INSERT INTO insights (document_id, status, updated_at) VALUES ($1, $2, $3)`,
			id, status, when); err != nil {
			t.Fatal(err)
		}
	}
	passed := mustDocument(t, s, p, me, "a.pdf")
	at(passed.ID, "checks_passed", since.Add(2*time.Minute))
	flagged := mustDocument(t, s, p, me, "b.pdf")
	at(flagged.ID, "needs_review", since.Add(time.Minute))
	failed := mustDocument(t, s, p, me, "c.pdf")
	at(failed.ID, "failed", since.Add(3*time.Minute))
	before := mustDocument(t, s, p, me, "d.pdf")
	at(before.ID, "checks_passed", since.Add(-time.Minute))
	running := mustDocument(t, s, p, me, "e.pdf")
	at(running.ID, "processing", since.Add(time.Minute))
	signed := mustDocument(t, s, p, me, "f.pdf")
	at(signed.ID, "verified", since.Add(time.Minute))
	deleted := mustDocument(t, s, p, me, "g.pdf")
	at(deleted.ID, "failed", since.Add(time.Minute))
	if _, err := s.SoftDeleteDocument(ctx, me.OrgID, deleted.ID, me.ID, since, nil); err != nil {
		t.Fatal(err)
	}
	ofDeleted := mustDocument(t, s, gone, me, "h.pdf")
	at(ofDeleted.ID, "failed", since.Add(time.Minute))
	if _, _, err := s.SoftDeletePatient(ctx, me.OrgID, gone.ID, me.ID, since, nil); err != nil {
		t.Fatal(err)
	}
	other := mustDocument(t, s, theirs, them, "i.pdf")
	at(other.ID, "failed", since.Add(time.Minute))

	events, now, err := s.DocumentEvents(ctx, me.OrgID, since)
	if err != nil {
		t.Fatal(err)
	}
	if now.IsZero() {
		t.Fatal("no time from the database")
	}
	want := []DocumentEvent{
		{flagged.ID, "needs_review", since.Add(time.Minute)},
		{passed.ID, "checks_passed", since.Add(2 * time.Minute)},
		{failed.ID, "failed", since.Add(3 * time.Minute)},
	}
	if len(events) != len(want) {
		t.Fatalf("events = %+v", events)
	}
	for i := range want {
		if events[i].DocumentID != want[i].DocumentID || events[i].Status != want[i].Status || !events[i].At.Equal(want[i].At) {
			t.Fatalf("events[%d] = %+v, want %+v", i, events[i], want[i])
		}
	}
	if later, _, err := s.DocumentEvents(ctx, me.OrgID, since.Add(3*time.Minute)); err != nil || len(later) != 0 {
		t.Fatalf("after the last: %+v, %v", later, err)
	}
}
