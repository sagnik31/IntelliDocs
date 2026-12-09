package db

import (
	"context"
	"errors"
	"testing"
	"time"
)

// A person moving documents and merging, splitting and deleting folders.
// See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

func filed(t *testing.T, s *Store, docID, folderID string) {
	t.Helper()
	if _, err := s.pool.Exec(context.Background(), `UPDATE documents SET folder_id = $2 WHERE id = $1`,
		docID, folderID); err != nil {
		t.Fatal(err)
	}
}

func folderOf(t *testing.T, s *Store, docID string) (string, bool) {
	t.Helper()
	var folder string
	var placed bool
	if err := s.pool.QueryRow(context.Background(),
		`SELECT COALESCE(folder_id::text, ''), placed FROM documents WHERE id = $1`, docID).Scan(&folder, &placed); err != nil {
		t.Fatal(err)
	}
	return folder, placed
}

func systemFolder(t *testing.T, s *Store, orgID string) *Folder {
	t.Helper()
	var id string
	if err := s.pool.QueryRow(context.Background(), `INSERT INTO folders (org_id, kind, system_key, name)
		VALUES ($1, 'system', 'unassigned', 'Unassigned') RETURNING id`, orgID).Scan(&id); err != nil {
		t.Fatal(err)
	}
	f, _ := s.GetFolder(context.Background(), orgID, id)
	return f
}

func refused(t *testing.T, err error, what string) {
	t.Helper()
	var fe *FolderRuleError
	if !errors.As(err, &fe) {
		t.Errorf("%s: err = %v, want a refusal", what, err)
	}
}

func TestADocumentIsMovedIntoAFolderOfItsDomainWithAPersonsDecision(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	unassigned := systemFolder(t, s, org)
	_ = unassigned
	asha := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha Rao", Key: "asha rao"})
	vendor := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Kaveri", Key: "kaveri"})
	custom := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderCustom, Name: "Tax 2026"})
	doc, _ := orgUpload(t, s, org, me, "a.pdf", "")
	routed(t, s, doc.ID, "rule", "medical", "needs_review")
	filed(t, s, doc.ID, unassigned.ID)
	if _, err := s.pool.Exec(ctx, `INSERT INTO decisions (document_id, kind, outcome, target_id, decided_by)
		VALUES ($1, 'file', 'unassigned', $2, 'rule')`, doc.ID, unassigned.ID); err != nil {
		t.Fatal(err)
	}

	for what, target := range map[string]string{"another domain": vendor.ID, "a custom folder": custom.ID, "a system folder": unassigned.ID} {
		_, err := s.MoveDocument(ctx, org, MoveRequest{DocumentID: doc.ID, FolderID: target, ActorID: me.ID}, ev(org, me.ID, "document_moved"))
		refused(t, err, what)
	}
	if f, placed := folderOf(t, s, doc.ID); f != unassigned.ID || placed {
		t.Fatalf("a refused move changed the document: %s %v", f, placed)
	}
	// Another organisation's folder is no folder.
	otherOrg, them := mustOtherOrg(t, s)
	theirs := mustFolder(t, s, otherOrg, them.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "X", Key: "x"})
	if id, err := s.MoveDocument(ctx, org, MoveRequest{DocumentID: doc.ID, FolderID: theirs.ID}, nil); id != nil || err != nil {
		t.Errorf("into another organisation's folder = %v, %v", id, err)
	}

	resolved := &Resolution{Record: []byte(`{"domain":"medical","resolved":true}`), HTML: "<p>ok</p>", EndState: "checks_passed"}
	if err := s.pool.QueryRow(ctx, `SELECT updated_at FROM document_records WHERE document_id = $1`, doc.ID).
		Scan(&resolved.RecordUpdatedAt); err != nil {
		t.Fatal(err)
	}
	e := ev(org, me.ID, "document_moved")
	id, err := s.MoveDocument(ctx, org, MoveRequest{DocumentID: doc.ID, FolderID: asha.ID, ActorID: me.ID, Resolved: resolved}, e)
	if err != nil || id == nil {
		t.Fatalf("move = %v, %v", id, err)
	}
	if f, placed := folderOf(t, s, doc.ID); f != asha.ID || !placed {
		t.Errorf("after the move: %s %v", f, placed)
	}
	var status string
	_ = s.pool.QueryRow(ctx, `SELECT status FROM insights WHERE document_id = $1`, doc.ID).Scan(&status)
	if status != "checks_passed" {
		t.Errorf("the resolved end state wasn't stored: %s", status)
	}
	var kind, outcome, target, by, source string
	var supersedes bool
	if err := s.pool.QueryRow(ctx, `SELECT kind, outcome, target_id, decided_by, evidence ->> 'source', supersedes IS NOT NULL
		FROM decisions WHERE id = $1`, *id).Scan(&kind, &outcome, &target, &by, &source, &supersedes); err != nil {
		t.Fatal(err)
	}
	if kind != "file" || outcome != "folder" || target != asha.ID || by != "user" || source != "moved" || !supersedes {
		t.Errorf("decision = %s %s %s %s %s %v", kind, outcome, target, by, source, supersedes)
	}
	all, _ := s.ListAuditEvents(ctx, org, AuditFilter{})
	var events []AuditEvent
	for _, e := range all {
		if e.Action == "document_moved" {
			events = append(events, e)
		}
	}
	if len(events) != 1 || events[0].Details["from_folder"] != unassigned.ID || events[0].Details["to_folder"] != asha.ID {
		t.Errorf("audit = %+v", events)
	}
	_, err = s.MoveDocument(ctx, org, MoveRequest{DocumentID: doc.ID, FolderID: asha.ID, ActorID: me.ID}, nil)
	refused(t, err, "into the folder it is in")
}

