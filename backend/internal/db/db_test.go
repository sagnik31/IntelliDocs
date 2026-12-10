package db

// Tests against a throwaway database (intellidocs_test_go), created from the
// schema files before the tests and dropped after. They are skipped when
// Postgres or psql is unavailable; INTELLIDOCS_REQUIRE_DB=1 makes that a failure.
// The admin connection comes from INTELLIDOCS_TEST_ADMIN_URL (default: the local
// postgres database); intellidocs itself is never touched.

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

const testDBName = "intellidocs_test_go"

var (
	testStore   *Store
	testDBURL   string // the throwaway database, as the admin connection's role
	unavailable string // why the database tests are skipped
)

func TestMain(m *testing.M) {
	cleanup, err := setupTestDB()
	if err != nil {
		if os.Getenv("INTELLIDOCS_REQUIRE_DB") == "1" {
			fmt.Fprintln(os.Stderr, "database tests required:", err)
			os.Exit(1)
		}
		unavailable = err.Error()
	}
	code := m.Run()
	if cleanup != nil {
		cleanup()
	}
	os.Exit(code)
}

// leftoverRole names the throwaway roles apiRoleStore makes (role_test.go).
var leftoverRole = regexp.MustCompile(`^intellidocs_api_test_[0-9a-f]{12}$`)

// dropLeftoverRoles drops the throwaway API roles a killed test run left
// behind: a run stopped before its cleanup never drops its role, and roles
// outlive the test database. It runs after that database is dropped, so
// such a role owns nothing; one that still does (in use elsewhere) is left.
func dropLeftoverRoles(ctx context.Context, admin *pgx.Conn) {
	rows, err := admin.Query(ctx, `SELECT rolname FROM pg_roles WHERE rolname ~ '^intellidocs_api_test_'`)
	if err != nil {
		return
	}
	names, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return
	}
	for _, name := range names {
		if leftoverRole.MatchString(name) {
			_, _ = admin.Exec(ctx, "DROP ROLE "+name)
		}
	}
}

