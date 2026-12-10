package db

import (
	"context"
	"errors"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
)

// newModelDocument inserts a document of the new model (no patient or
// case; its organisation), filed into folder when one is given.
func newModelDocument(t *testing.T, s *Store, orgID, uploader, path string, domain, folder *string) string {
	t.Helper()
	var id string
	if err := s.pool.QueryRow(context.Background(), `
INSERT INTO documents (org_id, uploaded_by, original_name, content_type, storage_path, sha256, domain, folder_id)
VALUES ($1, $2, 'scan.pdf', 'application/pdf', $3, $4, $5, $6) RETURNING id`,
		orgID, uploader, path, fileHash(path), domain, folder).Scan(&id); err != nil {
		t.Fatal(err)
	}
	return id
}

func mustFolder(t *testing.T, s *Store, orgID, by string, nf NewFolder) *Folder {
	t.Helper()
	f, err := s.CreateFolder(context.Background(), orgID, by, nf, nil)
	if err != nil || f == nil {
		t.Fatalf("CreateFolder(%+v) = %+v, %v", nf, f, err)
	}
	return f
}

func checkViolation(t *testing.T, what string, err error) {
	t.Helper()
	var pe *pgconn.PgError
	if !errors.As(err, &pe) || (pe.Code != "23514" && pe.Code != "P0001" && pe.Code != "23503") {
		t.Errorf("%s: err = %v, want a check refusal", what, err)
	}
}

