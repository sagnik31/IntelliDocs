package db

import (
	"context"
	"errors"
	"testing"
	"time"
)

// A record with the document, one item of two groups and the patient
// awaiting review, and one item checked.
const flaggedRecord = `{"schema_version": 1,
  "document": {"provenance": {"status": "low_confidence"}, "type": "lab_report",
               "derived": {"document_date": "2025-03-03"}},
  "patient": {"provenance": {"status": "low_confidence"}},
  "pages": [{"page": 1, "lines": ["low_confidence"]}],
  "observations": [{"id": "obs-1", "provenance": {"status": "low_confidence"}},
                   {"id": "obs-2", "provenance": {"status": "validated"}}],
  "medications": [{"id": "med-1", "provenance": {"status": "low_confidence"}}]}`

func reviewFixture(t *testing.T, s *Store, status string, at time.Time) (*User, *Document) {
	t.Helper()
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	d := mustDocument(t, s, mustPatient(t, s, me.OrgID, me.ID, "SH-1"), me, "a.pdf")
	if _, err := s.pool.Exec(ctx, `INSERT INTO insights (document_id, status, updated_at) VALUES ($1, $2, $3)`,
		d.ID, status, at); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `INSERT INTO document_records (document_id, schema_version, record, updated_at)
VALUES ($1, 1, $2, $3)`, d.ID, flaggedRecord, at); err != nil {
		t.Fatal(err)
	}
	return me, d
}

func TestTheDocumentsListCountsFlaggedValuesFiltersAndStaysInTheOrganisation(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 11, 10, 9, 0, 0, 0, time.UTC)
	me, d := reviewFixture(t, s, "needs_review", at)

	// An older one of the same organisation, a verified one, and another
	// organisation's.
	p, _ := s.GetPatient(ctx, me.OrgID, d.PatientID)
	older := mustDocument(t, s, p, me, "b.pdf")
	setInsight(t, s, older.ID, "needs_review", nil)
	if _, err := s.pool.Exec(ctx, `UPDATE insights SET updated_at = $2 WHERE document_id = $1`, older.ID, at.Add(-time.Hour)); err != nil {
		t.Fatal(err)
	}
	done := mustDocument(t, s, p, me, "c.pdf")
	setInsight(t, s, done.ID, "verified", nil)
	passed := mustDocument(t, s, p, me, "e.pdf")
	setInsight(t, s, passed.ID, "checks_passed", nil)
	failed := mustDocument(t, s, p, me, "f.pdf")
	setInsight(t, s, failed.ID, "failed", nil)
	if _, err := s.pool.Exec(ctx, `UPDATE insights SET updated_at = $2 WHERE document_id = $1`, failed.ID, at.Add(time.Hour)); err != nil {
		t.Fatal(err)
	}
	otherOrg, them := mustOtherOrg(t, s)
	theirs := mustDocument(t, s, mustPatient(t, s, otherOrg, them.ID, "OT-1"), them, "d.pdf")
	setInsight(t, s, theirs.ID, "needs_review", nil)

	// Needs attention: flagged and failed documents, never one that passed
	// every check, which is done.
	// Newest upload first.
	for i, id := range []string{d.ID, older.ID, done.ID, passed.ID, failed.ID} {
		if _, err := s.pool.Exec(ctx, `UPDATE documents SET uploaded_at = $2 WHERE id = $1`, id,
			at.Add(time.Duration(i)*time.Minute)); err != nil {
			t.Fatal(err)
		}
	}
	queue, err := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true})
	if err != nil {
		t.Fatal(err)
	}
	if len(queue) != 3 || queue[0].DocumentID != failed.ID || queue[0].Status != "failed" ||
		queue[1].DocumentID != older.ID || queue[2].DocumentID != d.ID {
		t.Fatalf("queue = %+v", queue)
	}
	e := queue[2]
	// document, patient, obs-1 and med-1; a page line saying the same
	// words doesn't count.
	if e.Flagged != 4 || e.Status != "needs_review" || e.PatientMRN == nil || *e.PatientMRN != "SH-1" ||
		e.DocumentType == nil || *e.DocumentType != "lab_report" || *e.DocumentDate != "2025-03-03" ||
		e.StatusSince == nil || !e.StatusSince.Equal(at) {
		t.Errorf("entry = %+v", e)
	}
	if queue[1].Flagged != 0 {
		t.Errorf("a document without a record has %d flagged", queue[1].Flagged)
	}

	// Every document of the organisation, newest first, and the filters.
	all, err := s.ListDocuments(ctx, me.OrgID, DocumentFilter{})
	if err != nil || len(all) != 5 || all[0].DocumentID != failed.ID || all[4].DocumentID != d.ID {
		t.Fatalf("all = %+v (%v)", all, err)
	}
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Status: "checks_passed"}); len(got) != 1 || got[0].DocumentID != passed.ID {
		t.Errorf("status filter = %+v", got)
	}
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{PatientID: p.ID, Status: "verified"}); len(got) != 1 || got[0].DocumentID != done.ID {
		t.Errorf("patient and status filter = %+v", got)
	}
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{PatientID: theirs.PatientID}); len(got) != 0 {
		t.Errorf("another organisation's patient = %+v", got)
	}
	plain := mustDocument(t, s, p, me, "g.pdf")
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Status: "not_started"}); len(got) != 1 || got[0].DocumentID != plain.ID || got[0].StatusSince != nil {
		t.Errorf("not started = %+v", got)
	}

	if _, err := s.SoftDeleteDocument(ctx, me.OrgID, older.ID, me.ID, at, nil); err != nil {
		t.Fatal(err)
	}
	if queue, _ = s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true}); len(queue) != 2 {
		t.Errorf("a deleted document is still listed: %+v", queue)
	}
}