func setupTestDB() (func(), error) {
	psql, err := exec.LookPath("psql")
	if err != nil {
		return nil, fmt.Errorf("psql is not on PATH")
	}
	adminURL := os.Getenv("INTELLIDOCS_TEST_ADMIN_URL")
	if adminURL == "" {
		adminURL = "postgres://postgres:postgres@localhost:5432/postgres?sslmode=disable"
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	admin, err := pgx.Connect(ctx, adminURL)
	if err != nil {
		return nil, fmt.Errorf("postgres is unreachable: %w", err)
	}
	drop := func() {
		_, _ = admin.Exec(context.Background(), "DROP DATABASE IF EXISTS "+testDBName+" WITH (FORCE)")
	}
	drop()
	dropLeftoverRoles(ctx, admin)
	if _, err := admin.Exec(ctx, "CREATE DATABASE "+testDBName); err != nil {
		admin.Close(context.Background())
		return nil, fmt.Errorf("create %s: %w", testDBName, err)
	}
	cleanup := func() {
		if testStore != nil {
			testStore.Close()
		}
		drop()
		admin.Close(context.Background())
	}

	u, err := url.Parse(adminURL)
	if err != nil {
		cleanup()
		return nil, err
	}
	u.Path = "/" + testDBName
	testURL := u.String()
	testDBURL = testURL

	_, thisFile, _, _ := runtime.Caller(0)
	schema := filepath.Join(filepath.Dir(thisFile), "..", "..", "..", "db", "schema.sql")
	out, err := exec.Command(psql, "-q", "-v", "ON_ERROR_STOP=1", "-d", testURL,
		"-f", schema).CombinedOutput()
	if err != nil {
		cleanup()
		return nil, fmt.Errorf("load %s: %v\n%s", schema, err, out)
	}

	testStore, err = New(ctx, testURL)
	if err != nil {
		cleanup()
		return nil, err
	}
	return cleanup, nil
}

// store returns the test store on an empty database.
func store(t *testing.T) *Store {
	t.Helper()
	if unavailable != "" {
		t.Skip("database tests skipped: " + unavailable)
	}
	if _, err := testStore.pool.Exec(context.Background(), "TRUNCATE organizations, staff_users, documents, insights, audit_events CASCADE"); err != nil {
		t.Fatal(err)
	}
	return testStore
}

func strPtr(s string) *string { return &s }

// mustOrg returns the test organisation, creating it on first use.
func mustOrg(t *testing.T, s *Store) string {
	t.Helper()
	orgs, err := s.ListOrganizations(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	for _, o := range orgs {
		if o.Name == "Test Hospital" {
			return o.ID
		}
	}
	o, err := s.CreateOrganization(context.Background(), "Test Hospital")
	if err != nil {
		t.Fatal(err)
	}
	return o.ID
}

// mustUser creates an invited clinician account.
func mustUser(t *testing.T, s *Store, email string) *User {
	t.Helper()
	u, err := s.CreateUser(context.Background(), NewUser{
		OrgID: mustOrg(t, s), Email: email, FullName: "Dr " + email, Roles: []string{RoleClinician},
	}, nil)
	if err != nil {
		t.Fatal(err)
	}
	return u
}

// mustPatient creates a patient's folder (a medical entity folder) in the
// organisation, created by the account.
func mustPatient(t *testing.T, s *Store, orgID, createdBy, mrn string) *Folder {
	t.Helper()
	return mustFolder(t, s, orgID, createdBy, NewFolder{Kind: FolderEntity, Domain: "medical",
		Name: "Patient " + mrn, Details: FolderDetails{MRN: &mrn}})
}

// mustOtherOrg returns a second organisation with a clinician in it.
func mustOtherOrg(t *testing.T, s *Store) (orgID string, clinician *User) {
	t.Helper()
	o, err := s.CreateOrganization(context.Background(), "Other Hospital")
	if err != nil {
		t.Fatal(err)
	}
	u, err := s.CreateUser(context.Background(), NewUser{
		OrgID: o.ID, Email: "elsewhere@other.test", FullName: "Dr Elsewhere", Roles: []string{RoleClinician},
	}, nil)
	if err != nil {
		t.Fatal(err)
	}
	return o.ID, u
}

// mustDocument uploads a document to the folder's organisation, routed to
// the medical pack and filed into the folder.
func mustDocument(t *testing.T, s *Store, p *Folder, uploader *User, path string) *Document {
	t.Helper()
	ctx := context.Background()
	d, err := s.CreateDocument(ctx, p.OrgID, NewDocument{
		UploadedBy: uploader.ID, OriginalName: "report.pdf",
		ContentType: "application/pdf", StoragePath: path, SHA256: fileHash(path),
	}, nil)
	if err != nil || d == nil {
		t.Fatalf("CreateDocument = %+v, %v", d, err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET domain = 'medical', folder_id = $2 WHERE id = $1`,
		d.ID, p.ID); err != nil {
		t.Fatal(err)
	}
	if d, err = s.GetDocument(ctx, p.OrgID, d.ID); err != nil || d == nil {
		t.Fatalf("GetDocument = %+v, %v", d, err)
	}
	return d
}

// mustInvoice uploads a document to the account's organisation, routed to
// the finance pack and filed into a vendor's folder of that name.
func mustInvoice(t *testing.T, s *Store, me *User, vendor, path string) *Document {
	t.Helper()
	f := mustFolder(t, s, me.OrgID, me.ID, NewFolder{Kind: FolderEntity, Domain: "finance", Name: vendor})
	d := mustDocument(t, s, f, me, path)
	if _, err := s.pool.Exec(context.Background(), `UPDATE documents SET domain = 'finance' WHERE id = $1`, d.ID); err != nil {
		t.Fatal(err)
	}
	d.Domain = "finance"
	return d
}

// folderOfDocument is the folder a document is filed in.
func folderOfDocument(t *testing.T, s *Store, d *Document) *Folder {
	t.Helper()
	f, err := s.GetFolder(context.Background(), d.OrgID, *d.FolderID)
	if err != nil || f == nil {
		t.Fatalf("GetFolder = %+v, %v", f, err)
	}
	return f
}

// fileHash stands in for a file's SHA-256: a distinct one per path.
func fileHash(path string) string {
	sum := sha256.Sum256([]byte(path))
	return hex.EncodeToString(sum[:])
}

// docOrg is a document's organisation.
func docOrg(t *testing.T, s *Store, docID string) string {
	t.Helper()
	var org string
	if err := s.pool.QueryRow(context.Background(), `
SELECT org_id FROM documents WHERE id = $1`, docID).Scan(&org); err != nil {
		t.Fatal(err)
	}
	return org
}

func setInsight(t *testing.T, s *Store, docID, status string, errMsg *string) {
	t.Helper()
	_, err := s.pool.Exec(context.Background(), `
INSERT INTO insights (document_id, status, error_message) VALUES ($1, $2, $3)`, docID, status, errMsg)
	if err != nil {
		t.Fatal(err)
	}
}

// ----- Documents -----

func TestCreateDocument(t *testing.T) {
	s := store(t)
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")

	d := mustDocument(t, s, p, me, `D:\uploads\abc.pdf`)

	if d.ID == "" || d.FolderID == nil || *d.FolderID != p.ID || d.OrgID != me.OrgID || d.UploadedBy == nil || *d.UploadedBy != me.ID ||
		d.UploadedByName == nil || *d.UploadedByName != me.FullName || d.StoragePath != `D:\uploads\abc.pdf` {
		t.Errorf("document = %+v", d)
	}
	if time.Since(d.UploadedAt) > time.Minute {
		t.Errorf("uploaded_at = %v, want now", d.UploadedAt)
	}
}

func TestListFolderDocuments(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	other := mustPatient(t, s, me.OrgID, me.ID, "SH-2")

	empty, err := s.ListFolderDocumentsForExport(ctx, me.OrgID, p.ID)
	if err != nil {
		t.Fatal(err)
	}
	if empty == nil || len(empty) != 0 {
		t.Errorf("empty list = %#v, want a non-nil empty slice", empty)
	}

	older := mustDocument(t, s, p, me, "a.pdf")
	newer := mustDocument(t, s, p, me, "b.pdf")
	mustDocument(t, s, other, me, "c.pdf")
	_, _ = s.pool.Exec(ctx, "UPDATE documents SET uploaded_at = NOW() - interval '1 day' WHERE id = $1", older.ID)
	setInsight(t, s, older.ID, "verified", nil)

	docs, err := s.ListFolderDocumentsForExport(ctx, me.OrgID, p.ID)
	if err != nil {
		t.Fatal(err)
	}
	if len(docs) != 2 || docs[0].ID != newer.ID || docs[1].ID != older.ID {
		t.Fatalf("listed %v, want newest first and only this folder's", ids(docs))
	}
	if docs[0].InsightStatus != "not_started" || docs[1].InsightStatus != "verified" {
		t.Errorf("insight statuses = %q, %q", docs[0].InsightStatus, docs[1].InsightStatus)
	}
	otherOrg, _ := mustOtherOrg(t, s)
	if docs, err := s.ListFolderDocumentsForExport(ctx, otherOrg, p.ID); err != nil || len(docs) != 0 {
		t.Errorf("listed from another organisation: %v, %v", ids(docs), err)
	}
}

func TestAnExactCopyIsFlaggedInTheSameOrganisationOnly(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	otherOrg, them := mustOtherOrg(t, s)
	file := fileHash("the same file")
	create := func(org, by, path string) *Document {
		d, err := s.CreateDocument(ctx, org, NewDocument{
			UploadedBy: by, OriginalName: "report.pdf",
			ContentType: "application/pdf", StoragePath: path, SHA256: file,
		}, nil)
		if err != nil {
			t.Fatal(err)
		}
		return d
	}

	first := create(me.OrgID, me.ID, "a.pdf")
	if first.DuplicateOf != nil || first.SHA256 != file {
		t.Fatalf("first upload = %+v, want no duplicate and its hash", first)
	}
	copy1 := create(me.OrgID, me.ID, "b.pdf")
	copy2 := create(me.OrgID, me.ID, "c.pdf")
	theirs := create(otherOrg, them.ID, "d.pdf")
	for _, d := range []*Document{copy1, copy2} {
		if d.DuplicateOf == nil || *d.DuplicateOf != first.ID {
			t.Errorf("copy %s duplicate_of = %v, want %s", d.ID, d.DuplicateOf, first.ID)
		}
	}
	if theirs.DuplicateOf != nil {
		t.Errorf("another organisation's copy is flagged: %v", *theirs.DuplicateOf)
	}

	// Once the first is deleted, the next copy is the original.
	if ok, err := s.SoftDeleteDocument(ctx, me.OrgID, first.ID, me.ID, time.Now(), nil); err != nil || !ok {
		t.Fatal(ok, err)
	}
	docs, err := s.ListDocumentsByID(ctx, me.OrgID, []string{copy1.ID, copy2.ID})
	if err != nil || len(docs) != 2 {
		t.Fatal(ids(docs), err)
	}
	for _, d := range docs {
		dup := d.DuplicateOf != nil
		if (d.ID == copy1.ID && dup) || (d.ID == copy2.ID && (!dup || *d.DuplicateOf != copy1.ID)) {
			t.Errorf("after deleting the first: %s duplicate_of = %v", d.ID, d.DuplicateOf)
		}
	}
}

func ids(docs []Document) []string {
	out := make([]string, len(docs))
	for i, d := range docs {
		out[i] = d.ID
	}
	return out
}

func TestGetDocumentChecksTheOrganisation(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	colleague := mustUser(t, s, "colleague@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	d := mustDocument(t, s, p, me, "a.pdf")
	otherOrg, _ := mustOtherOrg(t, s)

	got, err := s.GetDocument(ctx, colleague.OrgID, d.ID)
	if err != nil || got == nil || got.ID != d.ID {
		t.Fatalf("a colleague's lookup = %+v, %v; every account sees every document", got, err)
	}
	got, err = s.GetDocument(ctx, otherOrg, d.ID)
	if err != nil || got != nil {
		t.Errorf("another organisation's lookup = %+v, %v; want nil, nil", got, err)
	}
}

func TestSoftDeleteDocument(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	d := mustDocument(t, s, p, me, "alone.pdf")
	setInsight(t, s, d.ID, "verified", nil)
	if _, err := s.pool.Exec(ctx, "INSERT INTO folder_summaries (folder_id, html, status) VALUES ($1, 'its values', 'completed')", p.ID); err != nil {
		t.Fatal(err)
	}
	otherOrg, them := mustOtherOrg(t, s)
	now := time.Now().Truncate(time.Microsecond)

	if ok, err := s.SoftDeleteDocument(ctx, otherOrg, d.ID, them.ID, now, nil); err != nil || ok {
		t.Fatalf("delete from another organisation = %v, %v; want nothing deleted", ok, err)
	}
	if ok, err := s.SoftDeleteDocument(ctx, me.OrgID, d.ID, me.ID, now, nil); err != nil || !ok {
		t.Fatalf("delete = %v, %v", ok, err)
	}
	if got, _ := s.GetDocument(ctx, me.OrgID, d.ID); got != nil {
		t.Error("a deleted document is still found")
	}
	if docs, _ := s.ListFolderDocumentsForExport(ctx, me.OrgID, p.ID); len(docs) != 0 {
		t.Errorf("a deleted document is still listed: %v", ids(docs))
	}
	// The summary page showed its values: it goes in the same transaction.
	if sum, err := s.GetFolderSummary(ctx, me.OrgID, p.ID); err != nil || sum.HTML != nil {
		t.Errorf("summary after the delete = %+v, %v; want no page", sum, err)
	}
	// Soft: the row, its insight and who deleted it stay.
	var at time.Time
	var by string
	if err := s.pool.QueryRow(ctx, "SELECT deleted_at, deleted_by FROM documents WHERE id = $1", d.ID).Scan(&at, &by); err != nil {
		t.Fatal(err)
	}
	if !at.Equal(now) || by != me.ID {
		t.Errorf("deleted_at %v, deleted_by %s", at, by)
	}
	// The row stays, but the content read no longer returns it.
	var insights int
	if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM insights WHERE document_id = $1", d.ID).Scan(&insights); err != nil || insights != 1 {
		t.Errorf("the deleted document's insight is gone (%d, %v)", insights, err)
	}
	if ins, _ := s.GetInsightByDocumentID(ctx, me.OrgID, d.ID); ins != nil {
		t.Error("a deleted document's insight is still read")
	}
	if ok, err := s.SoftDeleteDocument(ctx, me.OrgID, d.ID, me.ID, now, nil); err != nil || ok {
		t.Errorf("second delete = %v, %v; want nothing", ok, err)
	}
}

// ----- Insights -----

func TestGetInsightByDocumentID(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	d := mustDocument(t, s, mustPatient(t, s, me.OrgID, me.ID, "SH-1"), me, "a.pdf")

	ins, err := s.GetInsightByDocumentID(ctx, docOrg(t, s, d.ID), d.ID)
	if err != nil || ins != nil {
		t.Fatalf("before any job = %+v, %v; want nil, nil", ins, err)
	}

	setInsight(t, s, d.ID, "failed", strPtr("model down"))
	ins, err = s.GetInsightByDocumentID(ctx, docOrg(t, s, d.ID), d.ID)
	if err != nil {
		t.Fatal(err)
	}
	if ins.Status != "failed" || ins.ErrorMessage == nil || *ins.ErrorMessage != "model down" || ins.HTMLInsights != "" {
		t.Errorf("insight = %+v", ins)
	}
}

// ----- Records -----

func TestGetDocumentRecord(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	d := mustDocument(t, s, mustPatient(t, s, me.OrgID, me.ID, "SH-1"), me, "a.pdf")

	rec, err := s.GetDocumentRecord(ctx, docOrg(t, s, d.ID), d.ID)
	if err != nil || rec != nil {
		t.Fatalf("before any record = %+v, %v; want nil, nil", rec, err)
	}

	_, err = s.pool.Exec(ctx, `
INSERT INTO document_records (document_id, schema_version, record)
VALUES ($1, 1, '{"schema_version": 1, "observations": [{"id": "obs-1"}]}')`, d.ID)
	if err != nil {
		t.Fatal(err)
	}
	rec, err = s.GetDocumentRecord(ctx, docOrg(t, s, d.ID), d.ID)
	if err != nil {
		t.Fatal(err)
	}
	if rec.DocumentID != d.ID || rec.SchemaVersion != 1 || rec.RunID != nil || rec.UpdatedAt.IsZero() {
		t.Errorf("record row = %+v", rec)
	}
	var got map[string]any
	if err := json.Unmarshal(rec.Record, &got); err != nil || got["schema_version"] != float64(1) {
		t.Errorf("record = %s (%v)", rec.Record, err)
	}
}

// Record and insight content is read with the organisation in the SQL: a
// document of another organisation and a deleted document give nothing. See docs/adr/0008-patient-data-protection.md.
func TestRecordAndInsightReadsAreScoped(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	otherOrg, _ := mustOtherOrg(t, s)
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	live, gone := mustDocument(t, s, p, me, "a.pdf"), mustDocument(t, s, p, me, "b.pdf")
	for _, d := range []*Document{live, gone} {
		setInsight(t, s, d.ID, "checks_passed", nil)
		if _, err := s.pool.Exec(ctx, `INSERT INTO document_records (document_id, schema_version, record)
VALUES ($1, 1, '{}')`, d.ID); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET deleted_at = now(), deleted_by = $2 WHERE id = $1`, gone.ID, me.ID); err != nil {
		t.Fatal(err)
	}
	if rec, err := s.GetDocumentRecord(ctx, me.OrgID, live.ID); err != nil || rec == nil {
		t.Errorf("own live record = %v, %v", rec, err)
	}
	if ins, err := s.GetInsightByDocumentID(ctx, me.OrgID, live.ID); err != nil || ins == nil {
		t.Errorf("own live insight = %v, %v", ins, err)
	}
	for name, c := range map[string]struct{ org, doc string }{
		"another organisation's": {otherOrg, live.ID},
		"a deleted document's":   {me.OrgID, gone.ID},
	} {
		if rec, err := s.GetDocumentRecord(ctx, c.org, c.doc); err != nil || rec != nil {
			t.Errorf("%s record = %v, %v; want nil", name, rec, err)
		}
		if ins, err := s.GetInsightByDocumentID(ctx, c.org, c.doc); err != nil || ins != nil {
			t.Errorf("%s insight = %v, %v; want nil", name, ins, err)
		}
	}
}

func TestStoragePathsListsEveryDocumentsFile(t *testing.T) {
	s := store(t)
	org := mustOrg(t, s)
	u := mustUser(t, s, "a@hospital.test")
	p := mustPatient(t, s, org, u.ID, "SH-1")
	mustDocument(t, s, p, u, "/uploads/one.pdf")
	mustDocument(t, s, p, u, "/uploads/two.pdf")
	got, err := s.StoragePaths(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	sort.Strings(got)
	if strings.Join(got, ",") != "/uploads/one.pdf,/uploads/two.pdf" {
		t.Errorf("paths = %v", got)
	}
}

// must returns v, failing the test run on err.
func must[T any](v T, err error) T {
	if err != nil {
		panic(err)
	}
	return v
}

// The folder summary, open audit and processing reads carry the
// organisation in their SQL and see nothing of a deleted document or folder.
func TestSummaryAuditAndProcessingReadsAreScoped(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	at := time.Date(2026, 11, 10, 9, 0, 0, 0, time.UTC)
	me, d := reviewFixture(t, s, "checks_passed", at)
	otherOrg, _ := mustOtherOrg(t, s)
	run := mustRun(t, s, d.ID)
	for _, q := range []string{
		`UPDATE document_records SET run_id = $2 WHERE document_id = $1`,
		`INSERT INTO audit_samples (run_id, document_id, sampled_at) VALUES ($2, $1, now())`,
		`INSERT INTO pipeline_steps (run_id, seq, node, attempt, started_at, ended_at, status)
SELECT $2, 1, 'transcribe', 1, now(), now(), 'ok' FROM documents WHERE id = $1`,
	} {
		if _, err := s.pool.Exec(ctx, q, d.ID, run); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := s.pool.Exec(ctx, `INSERT INTO folder_summaries (folder_id, html, status) VALUES ($1, '<p>s</p>', 'completed')`, *d.FolderID); err != nil {
		t.Fatal(err)
	}
	type reads struct{ summary, audit, processing bool }
	read := func(org string) reads {
		t.Helper()
		sum, err := s.GetFolderSummary(ctx, org, *d.FolderID)
		if err != nil {
			t.Fatal(err)
		}
		audit, err := s.GetOpenAudit(ctx, org, d.ID)
		if err != nil {
			t.Fatal(err)
		}
		proc, err := s.GetProcessing(ctx, org, d.ID)
		if err != nil {
			t.Fatal(err)
		}
		return reads{sum.HTML != nil, audit != nil, proc != nil}
	}
	if got := read(me.OrgID); got != (reads{true, true, true}) {
		t.Fatalf("own organisation: %+v", got)
	}
	if got := read(otherOrg); got != (reads{}) {
		t.Errorf("another organisation: %+v", got)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET deleted_at = now(), deleted_by = $2 WHERE id = $1`, d.ID, me.ID); err != nil {
		t.Fatal(err)
	}
	if got := read(me.OrgID); got.audit || got.processing {
		t.Errorf("a deleted document: %+v", got)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE documents SET deleted_at = NULL, deleted_by = NULL WHERE id = $1`, d.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `UPDATE folders SET deleted_at = now(), deleted_by = $2 WHERE id = $1`, *d.FolderID, me.ID); err != nil {
		t.Fatal(err)
	}
	if got := read(me.OrgID); got.summary {
		t.Errorf("a deleted folder: %+v", got)
	}
}