// Folders, their names and members stay in their organisation; each write
// carries its audit row with the folder named. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
func TestFoldersStayInTheOrganisation(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	age := 42
	patient, err := s.CreateFolder(ctx, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha Rao",
		Key: "asha rao", Details: FolderDetails{AgeYears: &age, Sex: strPtr("F")}}, ev(org, me.ID, "folder_created"))
	if err != nil || patient.Kind != FolderEntity || *patient.Domain != "medical" || *patient.AgeYears != 42 {
		t.Fatalf("CreateFolder = %+v, %v", patient, err)
	}
	custom := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderCustom, Name: "Tax 2026"})

	// The audit row names the folder, and its details hold no name.
	events, err := s.ListAuditEvents(ctx, org, AuditFilter{})
	if err != nil || len(events) != 1 || events[0].FolderID == nil || *events[0].FolderID != patient.ID ||
		*events[0].TargetID != patient.ID {
		t.Fatalf("audit = %+v, %v", events, err)
	}

	names, err := s.ListFolderNames(ctx, org, patient.ID)
	if err != nil || len(names) != 1 || names[0].Key != "asha rao" || names[0].Name != "Asha Rao" {
		t.Fatalf("ListFolderNames = %+v, %v", names, err)
	}
	// One key files into one folder.
	_, err = s.CreateFolder(ctx, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "ASHA RAO",
		Key: "asha rao"}, ev(org, me.ID, "folder_created"))
	var taken *NameTakenError
	if !errors.As(err, &taken) || taken.FolderID != patient.ID {
		t.Fatalf("a taken key: err = %v", err)
	}
	if list, _ := s.ListFolders(ctx, org, FolderEntity, "medical"); len(list) != 1 {
		t.Errorf("the refused folder was created: %+v", list)
	}
	if found, err := s.AddFolderName(ctx, org, patient.ID, "a rao", "A Rao", me.ID, nil); !found || err != nil {
		t.Errorf("AddFolderName = %v, %v", found, err)
	}
	other := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Ravi", Key: "ravi"})
	if _, err := s.AddFolderName(ctx, org, other.ID, "a rao", "A Rao", me.ID, nil); !errors.As(err, &taken) || taken.FolderID != patient.ID {
		t.Errorf("a key filing elsewhere: err = %v", err)
	}
	// The same key in the other domain is another vendor's, not a clash.
	if _, err := s.CreateFolder(ctx, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Asha Rao",
		Key: "asha rao"}, nil); err != nil {
		t.Errorf("the same key in finance: %v", err)
	}
	if removed, err := s.RemoveFolderName(ctx, org, patient.ID, "a rao", nil); !removed || err != nil {
		t.Errorf("RemoveFolderName = %v, %v", removed, err)
	}

	// Documents: one filed into the patient folder, two labelled.
	filed := newModelDocument(t, s, org, me.ID, "a.pdf", strPtr("medical"), &patient.ID)
	bill := newModelDocument(t, s, org, me.ID, "b.pdf", strPtr("finance"), nil)
	setInsight(t, s, filed, "needs_review", nil)
	found, added, err := s.AddFolderDocuments(ctx, org, custom.ID, []string{filed, bill, filed}, me.ID, ev(org, me.ID, "document_labelled"))
	if !found || added != 2 || err != nil {
		t.Fatalf("AddFolderDocuments = %v, %d, %v", found, added, err)
	}
	list, err := s.ListFolders(ctx, org, "", "")
	if err != nil {
		t.Fatal(err)
	}
	counts := map[string][2]int{}
	for _, f := range list {
		counts[f.ID] = [2]int{*f.Documents, *f.Attention}
	}
	if counts[patient.ID] != [2]int{1, 1} || counts[custom.ID] != [2]int{2, 1} || counts[other.ID] != [2]int{0, 0} {
		t.Errorf("counts = %v", counts)
	}
	got, err := s.GetDocument(ctx, org, filed)
	if err != nil || got == nil || got.FolderID == nil || *got.FolderID != patient.ID || got.Domain != "medical" ||
		got.OrgID == nil || *got.OrgID != org || got.PatientID != "" {
		t.Fatalf("GetDocument = %+v, %v", got, err)
	}
	if removed, err := s.RemoveFolderDocument(ctx, org, custom.ID, bill, nil); !removed || err != nil {
		t.Errorf("RemoveFolderDocument = %v, %v", removed, err)
	}

	// Update and delete.
	name := "Asha R."
	upd, err := s.UpdateFolder(ctx, org, patient.ID, FolderUpdate{Name: &name}, nil)
	if err != nil || upd.Name != name || *upd.AgeYears != 42 {
		t.Fatalf("UpdateFolder(name) = %+v, %v", upd, err)
	}
	upd, err = s.UpdateFolder(ctx, org, patient.ID, FolderUpdate{Details: &FolderDetails{MRN: strPtr("SH-1")}}, nil)
	if err != nil || upd.AgeYears != nil || *upd.MRN != "SH-1" || upd.Name != name {
		t.Fatalf("UpdateFolder(details) = %+v, %v", upd, err)
	}
	if ok, err := s.SoftDeleteFolder(ctx, org, custom.ID, me.ID, time.Now(), nil); !ok || err != nil {
		t.Errorf("SoftDeleteFolder = %v, %v", ok, err)
	}
	if f, _ := s.GetFolder(ctx, org, custom.ID); f != nil {
		t.Error("a deleted folder is still found")
	}

	// Another organisation finds and changes nothing.
	otherOrg, them := mustOtherOrg(t, s)
	if f, _ := s.GetFolder(ctx, otherOrg, patient.ID); f != nil {
		t.Error("another organisation read the folder")
	}
	if list, _ := s.ListFolders(ctx, otherOrg, "", ""); len(list) != 0 {
		t.Errorf("another organisation lists %+v", list)
	}
	if f, err := s.UpdateFolder(ctx, otherOrg, patient.ID, FolderUpdate{Name: &name}, nil); f != nil || err != nil {
		t.Errorf("another organisation renamed it: %+v, %v", f, err)
	}
	if ok, _ := s.SoftDeleteFolder(ctx, otherOrg, patient.ID, them.ID, time.Now(), nil); ok {
		t.Error("another organisation deleted it")
	}
	if found, _ := s.AddFolderName(ctx, otherOrg, patient.ID, "x", "X", them.ID, nil); found {
		t.Error("another organisation added a name")
	}
	if names, _ := s.ListFolderNames(ctx, otherOrg, patient.ID); len(names) != 0 {
		t.Error("another organisation read the names")
	}
	if removed, _ := s.RemoveFolderName(ctx, otherOrg, patient.ID, "asha rao", nil); removed {
		t.Error("another organisation removed a name")
	}
	theirs := mustFolder(t, s, otherOrg, them.ID, NewFolder{Kind: FolderCustom, Name: "Mine"})
	if _, added, _ := s.AddFolderDocuments(ctx, otherOrg, theirs.ID, []string{filed}, them.ID, nil); added != 0 {
		t.Error("another organisation labelled our document")
	}
	if found, _, _ := s.AddFolderDocuments(ctx, otherOrg, custom.ID, []string{filed}, them.ID, nil); found {
		t.Error("another organisation used our folder")
	}
	if got, _ := s.GetDocument(ctx, otherOrg, filed); got != nil {
		t.Error("another organisation read the new-model document")
	}
}