func TestApplyReviewStoresTheRecordTheRowAndTheAuditEventTogether(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 11, 10, 9, 0, 0, 0, time.UTC).Truncate(time.Microsecond)
	me, d := reviewFixture(t, s, "needs_review", at)
	field, original, corrected := "value_text", "10.4", "11.4"

	reviewed := at.Add(time.Minute)
	updated, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, RecordReview{
		Record: []byte(`{"schema_version": 1, "reviewed": true}`), HTML: "<p>new</p>",
		ItemID: "obs-1", Field: &field, Action: "correct", Original: &original, Corrected: &corrected,
		Signals: []string{"LC-03"}, Findings: []string{"flag_agreement"}, ReviewerID: me.ID, At: reviewed,
	}, ev(me.OrgID, me.ID, "field_corrected"))
	if err != nil {
		t.Fatal(err)
	}
	if !updated.Equal(reviewed) {
		t.Errorf("updated_at = %v", updated)
	}
	rec, _ := s.GetDocumentRecord(ctx, docOrg(t, s, d.ID), d.ID)
	ins, _ := s.GetInsightByDocumentID(ctx, docOrg(t, s, d.ID), d.ID)
	if string(rec.Record) != `{"reviewed": true, "schema_version": 1}` || ins.Status != "needs_review" ||
		ins.HTMLInsights != "<p>new</p>" {
		t.Errorf("record = %s, insight = %+v", rec.Record, ins)
	}
	var row struct {
		item, action, orig, corr string
		signals, findings        []string
		reviewer                 string
	}
	if err := s.pool.QueryRow(ctx, `SELECT item_id, action, original, corrected, signals, findings, reviewer_id::text
FROM record_reviews WHERE document_id = $1`, d.ID).Scan(&row.item, &row.action, &row.orig, &row.corr,
		&row.signals, &row.findings, &row.reviewer); err != nil {
		t.Fatal(err)
	}
	if row.item != "obs-1" || row.action != "correct" || row.orig != "10.4" || row.corr != "11.4" ||
		len(row.signals) != 1 || row.signals[0] != "LC-03" || row.findings[0] != "flag_agreement" || row.reviewer != me.ID {
		t.Errorf("row = %+v", row)
	}
	events, _ := s.ListAuditEvents(ctx, me.OrgID, AuditFilter{})
	if len(events) != 1 || events[0].Action != "field_corrected" {
		t.Errorf("events = %+v", events)
	}

	// The same updated_at again: the record changed meanwhile.
	_, err = s.ApplyReview(ctx, me.OrgID, d.ID, at, RecordReview{Record: []byte(`{}`), ItemID: "obs-1",
		Action: "confirm", ReviewerID: me.ID, At: reviewed}, ev(me.OrgID, me.ID, "field_confirmed"))
	if !errors.Is(err, ErrReviewConflict) {
		t.Errorf("stale review: err = %v", err)
	}
	var reviews, audits int
	_ = s.pool.QueryRow(ctx, `SELECT count(*) FROM record_reviews`).Scan(&reviews)
	_ = s.pool.QueryRow(ctx, `SELECT count(*) FROM audit_events`).Scan(&audits)
	if reviews != 1 || audits != 1 {
		t.Errorf("a refused review wrote %d reviews, %d audit rows", reviews, audits)
	}
}

