package db

import (
	"context"
	"testing"
	"time"
)

// Deleting a patient marks them and their shown documents deleted at the
// same time and by the same account, with its audit row, clears their
// summary through the trigger, and hides them from every query. Nothing
// is removed. See docs/adr/0015-patient-records-on-the-desktop.md.
func TestSoftDeletePatientHidesThemAndTheirDocuments(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	kept := mustPatient(t, s, me.OrgID, me.ID, "SH-2")
	d1, d2 := mustDocument(t, s, p, me, "a.pdf"), mustDocument(t, s, p, me, "b.pdf")
	other := mustDocument(t, s, kept, me, "c.pdf")
	earlier := time.Date(2026, 11, 1, 9, 0, 0, 0, time.UTC)
	gone := mustDocument(t, s, p, me, "d.pdf")
	if _, err := s.SoftDeleteDocument(ctx, me.OrgID, gone.ID, me.ID, earlier, nil); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `INSERT INTO patient_summaries (patient_id, html, status, rerun_requested)
VALUES ($1, '<p>their values</p>', 'processing', true)`, p.ID); err != nil {
		t.Fatal(err)
	}
	var claim time.Time
	_ = s.pool.QueryRow(ctx, `SELECT updated_at FROM patient_summaries WHERE patient_id = $1`, p.ID).Scan(&claim)

	otherOrg, them := mustOtherOrg(t, s)
	if _, ok, err := s.SoftDeletePatient(ctx, otherOrg, p.ID, them.ID, time.Now(), nil); err != nil || ok {
		t.Fatalf("another organisation deleted the patient: %v %v", ok, err)
	}

	at := time.Date(2026, 11, 30, 9, 0, 0, 0, time.UTC)
	n, ok, err := s.SoftDeletePatient(ctx, me.OrgID, p.ID, me.ID, at, ev(me.OrgID, me.ID, "patient_deleted"))
	if err != nil || !ok || n != 2 {
		t.Fatalf("SoftDeletePatient = %d %v %v", n, ok, err)
	}
	var docsAt, patientAt time.Time
	var docsBy, patientBy string
	if err := s.pool.QueryRow(ctx, `SELECT deleted_at, deleted_by FROM patients WHERE id = $1`, p.ID).
		Scan(&patientAt, &patientBy); err != nil || !patientAt.Equal(at) || patientBy != me.ID {
		t.Errorf("patient deleted at %v by %s (%v)", patientAt, patientBy, err)
	}
	for _, d := range []*Document{d1, d2} {
		if err := s.pool.QueryRow(ctx, `SELECT deleted_at, deleted_by FROM documents WHERE id = $1`, d.ID).
			Scan(&docsAt, &docsBy); err != nil || !docsAt.Equal(at) || docsBy != me.ID {
			t.Errorf("document deleted at %v by %s (%v)", docsAt, docsBy, err)
		}
	}
	// The one deleted before keeps its own time.
	if err := s.pool.QueryRow(ctx, `SELECT deleted_at FROM documents WHERE id = $1`, gone.ID).Scan(&docsAt); err != nil || !docsAt.Equal(earlier) {
		t.Errorf("an earlier delete was moved to %v (%v)", docsAt, err)
	}
	// The summary is cleared, not rebuilt, and a build under way lost its claim.
	var html *string
	var status string
	var rerun bool
	var updated time.Time
	if err := s.pool.QueryRow(ctx, `SELECT html, status, rerun_requested, updated_at FROM patient_summaries WHERE patient_id = $1`, p.ID).
		Scan(&html, &status, &rerun, &updated); err != nil || html != nil || status != "completed" || rerun || updated.Equal(claim) {
		t.Errorf("summary html %v status %s rerun %v updated %v (claim %v): %v", html, status, rerun, updated, claim, err)
	}
	var action string
	var details string
	if err := s.pool.QueryRow(ctx, `SELECT action, details::text FROM audit_events WHERE action = 'patient_deleted'`).
		Scan(&action, &details); err != nil || details != `{"documents": 2}` {
		t.Errorf("audit row %s %s (%v)", action, details, err)
	}

	// Gone from every query; nothing is removed.
	if got, err := s.GetPatient(ctx, me.OrgID, p.ID); err != nil || got != nil {
		t.Errorf("GetPatient = %+v, %v", got, err)
	}
	if list, _ := s.ListPatients(ctx, me.OrgID, ""); len(list) != 1 || list[0].ID != kept.ID {
		t.Errorf("ListPatients = %+v", list)
	}
	if list, _ := s.ListPatients(ctx, me.OrgID, "SH-1"); len(list) != 0 {
		t.Errorf("a search found a deleted patient: %+v", list)
	}
	if docs, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{}); len(docs) != 1 || docs[0].DocumentID != other.ID {
		t.Errorf("ListDocuments = %+v", docs)
	}
	if docs, _ := s.ListPatientDocuments(ctx, me.OrgID, p.ID); len(docs) != 0 {
		t.Errorf("ListPatientDocuments = %+v", docs)
	}
	if d, _ := s.GetDocument(ctx, me.OrgID, d1.ID); d != nil {
		t.Errorf("GetDocument = %+v", d)
	}
	if d, err := s.CreateDocument(ctx, me.OrgID, NewDocument{PatientID: p.ID, UploadedBy: me.ID, OriginalName: "e.pdf",
		ContentType: "application/pdf", StoragePath: "e.pdf", SHA256: fileHash("e.pdf")}, nil); err != nil || d != nil {
		t.Errorf("uploaded to a deleted patient: %+v, %v", d, err)
	}
	if up, err := s.UpdatePatient(ctx, me.OrgID, p.ID, p.UpdatedAt, PatientFields{MRN: "SH-1", FullName: "X"}, nil); err != nil || up != nil {
		t.Errorf("UpdatePatient = %+v, %v", up, err)
	}
	var rows int
	_ = s.pool.QueryRow(ctx, `SELECT count(*) FROM documents WHERE patient_id = $1`, p.ID).Scan(&rows)
	if rows != 3 {
		t.Errorf("%d document rows left, want all 3 kept", rows)
	}
	if _, ok, _ := s.SoftDeletePatient(ctx, me.OrgID, p.ID, me.ID, at, nil); ok {
		t.Error("deleted twice")
	}
}