// The schema refuses what the model forbids.
func TestTheFolderChecks(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	age := 30
	dob := time.Date(1990, 1, 1, 0, 0, 0, 0, time.UTC)
	for what, nf := range map[string]NewFolder{
		"patient details on a vendor":     {Kind: FolderEntity, Domain: "finance", Name: "Acme", Details: FolderDetails{MRN: strPtr("X")}},
		"a GSTIN on a patient":            {Kind: FolderEntity, Domain: "medical", Name: "Asha", Details: FolderDetails{GSTIN: strPtr("29ABCDE1234F1Z5")}},
		"details on a custom folder":      {Kind: FolderCustom, Name: "Tax", Details: FolderDetails{Sex: strPtr("F")}},
		"both a birth date and an age":    {Kind: FolderEntity, Domain: "medical", Name: "Asha", Details: FolderDetails{DateOfBirth: &dob, AgeYears: &age}},
		"an entity folder with no domain": {Kind: FolderEntity, Name: "Who"},
		"a custom folder with a domain":   {Kind: FolderCustom, Domain: "finance", Name: "Bills"},
		"a system folder with no key":     {Kind: FolderSystem, Name: "Unassigned"},
		"a blank name":                    {Kind: FolderCustom, Name: " Tax"},
		"a lower-case GSTIN":              {Kind: FolderEntity, Domain: "finance", Name: "Acme", Details: FolderDetails{GSTIN: strPtr("29abcde1234f1z5")}},
	} {
		_, err := s.CreateFolder(ctx, org, me.ID, nf, nil)
		checkViolation(t, what, err)
	}

	// One system folder of each key per organisation.
	if _, err := s.pool.Exec(ctx, `INSERT INTO folders (org_id, kind, system_key, name) VALUES ($1, 'system', 'unassigned', 'Unassigned')`, org); err != nil {
		t.Fatal(err)
	}
	_, err := s.pool.Exec(ctx, `INSERT INTO folders (org_id, kind, system_key, name) VALUES ($1, 'system', 'unassigned', 'Unassigned')`, org)
	var pe *pgconn.PgError
	if !errors.As(err, &pe) || pe.Code != "23505" {
		t.Errorf("a second Unassigned: %v", err)
	}

	// Only a custom folder has members.
	entity := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "medical", Name: "Asha", Key: "asha"})
	doc := newModelDocument(t, s, org, me.ID, "a.pdf", nil, nil)
	_, err = s.pool.Exec(ctx, `INSERT INTO folder_documents (folder_id, document_id) VALUES ($1, $2)`, entity.ID, doc)
	checkViolation(t, "a member of an entity folder", err)
	// A filing name needs an entity folder of the same domain.
	_, err = s.pool.Exec(ctx, `INSERT INTO folder_names (folder_id, org_id, domain, key, name) VALUES ($1, $2, 'finance', 'k', 'K')`, entity.ID, org)
	checkViolation(t, "a finance name on a medical folder", err)

	// A document is of one model: an organisation or an owner, never both
	// or neither; the new columns only on a new-model document.
	p := mustPatient(t, s, org, me.ID, "SH-1")
	for what, q := range map[string]string{
		"both models": `INSERT INTO documents (patient_id, org_id, original_name, content_type, storage_path)
		                VALUES ('` + p.ID + `', '` + org + `', 'x', 'application/pdf', 'x')`,
		"neither model": `INSERT INTO documents (original_name, content_type, storage_path) VALUES ('x', 'application/pdf', 'x')`,
		"a folder on an old-model document": `INSERT INTO documents (patient_id, folder_id, original_name, content_type, storage_path)
		                VALUES ('` + p.ID + `', '` + entity.ID + `', 'x', 'application/pdf', 'x')`,
		"an unknown domain": `INSERT INTO documents (org_id, domain, original_name, content_type, storage_path)
		                VALUES ('` + org + `', 'legal', 'x', 'application/pdf', 'x')`,
	} {
		_, err := s.pool.Exec(ctx, q)
		checkViolation(t, what, err)
	}
}

