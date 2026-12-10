package db

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"
)

// Uploads to the organisation, the documents list's new filters and needs
// counts, and a person confirming or choosing a document's domain. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.

func orgUpload(t *testing.T, s *Store, orgID string, u *User, path, hint string) (*Document, error) {
	t.Helper()
	return s.CreateDocument(context.Background(), orgID, NewDocument{
		HintFolderID: hint, UploadedBy: u.ID, OriginalName: path,
		ContentType: "application/pdf", StoragePath: "/uploads/" + path, SHA256: fileHash(path),
	}, ev(orgID, u.ID, "document_uploaded"))
}

// routed stands in for the AI service's run of a document: its routing
// decision, the stored domain, a record and an ended status.
func routed(t *testing.T, s *Store, docID, by, outcome, status string) string {
	t.Helper()
	ctx := context.Background()
	var id string
	if err := s.pool.QueryRow(ctx, `
INSERT INTO decisions (document_id, kind, outcome, decided_by) VALUES ($1, 'route', $2, $3) RETURNING id`,
		docID, outcome, by).Scan(&id); err != nil {
		t.Fatal(err)
	}
	var domain *string
	if outcome != "undecided" && outcome != "mixed" {
		domain = &outcome
	}
	for _, q := range []struct {
		sql  string
		args []any
	}{
		{`UPDATE documents SET domain = $2 WHERE id = $1`, []any{docID, domain}},
		{`INSERT INTO insights (document_id, status) VALUES ($1, $2)
		  ON CONFLICT (document_id) DO UPDATE SET status = EXCLUDED.status`, []any{docID, status}},
		{`INSERT INTO document_records (document_id, schema_version, record) VALUES ($1, 1, '{"domain":"finance"}')
		  ON CONFLICT (document_id) DO NOTHING`, []any{docID}},
	} {
		if _, err := s.pool.Exec(ctx, q.sql, q.args...); err != nil {
			t.Fatal(err)
		}
	}
	return id
}

func TestAnUploadToTheOrganisationTakesOnlyItsOwnPatientFolderAsAHint(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	patient := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha Rao", Key: "asha rao"})

	doc, err := orgUpload(t, s, org, me, "a.pdf", patient.ID)
	if err != nil || doc == nil || *doc.OrgID != org || *doc.HintFolderID != patient.ID || doc.FolderID != nil ||
		doc.PatientID != "" || doc.Domain != "" {
		t.Fatalf("CreateDocument = %+v, %v", doc, err)
	}
	again, err := orgUpload(t, s, org, me, "a.pdf", "")
	if err != nil || again.DuplicateOf == nil || *again.DuplicateOf != doc.ID {
		t.Fatalf("a copy = %+v, %v", again, err)
	}
	events, _ := s.ListAuditEvents(ctx, org, AuditFilter{})
	byTarget := map[string]AuditEvent{}
	for _, e := range events {
		byTarget[*e.TargetID] = e
	}
	if d := byTarget[doc.ID].Details; d["hint"] != true || d["copy_of"] != nil {
		t.Errorf("first upload's audit = %+v", d)
	}
	if d := byTarget[again.ID].Details; d["hint"] != false || d["copy_of"] != doc.ID {
		t.Errorf("copy's audit = %+v", d)
	}

	otherOrg, them := mustOtherOrg(t, s)
	theirs := mustFolder(t, s, otherOrg, them.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha Rao", Key: "asha rao"})
	vendor := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Acme", Key: "acme"})
	label := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderCustom, Name: "Tax"})
	for name, hint := range map[string]string{"another organisation's": theirs.ID, "a vendor's": vendor.ID, "a custom": label.ID} {
		if got, err := orgUpload(t, s, org, me, "b.pdf", hint); !errors.Is(err, ErrHintFolder) || got != nil {
			t.Errorf("%s folder: %+v, %v", name, got, err)
		}
	}
	// A copy is the organisation's: the other organisation's same file isn't.
	if got, _ := orgUpload(t, s, otherOrg, them, "a.pdf", ""); got.DuplicateOf != nil {
		t.Errorf("a copy across organisations: %+v", got.DuplicateOf)
	}
}