func TestAFailedAuditWriteUndoesAMove(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	asha := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha Rao", Key: "asha rao"})
	doc, _ := orgUpload(t, s, org, me, "a.pdf", "")
	routed(t, s, doc.ID, "rule", "medical", "checks_passed")
	bad := ev(org, me.ID, "Not An Action")
	if _, err := s.MoveDocument(ctx, org, MoveRequest{DocumentID: doc.ID, FolderID: asha.ID, ActorID: me.ID}, bad); err == nil {
		t.Fatal("a bad audit row was written")
	}
	if f, _ := folderOf(t, s, doc.ID); f != "" {
		t.Error("the move stayed after its audit write failed")
	}
	var n int
	_ = s.pool.QueryRow(ctx, `SELECT count(*) FROM decisions WHERE document_id = $1 AND kind = 'file'`, doc.ID).Scan(&n)
	if n != 0 {
		t.Error("the decision stayed after its audit write failed")
	}
}

func TestMergingMovesDocumentsAndNamesAndKeepsTheSurvivorsDetails(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	a := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Lotus Print House", Key: "lotus print house"})
	b := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Lotus Print House Traders", Key: "lotus print house traders"})
	patient := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha", Key: "asha"})
	c1 := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderCustom, Name: "One"})
	c2 := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderCustom, Name: "Two"})
	sys := systemFolder(t, s, org)
	d1, _ := orgUpload(t, s, org, me, "1.pdf", "")
	d2, _ := orgUpload(t, s, org, me, "2.pdf", "")
	for _, d := range []*Document{d1, d2} {
		routed(t, s, d.ID, "rule", "finance", "checks_passed")
		filed(t, s, d.ID, b.ID)
	}
	now := time.Now()
	for what, pair := range map[string][2]string{
		"another domain": {b.ID, patient.ID}, "another kind": {b.ID, c1.ID}, "a system folder": {sys.ID, b.ID}, "itself": {b.ID, b.ID},
	} {
		_, err := s.MergeFolders(ctx, org, pair[0], pair[1], me.ID, now, nil)
		refused(t, err, what)
	}
	effect, err := s.MergeFolders(ctx, org, b.ID, a.ID, me.ID, now, ev(org, me.ID, "folder_merged"))
	if err != nil || effect == nil || effect.Documents != 2 || effect.Names != 1 {
		t.Fatalf("merge = %+v, %v", effect, err)
	}
	for _, d := range []*Document{d1, d2} {
		if f, placed := folderOf(t, s, d.ID); f != a.ID || !placed {
			t.Errorf("document after the merge: %s %v", f, placed)
		}
		var n int
		_ = s.pool.QueryRow(ctx, `SELECT count(*) FROM decisions WHERE document_id = $1 AND kind = 'file' AND decided_by = 'user'
			AND target_id = $2`, d.ID, a.ID).Scan(&n)
		if n != 1 {
			t.Errorf("no person's filing decision for a merged document")
		}
	}
	if gone, _ := s.GetFolder(ctx, org, b.ID); gone != nil {
		t.Error("the merged folder is still live")
	}
	names, _ := s.ListFolderNames(ctx, org, a.ID)
	if len(names) != 2 {
		t.Errorf("names after the merge = %+v", names)
	}
	// Custom folders: the union of members.
	if _, _, err := s.AddFolderDocuments(ctx, org, c1.ID, []string{d1.ID}, me.ID, nil); err != nil {
		t.Fatal(err)
	}
	if _, _, err := s.AddFolderDocuments(ctx, org, c2.ID, []string{d1.ID, d2.ID}, me.ID, nil); err != nil {
		t.Fatal(err)
	}
	effect, err = s.MergeFolders(ctx, org, c2.ID, c1.ID, me.ID, now, ev(org, me.ID, "folder_merged"))
	if err != nil || effect.Documents != 1 {
		t.Fatalf("custom merge = %+v, %v", effect, err)
	}
	page, _ := s.ListDocuments(ctx, org, DocumentFilter{FolderID: c1.ID})
	if len(page) != 2 {
		t.Errorf("custom folder after the merge holds %d", len(page))
	}
}