// document_owners covers both models: an old-model document keeps its
// patient's or case's organisation and domain; a new-model one has its
// own, its routed domain (null until routed) and its folder.
func TestDocumentOwnersCoversBothModels(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	p := mustPatient(t, s, org, me.ID, "SH-1")
	pd := mustDocument(t, s, p, me, "p.pdf")
	c := mustCase(t, s, org, me.ID, "Home")
	cd := mustCaseDocument(t, s, c, me, "c.pdf")
	f := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Acme", Key: "acme"})
	routed := newModelDocument(t, s, org, me.ID, "n.pdf", strPtr("finance"), &f.ID)
	unrouted := newModelDocument(t, s, org, me.ID, "u.pdf", nil, nil)

	type owner struct{ org, domain, folder string }
	want := map[string]owner{
		pd.ID:    {org, "medical", ""},
		cd.ID:    {org, "finance", ""},
		routed:   {org, "finance", f.ID},
		unrouted: {org, "", ""},
	}
	for id, w := range want {
		var got owner
		if err := s.pool.QueryRow(ctx, `
SELECT org_id::text, COALESCE(domain, ''), COALESCE(folder_id::text, '') FROM document_owners WHERE document_id = $1`, id).
			Scan(&got.org, &got.domain, &got.folder); err != nil {
			t.Fatal(err)
		}
		if got != w {
			t.Errorf("%s: owners = %+v, want %+v", id, got, w)
		}
	}
	// A decision's target is a folder.
	_, err := s.pool.Exec(ctx, `INSERT INTO decisions (document_id, kind, outcome, target_id, decided_by)
	VALUES ($1, 'file', 'folder', gen_random_uuid(), 'rule')`, routed)
	if err == nil || !strings.Contains(err.Error(), "decisions_target_id_fkey") {
		t.Errorf("a decision naming no folder: %v", err)
	}
}