func TestTheListShowsEachDocumentsFolderAndRouteAndWhatItNeeds(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	byModel, _ := orgUpload(t, s, org, me, "invoice.pdf", "")
	undecided, _ := orgUpload(t, s, org, me, "letter.pdf", "")
	byRule, _ := orgUpload(t, s, org, me, "lab.pdf", "")
	routed(t, s, byModel.ID, "model", "finance", "needs_review")
	routed(t, s, undecided.ID, "rule", "undecided", "needs_review")
	routed(t, s, byRule.ID, "rule", "medical", "checks_passed")
	folder := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha Rao", Key: "asha rao"})
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET folder_id = $2 WHERE id = $1`, byRule.ID, folder.ID); err != nil {
		t.Fatal(err)
	}
	p := mustPatient(t, s, org, me.ID, "SH-1")
	mustDocument(t, s, p, me, "old.pdf")

	ids := func(f DocumentFilter) map[string]DocumentEntry {
		t.Helper()
		got, err := s.ListDocuments(ctx, org, f)
		if err != nil {
			t.Fatal(err)
		}
		out := map[string]DocumentEntry{}
		for _, e := range got {
			out[e.DocumentID] = e
		}
		return out
	}
	all := ids(DocumentFilter{})
	if len(all) != 4 {
		t.Fatalf("all = %+v", all)
	}
	if e := all[byModel.ID]; e.Domain != "finance" || *e.RouteDecidedBy != "model" || *e.RouteOutcome != "finance" {
		t.Errorf("model's = %+v", e)
	}
	if e := all[undecided.ID]; e.Domain != "" || *e.RouteOutcome != "undecided" || e.FolderID != nil {
		t.Errorf("undecided = %+v", e)
	}
	if e := all[byRule.ID]; *e.FolderID != folder.ID || *e.FolderName != "Asha Rao" {
		t.Errorf("filed = %+v", e)
	}
	for f, want := range map[string]string{NeedsConfirm: byModel.ID, NeedsChoose: undecided.ID} {
		if got := ids(DocumentFilter{Needs: f}); len(got) != 1 || got[want].DocumentID != want {
			t.Errorf("needs %s = %+v", f, got)
		}
	}
	if got := ids(DocumentFilter{Needs: NeedsReview}); len(got) != 2 {
		t.Errorf("needs review = %+v", got)
	}
	if got := ids(DocumentFilter{FolderID: folder.ID}); len(got) != 1 || got[byRule.ID].DocumentID == "" {
		t.Errorf("folder = %+v", got)
	}
	if got := ids(DocumentFilter{Domain: "finance"}); len(got) != 1 {
		t.Errorf("finance = %+v", got)
	}
	if got := ids(DocumentFilter{Query: "LAB"}); len(got) != 1 || got[byRule.ID].DocumentID == "" {
		t.Errorf("q = %+v", got)
	}
	// A wildcard in the search is a character, not a pattern.
	if got := ids(DocumentFilter{Query: "%"}); len(got) != 0 {
		t.Errorf("q %% = %+v", got)
	}
	counts, err := s.CountNeeds(ctx, org)
	if err != nil || counts != (NeedsCounts{Confirm: 1, Choose: 1, Review: 2}) {
		t.Errorf("CountNeeds = %+v, %v", counts, err)
	}
	// A person's decision settles it.
	if _, err := s.ChooseDomain(ctx, org, undecided.ID, "other", me.ID, nil); err != nil {
		t.Fatal(err)
	}
	if counts, _ := s.CountNeeds(ctx, org); counts.Choose != 0 {
		t.Errorf("after choosing = %+v", counts)
	}
	// An exact copy names the first upload; the first names none.
	copied, err := s.CreateDocument(ctx, org, NewDocument{
		UploadedBy: me.ID, OriginalName: "lab copy.pdf", ContentType: "application/pdf",
		StoragePath: "/uploads/lab copy.pdf", SHA256: fileHash("lab.pdf"),
	}, ev(org, me.ID, "document_uploaded"))
	if err != nil {
		t.Fatal(err)
	}
	all = ids(DocumentFilter{})
	if e := all[copied.ID]; e.DuplicateOf == nil || *e.DuplicateOf != byRule.ID {
		t.Errorf("copy = %+v", e)
	}
	if e := all[byRule.ID]; e.DuplicateOf != nil {
		t.Errorf("first = %+v", e)
	}
}

func TestConfirmingTheModelsDomainIsOneWriteWithItsAudit(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	doc, _ := orgUpload(t, s, org, me, "invoice.pdf", "")
	modelID := routed(t, s, doc.ID, "model", "finance", "needs_review")
	rec, err := s.GetDocumentRecord(ctx, org, doc.ID)
	if err != nil || rec == nil {
		t.Fatalf("GetDocumentRecord = %+v, %v", rec, err)
	}
	confirm := DomainConfirmation{Record: json.RawMessage(`{"domain":"finance","confirmed":true}`), HTML: "<p>ok</p>",
		EndState: "checks_passed", RecordUpdatedAt: rec.UpdatedAt, ActorID: me.ID,
		DecisionID: "0b1e4c2a-1111-4222-8333-444455556666"}

	// A record that changed since it was read is refused, and nothing written.
	stale := confirm
	stale.RecordUpdatedAt = rec.UpdatedAt.Add(-time.Second)
	if _, err := s.ConfirmDomain(ctx, org, doc.ID, stale, ev(org, me.ID, "document_domain_confirmed")); !errors.Is(err, ErrReviewConflict) {
		t.Fatalf("stale: %v", err)
	}
	if trail, _ := s.ListDecisions(ctx, org, doc.ID); len(trail) != 1 {
		t.Fatalf("a refused confirmation wrote a decision: %+v", trail)
	}

	id, err := s.ConfirmDomain(ctx, org, doc.ID, confirm, ev(org, me.ID, "document_domain_confirmed"))
	if err != nil || id == nil || *id != confirm.DecisionID {
		t.Fatalf("ConfirmDomain = %v, %v", id, err)
	}
	trail, err := s.ListDecisions(ctx, org, doc.ID)
	if err != nil || len(trail) != 2 {
		t.Fatalf("trail = %+v, %v", trail, err)
	}
	last := trail[1]
	if last.DecidedBy != "user" || last.Outcome != "finance" || *last.Supersedes != modelID || *last.ActorID != me.ID ||
		*last.ActorName != "Dr me@hospital.test" || string(last.Evidence) != `{"source": "confirmed"}` {
		t.Errorf("decision = %+v (%s)", last, last.Evidence)
	}
	ins, _ := s.GetInsightByDocumentID(ctx, org, doc.ID)
	if ins.Status != "checks_passed" || ins.HTMLInsights != "<p>ok</p>" {
		t.Errorf("insight = %+v", ins)
	}
	events, _ := s.ListAuditEvents(ctx, org, AuditFilter{})
	if e := events[0]; e.Action != "document_domain_confirmed" || e.Details["decision_id"] != *id || e.Details["domain"] != "finance" {
		t.Errorf("audit = %+v", e)
	}
	// Once confirmed, the latest decision is a person's.
	if _, err := s.ConfirmDomain(ctx, org, doc.ID, confirm, nil); !errors.Is(err, ErrDomainConflict) {
		t.Errorf("confirm again: %v", err)
	}
	// Not another organisation's document.
	otherOrg, _ := mustOtherOrg(t, s)
	if id, err := s.ConfirmDomain(ctx, otherOrg, doc.ID, confirm, nil); id != nil || err != nil {
		t.Errorf("another organisation: %v %v", id, err)
	}
	if trail, _ := s.ListDecisions(ctx, otherOrg, doc.ID); trail != nil {
		t.Errorf("another organisation's trail = %+v", trail)
	}
}

func TestChoosingADomainClearsTheFolderAndIsRefusedWhileProcessing(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	doc, _ := orgUpload(t, s, org, me, "scan.pdf", "")
	first := routed(t, s, doc.ID, "rule", "medical", "checks_passed")
	folder := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha Rao", Key: "asha rao"})
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET folder_id = $2, placed = true WHERE id = $1`, doc.ID, folder.ID); err != nil {
		t.Fatal(err)
	}

	id, err := s.ChooseDomain(ctx, org, doc.ID, "finance", me.ID, ev(org, me.ID, "document_domain_changed"))
	if err != nil || id == nil {
		t.Fatalf("ChooseDomain = %v, %v", id, err)
	}
	got, _ := s.GetDocument(ctx, org, doc.ID)
	if got.Domain != "finance" || got.FolderID != nil || got.Placed {
		t.Errorf("document = %+v", got)
	}
	trail, _ := s.ListDecisions(ctx, org, doc.ID)
	if last := trail[len(trail)-1]; last.Outcome != "finance" || *last.Supersedes != first || string(last.Evidence) != `{"source": "chosen"}` {
		t.Errorf("decision = %+v", last)
	}
	events, _ := s.ListAuditEvents(ctx, org, AuditFilter{})
	if e := events[0]; e.Action != "document_domain_changed" || e.Details["from"] != "medical" ||
		e.Details["to"] != "finance" || e.Details["decision_id"] != *id {
		t.Errorf("audit = %+v", e)
	}

	if _, err := s.pool.Exec(ctx, `UPDATE insights SET status = 'processing' WHERE document_id = $1`, doc.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := s.ChooseDomain(ctx, org, doc.ID, "other", me.ID, nil); !errors.Is(err, ErrDomainConflict) {
		t.Errorf("while processing: %v", err)
	}
	// A patient's document keeps its owner's domain.
	p := mustPatient(t, s, org, me.ID, "SH-1")
	old := mustDocument(t, s, p, me, "old.pdf")
	if _, err := s.ChooseDomain(ctx, org, old.ID, "finance", me.ID, nil); !errors.Is(err, ErrDomainConflict) {
		t.Errorf("a patient's document: %v", err)
	}
}