// The documents list shows the date a review left: a corrected date, or one
// added to an undated document; the date as read when no review touched the
// document's details. See docs/adr/0003-printed-and-derived-values.md.
func TestTheDocumentsListShowsTheReviewedDocumentDate(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 11, 10, 9, 0, 0, 0, time.UTC).Truncate(time.Microsecond)
	me, d := reviewFixture(t, s, "needs_review", at)
	p, _ := s.GetPatient(ctx, me.OrgID, d.PatientID)
	undated := mustDocument(t, s, p, me, "b.pdf")
	setInsight(t, s, undated.ID, "needs_review", nil)
	if _, err := s.pool.Exec(ctx, `INSERT INTO document_records (document_id, schema_version, record, updated_at)
VALUES ($1, 1, '{"schema_version": 1, "document": {"derived": {"document_date": null}}}', $2)`, undated.ID, at); err != nil {
		t.Fatal(err)
	}
	dateOf := func(id string) *string {
		t.Helper()
		docs, err := s.ListDocuments(ctx, me.OrgID, DocumentFilter{})
		if err != nil {
			t.Fatal(err)
		}
		for _, e := range docs {
			if e.DocumentID == id {
				return e.DocumentDate
			}
		}
		t.Fatalf("%s not listed", id)
		return nil
	}
	if got := dateOf(d.ID); got == nil || *got != "2025-03-03" {
		t.Errorf("before a review: %v, want the date as read", got)
	}

	// A review of a value leaves the document's date as read.
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, RecordReview{Record: []byte(flaggedRecord),
		ItemID: "obs-1", Action: "confirm", ReviewerID: me.ID, At: at.Add(time.Minute)}, nil); err != nil {
		t.Fatal(err)
	}
	if got := dateOf(d.ID); got == nil || *got != "2025-03-03" {
		t.Errorf("after a value's review: %v", got)
	}
	corrected := "2025-03-04"
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at.Add(time.Minute), RecordReview{Record: []byte(flaggedRecord),
		ItemID: "document", Field: strPtr("report_date"), Corrected: strPtr("04/03/2025"), Action: "correct", ReviewerID: me.ID, At: at.Add(2 * time.Minute),
		DocumentDate: &corrected, DocumentDateReviewed: true}, nil); err != nil {
		t.Fatal(err)
	}
	if got := dateOf(d.ID); got == nil || *got != corrected {
		t.Errorf("after the date's correction: %v, want %s", got, corrected)
	}

	added := "2025-03-01"
	if _, err := s.ApplyReview(ctx, me.OrgID, undated.ID, at, RecordReview{Record: []byte(`{"schema_version": 1}`),
		ItemID: "document", Field: strPtr("collection_date"), Corrected: strPtr("01/03/2025"), Action: "correct", ReviewerID: me.ID, At: at.Add(time.Minute),
		DocumentDate: &added, DocumentDateReviewed: true}, nil); err != nil {
		t.Fatal(err)
	}
	if got := dateOf(undated.ID); got == nil || *got != added {
		t.Errorf("an undated document dated in review: %v, want %s", got, added)
	}
}