// A folder's summary page is cleared when a document moves into or out of
// the folder, when one of its documents is deleted, and when the folder is
// deleted (which also stops a build under way); GetFolderSummary reads an
// entity folder of the organisation only.
func TestAFolderSummaryIsClearedByWhatChangesIt(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	org := me.OrgID
	a := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Acme", Key: "acme"})
	b := mustFolder(t, s, org, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: "Lotus", Key: "lotus"})
	doc := newModelDocument(t, s, org, me.ID, "a.pdf", strPtr("finance"), &a.ID)
	built := func(id, status string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, `
INSERT INTO folder_summaries (folder_id, html, status) VALUES ($1, 'page', $2)
ON CONFLICT (folder_id) DO UPDATE SET html = 'page', status = $2, rerun_requested = false`, id, status); err != nil {
			t.Fatal(err)
		}
	}
	page := func(id string) (*string, string, bool) {
		t.Helper()
		var html *string
		var status string
		var rerun bool
		if err := s.pool.QueryRow(ctx, `SELECT html, status, rerun_requested FROM folder_summaries WHERE folder_id = $1`,
			id).Scan(&html, &status, &rerun); err != nil {
			t.Fatal(err)
		}
		return html, status, rerun
	}
	built(a.ID, "completed")
	built(b.ID, "processing")
	if got, err := s.GetFolderSummary(ctx, org, a.ID); err != nil || got.HTML == nil || *got.HTML != "page" {
		t.Fatalf("GetFolderSummary = %+v, %v", got, err)
	}
	other, err := s.CreateOrganization(ctx, "Another Hospital")
	if err != nil {
		t.Fatal(err)
	}
	if got, _ := s.GetFolderSummary(ctx, other.ID, a.ID); got.Status != nil {
		t.Errorf("another organisation read it: %+v", got)
	}

	if _, err := s.pool.Exec(ctx, `UPDATE documents SET folder_id = $1 WHERE id = $2`, b.ID, doc); err != nil {
		t.Fatal(err)
	}
	if html, _, _ := page(a.ID); html != nil {
		t.Error("the folder moved out of kept its page")
	}
	if html, status, rerun := page(b.ID); html != nil || status != "processing" || !rerun {
		t.Errorf("the folder moved into: %v %s %v", html, status, rerun)
	}
	if st, err := s.FolderStatuses(ctx, org, b.ID); err != nil || st[doc] != "not_started" || len(st) != 1 {
		t.Errorf("FolderStatuses = %v, %v", st, err)
	}

	built(b.ID, "completed")
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET deleted_at = now() WHERE id = $1`, doc); err != nil {
		t.Fatal(err)
	}
	if html, _, _ := page(b.ID); html != nil {
		t.Error("a deleted document's folder kept its page")
	}

	built(b.ID, "processing")
	if _, err := s.SoftDeleteFolder(ctx, org, b.ID, me.ID, time.Now(), nil); err != nil {
		t.Fatal(err)
	}
	if html, status, rerun := page(b.ID); html != nil || status != "completed" || rerun {
		t.Errorf("a deleted folder: %v %s %v", html, status, rerun)
	}
	if got, _ := s.GetFolderSummary(ctx, org, b.ID); got.Status != nil {
		t.Errorf("a deleted folder's summary was read: %+v", got)
	}
}

func TestOrgDomainsAreThePacksOfItsLiveDocuments(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	if got, err := s.OrgDomains(ctx, me.OrgID); err != nil || len(got) != 0 {
		t.Fatalf("none yet = %v, %v", got, err)
	}
	newModelDocument(t, s, me.OrgID, me.ID, "a.pdf", strPtr("finance"), nil)
	newModelDocument(t, s, me.OrgID, me.ID, "c.pdf", nil, nil) // not yet routed
	gone := newModelDocument(t, s, me.OrgID, me.ID, "b.pdf", strPtr("medical"), nil)
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET deleted_at = now() WHERE id = $1`, gone); err != nil {
		t.Fatal(err)
	}
	other, err := s.CreateOrganization(ctx, "Another Hospital")
	if err != nil {
		t.Fatal(err)
	}
	if got, _ := s.OrgDomains(ctx, me.OrgID); len(got) != 1 || got[0] != "finance" {
		t.Errorf("domains = %v", got)
	}
	if got, _ := s.OrgDomains(ctx, other.ID); len(got) != 0 {
		t.Errorf("another organisation = %v", got)
	}
}