func TestSplittingMakesANewFolderWithTheChosenDocumentsAndNames(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	a := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Arjun", Key: "arjun"})
	if _, err := s.AddFolderName(ctx, org, a.ID, "arjun menon", "Arjun Menon", me.ID, nil); err != nil {
		t.Fatal(err)
	}
	d1, _ := orgUpload(t, s, org, me, "1.pdf", "")
	d2, _ := orgUpload(t, s, org, me, "2.pdf", "")
	elsewhere, _ := orgUpload(t, s, org, me, "3.pdf", "")
	for _, d := range []*Document{d1, d2, elsewhere} {
		routed(t, s, d.ID, "rule", "medical", "checks_passed")
	}
	filed(t, s, d1.ID, a.ID)
	filed(t, s, d2.ID, a.ID)

	_, _, err := s.SplitFolder(ctx, org, SplitRequest{FolderID: a.ID, Name: "Arjun Mehta", DocumentIDs: []string{elsewhere.ID}}, nil)
	refused(t, err, "a document not in the folder")
	_, _, err = s.SplitFolder(ctx, org, SplitRequest{FolderID: a.ID, Name: "Arjun Mehta", DocumentIDs: []string{d2.ID}, Keys: []string{"nobody"}}, nil)
	refused(t, err, "a name the folder doesn't hold")
	_, _, err = s.SplitFolder(ctx, org, SplitRequest{FolderID: a.ID, Name: "Arjun Mehta"}, nil)
	refused(t, err, "no documents")

	f, effect, err := s.SplitFolder(ctx, org, SplitRequest{FolderID: a.ID, Name: "Arjun Menon",
		DocumentIDs: []string{d2.ID}, Keys: []string{"arjun menon"}, ActorID: me.ID}, ev(org, me.ID, "folder_split"))
	if err != nil || f == nil || effect.Documents != 1 || effect.Names != 1 || *f.Domain != "medical" || f.Kind != FolderEntity {
		t.Fatalf("split = %+v %+v, %v", f, effect, err)
	}
	if got, placed := folderOf(t, s, d2.ID); got != f.ID || !placed {
		t.Errorf("split document: %s %v", got, placed)
	}
	if got, _ := folderOf(t, s, d1.ID); got != a.ID {
		t.Error("an unchosen document moved")
	}
	names, _ := s.ListFolderNames(ctx, org, f.ID)
	if len(names) != 1 || names[0].Key != "arjun menon" {
		t.Errorf("names moved = %+v", names)
	}
	// A failed split leaves nothing behind.
	if all, _ := s.ListFolders(ctx, org, FolderEntity, "medical"); len(all) != 2 {
		t.Errorf("entity folders = %d, want 2", len(all))
	}
}

func TestDeletingAFolderFollowsItsKindsRule(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	now := time.Now()
	full := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha", Key: "asha"})
	empty := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Ravi", Key: "ravi"})
	custom := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderCustom, Name: "Tax"})
	sys := systemFolder(t, s, org)
	doc, _ := orgUpload(t, s, org, me, "a.pdf", "")
	routed(t, s, doc.ID, "rule", "medical", "checks_passed")
	filed(t, s, doc.ID, full.ID)
	if _, _, err := s.AddFolderDocuments(ctx, org, custom.ID, []string{doc.ID}, me.ID, nil); err != nil {
		t.Fatal(err)
	}
	_, err := s.DeleteFolder(ctx, org, sys.ID, me.ID, now, nil)
	refused(t, err, "a system folder")
	_, err = s.DeleteFolder(ctx, org, full.ID, me.ID, now, nil)
	refused(t, err, "an entity folder with documents")
	for _, id := range []string{empty.ID, custom.ID} {
		if ok, err := s.DeleteFolder(ctx, org, id, me.ID, now, ev(org, me.ID, "folder_deleted")); !ok || err != nil {
			t.Errorf("delete %s = %v, %v", id, ok, err)
		}
	}
	// The deleted entity folder's name may file elsewhere now.
	again := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Ravi K", Key: "ravi"})
	if again == nil {
		t.Error("a deleted folder's name still holds its key")
	}
	if d, _ := s.GetDocument(ctx, org, doc.ID); d == nil {
		t.Error("deleting a custom folder deleted its document")
	}
}