func TestApplyReviewRefusesWhileProcessingAndAcrossOrganisations(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 11, 10, 9, 0, 0, 0, time.UTC)
	me, d := reviewFixture(t, s, "processing", at)
	rv := RecordReview{Record: []byte(`{}`), ItemID: "obs-1", Action: "confirm", ReviewerID: me.ID, At: at}
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, rv, nil); !errors.Is(err, ErrReviewConflict) {
		t.Errorf("while processing: err = %v", err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE insights SET status = 'needs_review' WHERE document_id = $1`, d.ID); err != nil {
		t.Fatal(err)
	}
	otherOrg, _ := mustOtherOrg(t, s)
	if _, err := s.ApplyReview(ctx, otherOrg, d.ID, at, rv, nil); !errors.Is(err, ErrReviewConflict) {
		t.Errorf("another organisation: err = %v", err)
	}
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, rv, nil); err != nil {
		t.Errorf("own organisation: %v", err)
	}
}

// A review never verifies: a needs_review document is signed off once
// nothing in it is flagged, and stays in the queue until then.
func TestAReviewedDocumentIsQueuedUntilSignedOff(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 11, 10, 9, 0, 0, 0, time.UTC)
	me, d := reviewFixture(t, s, "needs_review", at)
	signOff := func(read time.Time) error {
		return s.SignOff(ctx, me.OrgID, d.ID, read, at.Add(time.Hour), ev(me.OrgID, me.ID, "document_signed_off"))
	}
	if err := signOff(at); !errors.Is(err, ErrFlaggedBeforeSignOff) {
		t.Fatalf("with values flagged: err = %v", err)
	}
	reviewed := at.Add(time.Minute)
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, RecordReview{Record: []byte(`{"schema_version": 1}`),
		HTML: "<p></p>", ItemID: "obs-1", Action: "confirm", ReviewerID: me.ID, At: reviewed},
		ev(me.OrgID, me.ID, "field_confirmed")); err != nil {
		t.Fatal(err)
	}
	queue, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true})
	if len(queue) != 1 || queue[0].Status != "needs_review" || queue[0].Flagged != 0 {
		t.Fatalf("queue = %+v", queue)
	}
	if err := signOff(at); !errors.Is(err, ErrReviewConflict) {
		t.Errorf("a stale sign-off: err = %v", err)
	}
	if err := signOff(reviewed); err != nil {
		t.Fatal(err)
	}
	if ins, _ := s.GetInsightByDocumentID(ctx, docOrg(t, s, d.ID), d.ID); ins.Status != "verified" {
		t.Errorf("status = %s", ins.Status)
	}
}

// No run ends verified: a document that passed every check stays
// checks_passed, needs no attention, and becomes verified only when a
// clinician signs it off.
func TestADocumentThatPassedItsChecksIsVerifiedOnlyBySignOff(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 11, 10, 9, 0, 0, 0, time.UTC)
	me, d := reviewFixture(t, s, "checks_passed", at)

	queue, err := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true})
	if err != nil || len(queue) != 0 {
		t.Fatalf("a document that passed every check needs attention: %+v (%v)", queue, err)
	}
	// A review with nothing left flagged doesn't verify it.
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, RecordReview{Record: []byte(`{"schema_version": 1}`),
		HTML: "<p></p>", ItemID: "obs-1", Action: "confirm", ReviewerID: me.ID,
		At: at.Add(time.Minute)}, ev(me.OrgID, me.ID, "field_confirmed")); err != nil {
		t.Fatal(err)
	}
	if ins, _ := s.GetInsightByDocumentID(ctx, docOrg(t, s, d.ID), d.ID); ins.Status != "checks_passed" {
		t.Fatalf("status after a review = %s", ins.Status)
	}

	otherOrg, them := mustOtherOrg(t, s)
	if err := s.SignOff(ctx, otherOrg, d.ID, at, at, ev(otherOrg, them.ID, "document_signed_off")); !errors.Is(err, ErrNotAwaitingSignOff) {
		t.Errorf("another organisation: err = %v", err)
	}
	done := at.Add(time.Hour)
	// A clinician who read the record before that review, or before a
	// reprocess, has not read what they would sign off.
	if err := s.SignOff(ctx, me.OrgID, d.ID, at, done, ev(me.OrgID, me.ID, "document_signed_off")); !errors.Is(err, ErrReviewConflict) {
		t.Errorf("a stale sign-off: err = %v", err)
	}
	if ins, _ := s.GetInsightByDocumentID(ctx, docOrg(t, s, d.ID), d.ID); ins.Status != "checks_passed" {
		t.Fatalf("status after a stale sign-off = %s", ins.Status)
	}
	if err := s.SignOff(ctx, me.OrgID, d.ID, at.Add(time.Minute), done, ev(me.OrgID, me.ID, "document_signed_off")); err != nil {
		t.Fatal(err)
	}
	ins, _ := s.GetInsightByDocumentID(ctx, docOrg(t, s, d.ID), d.ID)
	if ins.Status != "verified" || ins.UpdatedAt == nil || !ins.UpdatedAt.Equal(done) {
		t.Errorf("insight = %+v", ins)
	}
	if queue, _ = s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true}); len(queue) != 0 {
		t.Errorf("a signed-off document is still queued: %+v", queue)
	}
	if err := s.SignOff(ctx, me.OrgID, d.ID, at.Add(time.Minute), done, ev(me.OrgID, me.ID, "document_signed_off")); !errors.Is(err, ErrNotAwaitingSignOff) {
		t.Errorf("signed off twice: err = %v", err)
	}
	var n int
	_ = s.pool.QueryRow(ctx, `SELECT count(*) FROM audit_events WHERE action = 'document_signed_off'`).Scan(&n)
	if n != 1 {
		t.Errorf("%d document_signed_off events, want 1", n)
	}
}

func TestDocumentPagesListEveryDocumentThatNeedsAttention(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "PG-1")
	t0 := time.Date(2026, 11, 16, 9, 0, 0, 0, time.UTC)
	// One more flagged document than a page holds; the 6 oldest were
	// uploaded at one moment, so the first page ends inside that group.
	if _, err := s.pool.Exec(ctx, `
WITH d AS (
  INSERT INTO documents (patient_id, uploaded_by, original_name, content_type, storage_path, uploaded_at)
  SELECT $1, $2, 'doc-' || i || '.pdf', 'application/pdf', '/nowhere/' || i,
         CASE WHEN i <= 6 THEN $3::timestamptz ELSE $3::timestamptz + (i * interval '1 second') END
  FROM generate_series(1, $4::int) AS i
  RETURNING id)
INSERT INTO insights (document_id, status) SELECT id, 'needs_review' FROM d`,
		p.ID, me.ID, t0, MaxDocumentList+1); err != nil {
		t.Fatal(err)
	}
	seen := map[string]int{}
	f := DocumentFilter{Attention: true}
	for pages := 0; ; pages++ {
		if pages > 3 {
			t.Fatal("the pages never end")
		}
		docs, err := s.ListDocuments(ctx, me.OrgID, f)
		if err != nil {
			t.Fatal(err)
		}
		for _, d := range docs {
			seen[d.DocumentID]++
		}
		if len(docs) < MaxDocumentList {
			break
		}
		last := docs[len(docs)-1]
		f.Before = &DocumentCursor{UploadedAt: last.UploadedAt, DocumentID: last.DocumentID}
	}
	if len(seen) != MaxDocumentList+1 {
		t.Errorf("saw %d documents of %d", len(seen), MaxDocumentList+1)
	}
	for id, n := range seen {
		if n != 1 {
			t.Errorf("document %s listed %d times", id, n)
		}
	}
}

// An invoice's record counts its flagged parts as a medical record does:
// the header parts and each line item. A flagged invoice is refused a
// sign-off until its parts are reviewed, and a stale review conflicts.
// See docs/adr/0011-clinician-review.md and docs/adr/0018-domain-packs.md.
func TestAFlaggedInvoiceIsReviewedThenSignedOff(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 12, 6, 9, 0, 0, 0, time.UTC)
	me := mustUser(t, s, "me@hospital.test")
	d := mustCaseDocument(t, s, mustCase(t, s, me.OrgID, me.ID, "Sharma purchases"), me, "/i01.pdf")
	invoice := `{"schema_version": 1, "domain": "finance",
  "document": {"provenance": {"status": "validated"}, "type": "tax_invoice"},
  "details": {"provenance": {"status": "validated"}, "derived": {"invoice_date": "2026-04-14"}},
  "totals": {"provenance": {"status": "low_confidence"}},
  "line_items": [{"id": "line-1", "provenance": {"status": "low_confidence"}},
                 {"id": "line-2", "provenance": {"status": "validated"}}],
  "pages": [{"page": 1, "lines": ["x"]}]}`
	if _, err := s.pool.Exec(ctx, `INSERT INTO insights (document_id, status, updated_at) VALUES ($1, 'needs_review', $2)`,
		d.ID, at); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `INSERT INTO document_records (document_id, schema_version, record, updated_at)
VALUES ($1, 1, $2, $3)`, d.ID, invoice, at); err != nil {
		t.Fatal(err)
	}
	queue, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true})
	if len(queue) != 1 || queue[0].Flagged != 2 || queue[0].Domain != "finance" {
		t.Fatalf("queue = %+v", queue)
	}
	signOff := func(read time.Time) error {
		return s.SignOff(ctx, me.OrgID, d.ID, read, at.Add(time.Hour), ev(me.OrgID, me.ID, "document_signed_off"))
	}
	if err := signOff(at); !errors.Is(err, ErrFlaggedBeforeSignOff) {
		t.Fatalf("with parts flagged: err = %v", err)
	}
	reviewed := at.Add(time.Minute)
	total, original, corrected := "total", "Rs. 10,470.74", "Rs. 10,470.00"
	after := `{"schema_version": 1, "domain": "finance",
  "document": {"provenance": {"status": "validated"}, "type": "tax_invoice"},
  "totals": {"provenance": {"status": "clinician_corrected"}},
  "line_items": [{"id": "line-1", "provenance": {"status": "clinician_confirmed"}}],
  "pages": [{"page": 1, "lines": ["x"]}]}`
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, RecordReview{Record: []byte(after), HTML: "<p></p>",
		ItemID: "totals", Field: &total, Action: "correct", Original: &original, Corrected: &corrected,
		ReviewerID: me.ID, At: reviewed}, ev(me.OrgID, me.ID, "field_corrected")); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ApplyReview(ctx, me.OrgID, d.ID, at, RecordReview{Record: []byte(after), ItemID: "line-1",
		Action: "confirm", ReviewerID: me.ID, At: reviewed}, ev(me.OrgID, me.ID, "field_confirmed")); !errors.Is(err, ErrReviewConflict) {
		t.Errorf("a stale review: err = %v", err)
	}
	if err := signOff(reviewed); err != nil {
		t.Fatal(err)
	}
	if ins, _ := s.GetInsightByDocumentID(ctx, me.OrgID, d.ID); ins.Status != "verified" {
		t.Errorf("status = %s", ins.Status)
	}
}
