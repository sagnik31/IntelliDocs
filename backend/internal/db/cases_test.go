package db

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

func mustCase(t *testing.T, s *Store, orgID, createdBy, name string) *Case {
	t.Helper()
	c, err := s.CreateCase(context.Background(), orgID, createdBy, "finance", name, nil)
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func mustCaseDocument(t *testing.T, s *Store, c *Case, uploader *User, path string) *Document {
	t.Helper()
	d, err := s.CreateDocument(context.Background(), c.OrgID, NewDocument{
		CaseID: c.ID, UploadedBy: uploader.ID, OriginalName: "bill.pdf",
		ContentType: "application/pdf", StoragePath: path, SHA256: fileHash(path),
	}, nil)
	if err != nil || d == nil {
		t.Fatalf("CreateDocument = %+v, %v", d, err)
	}
	return d
}

// A case and its documents stay in their organisation, a case's document
// names its case and domain and no patient, and the case list counts its
// documents. See docs/adr/0018-domain-packs.md.
func TestCasesAndTheirDocumentsStayInTheOrganisation(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	c := mustCase(t, s, me.OrgID, me.ID, "Home")
	if c.Domain != "finance" || c.Name != "Home" || c.CreatedBy == nil || *c.CreatedBy != me.ID {
		t.Errorf("case = %+v", c)
	}
	d := mustCaseDocument(t, s, c, me, "bill.pdf")
	if d.CaseID == nil || *d.CaseID != c.ID || d.PatientID != "" || d.Domain != "finance" {
		t.Errorf("document = %+v", d)
	}
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	if pd := mustDocument(t, s, p, me, "cbc.pdf"); pd.Domain != "medical" || pd.CaseID != nil {
		t.Errorf("patient's document = %+v", pd)
	}
	setInsight(t, s, d.ID, "needs_review", nil)

	list, err := s.ListCases(ctx, me.OrgID, "finance")
	if err != nil || len(list) != 1 || *list[0].Documents != 1 || *list[0].Attention != 1 {
		t.Fatalf("ListCases = %+v, %v", list, err)
	}
	docs, err := s.ListCaseDocuments(ctx, me.OrgID, c.ID)
	if err != nil || len(docs) != 1 || docs[0].ID != d.ID || docs[0].InsightStatus != "needs_review" {
		t.Errorf("ListCaseDocuments = %+v, %v", docs, err)
	}
	if got, err := s.GetDocument(ctx, me.OrgID, d.ID); err != nil || got == nil || got.Domain != "finance" {
		t.Errorf("GetDocument = %+v, %v", got, err)
	}

	otherOrg, them := mustOtherOrg(t, s)
	if got, _ := s.GetCase(ctx, otherOrg, c.ID); got != nil {
		t.Error("another organisation read the case")
	}
	if list, _ := s.ListCases(ctx, otherOrg, "finance"); len(list) != 0 {
		t.Errorf("another organisation lists %+v", list)
	}
	if docs, _ := s.ListCaseDocuments(ctx, otherOrg, c.ID); len(docs) != 0 {
		t.Errorf("another organisation lists the case's documents: %+v", docs)
	}
	if got, _ := s.GetDocument(ctx, otherOrg, d.ID); got != nil {
		t.Error("another organisation read the case's document")
	}
	if got, err := s.CreateDocument(ctx, otherOrg, NewDocument{CaseID: c.ID, UploadedBy: them.ID,
		OriginalName: "x.pdf", ContentType: "application/pdf", StoragePath: "x.pdf"}, nil); err != nil || got != nil {
		t.Errorf("another organisation uploaded to the case: %+v, %v", got, err)
	}
}

// The same file uploaded again to the same case is flagged as a copy; in
// another case, or for a patient, it is not.
func TestAnExactCopyIsFlaggedInTheSameCaseOnly(t *testing.T) {
	s := store(t)
	me := mustUser(t, s, "me@hospital.test")
	c := mustCase(t, s, me.OrgID, me.ID, "Home")
	other := mustCase(t, s, me.OrgID, me.ID, "Office")
	first := mustCaseDocument(t, s, c, me, "bill.pdf")
	again := mustCaseDocument(t, s, c, me, "bill.pdf")
	elsewhere := mustCaseDocument(t, s, other, me, "bill.pdf")
	if again.DuplicateOf == nil || *again.DuplicateOf != first.ID {
		t.Errorf("copy in the same case: %v", again.DuplicateOf)
	}
	if elsewhere.DuplicateOf != nil || first.DuplicateOf != nil {
		t.Errorf("flagged across cases: %v %v", elsewhere.DuplicateOf, first.DuplicateOf)
	}
}

// Deleting a case marks it and its documents deleted, with its audit row,
// and hides them; nothing is removed.
func TestSoftDeleteCaseHidesItAndItsDocuments(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	c := mustCase(t, s, me.OrgID, me.ID, "Home")
	kept := mustCase(t, s, me.OrgID, me.ID, "Office")
	d := mustCaseDocument(t, s, c, me, "a.pdf")
	other := mustCaseDocument(t, s, kept, me, "b.pdf")

	otherOrg, them := mustOtherOrg(t, s)
	if _, ok, err := s.SoftDeleteCase(ctx, otherOrg, c.ID, them.ID, time.Now(), nil); err != nil || ok {
		t.Fatalf("another organisation deleted the case: %v %v", ok, err)
	}
	at := time.Date(2026, 12, 5, 9, 0, 0, 0, time.UTC)
	n, ok, err := s.SoftDeleteCase(ctx, me.OrgID, c.ID, me.ID, at, ev(me.OrgID, me.ID, "case_deleted"))
	if err != nil || !ok || n != 1 {
		t.Fatalf("SoftDeleteCase = %d %v %v", n, ok, err)
	}
	var docAt time.Time
	if err := s.pool.QueryRow(ctx, `SELECT deleted_at FROM documents WHERE id = $1`, d.ID).Scan(&docAt); err != nil || !docAt.Equal(at) {
		t.Errorf("document deleted at %v (%v)", docAt, err)
	}
	var details string
	if err := s.pool.QueryRow(ctx, `SELECT details::text FROM audit_events WHERE action = 'case_deleted'`).
		Scan(&details); err != nil || details != `{"documents": 1}` {
		t.Errorf("audit details %s (%v)", details, err)
	}
	if got, _ := s.GetCase(ctx, me.OrgID, c.ID); got != nil {
		t.Error("the deleted case is still found")
	}
	if got, _ := s.GetDocument(ctx, me.OrgID, d.ID); got != nil {
		t.Error("the deleted case's document is still found")
	}
	if list, _ := s.ListCases(ctx, me.OrgID, "finance"); len(list) != 1 || list[0].ID != kept.ID {
		t.Errorf("ListCases = %+v", list)
	}
	if got, _ := s.GetDocument(ctx, me.OrgID, other.ID); got == nil {
		t.Error("another case's document went too")
	}
	if got, err := s.CreateDocument(ctx, me.OrgID, NewDocument{CaseID: c.ID, UploadedBy: me.ID,
		OriginalName: "x.pdf", ContentType: "application/pdf", StoragePath: "x.pdf"}, nil); err != nil || got != nil {
		t.Errorf("uploaded to a deleted case: %+v, %v", got, err)
	}
	var count int
	_ = s.pool.QueryRow(ctx, `SELECT count(*) FROM cases`).Scan(&count)
	if count != 2 {
		t.Errorf("cases left = %d, want 2 (nothing removed)", count)
	}
}

// The schema keeps a document with exactly one owner, and a case in a
// known domain with a trimmed name.
func TestTheSchemaChecksCasesAndOwners(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	c := mustCase(t, s, me.OrgID, me.ID, "Home")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	for name, q := range map[string][]any{
		"both owners": {`INSERT INTO documents (patient_id, case_id, original_name, content_type, storage_path)
VALUES ($1, $2, 'a', 'application/pdf', 'a')`, p.ID, c.ID},
		"no owner":     {`INSERT INTO documents (original_name, content_type, storage_path) VALUES ('a', 'application/pdf', 'a')`},
		"medical case": {`INSERT INTO cases (org_id, domain, name) VALUES ($1, 'medical', 'X')`, me.OrgID},
		"padded name":  {`INSERT INTO cases (org_id, domain, name) VALUES ($1, 'finance', ' X')`, me.OrgID},
		"empty name":   {`INSERT INTO cases (org_id, domain, name) VALUES ($1, 'finance', '')`, me.OrgID},
	} {
		_, err := s.pool.Exec(ctx, q[0].(string), q[1:]...)
		var pgErr *pgconn.PgError
		if !errors.As(err, &pgErr) || pgErr.Code != "23514" {
			t.Errorf("%s: %v, want a check violation", name, err)
		}
	}
}

// An invoice can't be signed off while any of its values is flagged: the
// flagged count reads every holder of the record, an invoice's line items
// as much as a report's results.
func TestAFlaggedInvoiceIsNotSignedOff(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	d := mustCaseDocument(t, s, mustCase(t, s, me.OrgID, me.ID, "Home"), me, "bill.pdf")
	setInsight(t, s, d.ID, "needs_review", nil)
	at := time.Date(2026, 12, 5, 9, 0, 0, 0, time.UTC)
	if _, err := s.pool.Exec(ctx, `INSERT INTO document_records (document_id, schema_version, record, updated_at)
VALUES ($1, 1, '{"schema_version": 1, "domain": "finance", "vendor": {"provenance": {"status": "validated"}},
  "line_items": [{"provenance": {"status": "validated"}}, {"provenance": {"status": "low_confidence"}}]}', $2)`,
		d.ID, at); err != nil {
		t.Fatal(err)
	}
	if err := s.SignOff(ctx, me.OrgID, d.ID, at, at, nil); !errors.Is(err, ErrFlaggedBeforeSignOff) {
		t.Errorf("SignOff = %v, want ErrFlaggedBeforeSignOff", err)
	}
}

// A case's documents are in the organisation's documents list beside the
// patients', with their domain and case, null patient fields, the invoice's
// date and its flagged count read from the record as a patient document's
// are; the list filters by case and domain, and a deleted case's documents
// and another organisation's leave it. See docs/adr/0018-domain-packs.md.
func TestTheDocumentsListHoldsCaseDocuments(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	c := mustCase(t, s, me.OrgID, me.ID, "Sharma purchases")
	inv := mustCaseDocument(t, s, c, me, "inv.pdf")
	setInsight(t, s, inv.ID, "needs_review", nil)
	record := `{"domain": "finance", "document": {"type": "tax_invoice"},
 "details": {"derived": {"invoice_date": "2026-08-03"}, "provenance": {"status": "low_confidence"}},
 "totals": {"provenance": {"status": "low_confidence"}},
 "line_items": [{"id": "line-1", "provenance": {"status": "extracted"}}]}`
	if _, err := s.pool.Exec(ctx, `INSERT INTO document_records (document_id, schema_version, record)
VALUES ($1, 1, $2)`, inv.ID, record); err != nil {
		t.Fatal(err)
	}
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	pd := mustDocument(t, s, p, me, "cbc.pdf")
	setInsight(t, s, pd.ID, "failed", nil)
	otherOrg, them := mustOtherOrg(t, s)
	theirs := mustCaseDocument(t, s, mustCase(t, s, otherOrg, them.ID, "Theirs"), them, "t.pdf")
	setInsight(t, s, theirs.ID, "needs_review", nil)

	queue, err := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Attention: true})
	if err != nil || len(queue) != 2 {
		t.Fatalf("attention = %+v, %v", queue, err)
	}
	var e DocumentEntry
	for _, q := range queue {
		if q.DocumentID == inv.ID {
			e = q
		}
	}
	if e.Domain != "finance" || e.CaseID == nil || *e.CaseID != c.ID || e.CaseName == nil ||
		*e.CaseName != "Sharma purchases" || e.PatientID != nil || e.PatientName != nil ||
		e.DocumentType == nil || *e.DocumentType != "tax_invoice" || e.DocumentDate == nil ||
		*e.DocumentDate != "2026-08-03" || e.Flagged != 2 {
		t.Errorf("invoice entry = %+v", e)
	}
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{CaseID: c.ID}); len(got) != 1 || got[0].DocumentID != inv.ID {
		t.Errorf("case filter = %+v", got)
	}
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Domain: "medical"}); len(got) != 1 || got[0].DocumentID != pd.ID ||
		got[0].PatientID == nil || *got[0].PatientID != p.ID || got[0].Domain != "medical" {
		t.Errorf("medical = %+v", got)
	}
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{Domain: "finance"}); len(got) != 1 || got[0].DocumentID != inv.ID {
		t.Errorf("finance = %+v", got)
	}
	if _, _, err := s.SoftDeleteCase(ctx, me.OrgID, c.ID, me.ID, time.Now(), nil); err != nil {
		t.Fatal(err)
	}
	if got, _ := s.ListDocuments(ctx, me.OrgID, DocumentFilter{}); len(got) != 1 || got[0].DocumentID != pd.ID {
		t.Errorf("after the case was deleted = %+v", got)
	}
}