// A document's folder and labels are its organisation's live ones.
func TestDocumentFoldersNamesTheFolderAndLabels(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	org := mustOrg(t, s)
	u := mustUser(t, s, "f@hospital.test")
	medical := "medical"
	f := mustFolder(t, s, org, u.ID, NewFolder{Kind: FolderEntity, Domain: medical, Name: "Asha Rao", Key: "asha rao"})
	doc := newModelDocument(t, s, org, u.ID, "/x/a", &medical, &f.ID)
	tax := mustFolder(t, s, org, u.ID, NewFolder{Kind: FolderCustom, Name: "Tax"})
	gone := mustFolder(t, s, org, u.ID, NewFolder{Kind: FolderCustom, Name: "Old"})
	for _, l := range []*Folder{tax, gone} {
		if ok, _, err := s.AddFolderDocuments(ctx, org, l.ID, []string{doc}, u.ID, nil); err != nil || !ok {
			t.Fatalf("label %s: %v %v", l.Name, ok, err)
		}
	}
	if _, err := s.pool.Exec(ctx, `UPDATE folders SET deleted_at = now() WHERE id = $1`, gone.ID); err != nil {
		t.Fatal(err)
	}
	filed, labels, err := s.DocumentFolders(ctx, org, doc)
	if err != nil || filed == nil || filed.ID != f.ID || filed.Kind != FolderEntity || len(labels) != 1 || labels[0].Name != "Tax" {
		t.Fatalf("DocumentFolders = %+v %+v %v", filed, labels, err)
	}
	other, _ := mustOtherOrg(t, s)
	if filed, labels, err := s.DocumentFolders(ctx, other, doc); err != nil || filed != nil || len(labels) != 0 {
		t.Fatalf("another organisation: %+v %+v %v", filed, labels, err)
	}
}

func TestAnExportListsAFoldersDocumentsOrPickedOnesInTheOrganisation(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	org := mustOrg(t, s)
	u := mustUser(t, s, "x@hospital.test")
	medical := "medical"
	f := mustFolder(t, s, org, u.ID, NewFolder{Kind: FolderEntity, Domain: medical, Name: "Asha Rao", Key: "asha rao"})
	filed := newModelDocument(t, s, org, u.ID, "/x/filed", &medical, &f.ID)
	loose := newModelDocument(t, s, org, u.ID, "/x/loose", &medical, nil)
	gone := newModelDocument(t, s, org, u.ID, "/x/gone", &medical, &f.ID)
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET deleted_at = now() WHERE id = $1`, gone); err != nil {
		t.Fatal(err)
	}
	tax := mustFolder(t, s, org, u.ID, NewFolder{Kind: FolderCustom, Name: "Tax"})
	if ok, _, err := s.AddFolderDocuments(ctx, org, tax.ID, []string{filed, loose}, u.ID, nil); err != nil || !ok {
		t.Fatalf("label: %v %v", ok, err)
	}
	ids := func(docs []Document, err error) []string {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
		out := []string{}
		for _, d := range docs {
			if d.InsightStatus != "not_started" {
				t.Errorf("%s status = %q", d.ID, d.InsightStatus)
			}
			out = append(out, d.ID)
		}
		sort.Strings(out)
		return out
	}
	both := []string{filed, loose}
	sort.Strings(both)
	if got := ids(s.ListFolderDocumentsForExport(ctx, org, f.ID)); len(got) != 1 || got[0] != filed {
		t.Errorf("entity folder = %v", got)
	}
	if got := ids(s.ListFolderDocumentsForExport(ctx, org, tax.ID)); strings.Join(got, ",") != strings.Join(both, ",") {
		t.Errorf("custom folder = %v", got)
	}
	if got := ids(s.ListDocumentsByID(ctx, org, []string{filed, loose, gone})); strings.Join(got, ",") != strings.Join(both, ",") {
		t.Errorf("picked = %v", got)
	}
	other, _ := mustOtherOrg(t, s)
	if got := ids(s.ListFolderDocumentsForExport(ctx, other, tax.ID)); len(got) != 0 {
		t.Errorf("another organisation's folder = %v", got)
	}
	if got := ids(s.ListDocumentsByID(ctx, other, both)); len(got) != 0 {
		t.Errorf("another organisation's picks = %v", got)
	}
}
