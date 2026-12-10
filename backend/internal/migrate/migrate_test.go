package migrate

// The database tests create and drop throwaway databases
// (intellidocs_test_go_mig_*) on the admin connection from INTELLIDOCS_TEST_ADMIN_URL
// (default: the local postgres database). They are skipped when Postgres is
// unreachable; INTELLIDOCS_REQUIRE_DB=1 makes that a failure.

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
)

func repoDB(t *testing.T) string {
	t.Helper()
	_, thisFile, _, _ := runtime.Caller(0)
	return filepath.Join(filepath.Dir(thisFile), "..", "..", "..", "db")
}

func adminURL() string {
	if v := os.Getenv("INTELLIDOCS_TEST_ADMIN_URL"); v != "" {
		return v
	}
	return "postgres://postgres:postgres@localhost:5432/postgres?sslmode=disable"
}

func randomHex(n int) string {
	b := make([]byte, n)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// throwaway creates an empty database for the test and returns a
// connection to it; both go when the test ends.
func throwaway(t *testing.T) *pgx.Conn {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	admin, err := pgx.Connect(ctx, adminURL())
	if err != nil {
		if os.Getenv("INTELLIDOCS_REQUIRE_DB") == "1" {
			t.Fatalf("database tests required: %v", err)
		}
		t.Skipf("postgres is unreachable: %v", err)
	}
	name := "intellidocs_test_go_mig_" + randomHex(4)
	if _, err := admin.Exec(ctx, "CREATE DATABASE "+name); err != nil {
		admin.Close(context.Background())
		t.Fatal(err)
	}
	u, _ := url.Parse(adminURL())
	u.Path = "/" + name
	conn, err := pgx.Connect(ctx, u.String())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		conn.Close(context.Background())
		_, _ = admin.Exec(context.Background(), "DROP DATABASE IF EXISTS "+name+" WITH (FORCE)")
		admin.Close(context.Background())
	})
	return conn
}

func writeFiles(t *testing.T, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for name, body := range files {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func mustLoad(t *testing.T, dir string) []File {
	t.Helper()
	files, err := Load(dir)
	if err != nil {
		t.Fatal(err)
	}
	return files
}

func versions(t *testing.T, conn *pgx.Conn) []int {
	t.Helper()
	h, err := History(context.Background(), conn)
	if err != nil {
		t.Fatal(err)
	}
	var v []int
	for _, a := range h {
		v = append(v, a.Version)
	}
	return v
}

func tableExists(t *testing.T, conn *pgx.Conn, name string) bool {
	t.Helper()
	var ok bool
	if err := conn.QueryRow(context.Background(), `SELECT to_regclass($1) IS NOT NULL`, name).Scan(&ok); err != nil {
		t.Fatal(err)
	}
	return ok
}

func TestLoadChecksNamesAndNumbering(t *testing.T) {
	cases := map[string]map[string]string{
		"a gap":         {"0001_a.sql": "", "0003_c.sql": ""},
		"a duplicate":   {"0001_a.sql": "", "0001_b.sql": ""},
		"a bad name":    {"0001_a.sql": "", "2_b.sql": ""},
		"capitals":      {"0001_Baseline.sql": ""},
		"not from 0001": {"0002_b.sql": ""},
		"none":          {"README.md": "x"},
	}
	for what, files := range cases {
		if _, err := Load(writeFiles(t, files)); err == nil {
			t.Errorf("%s: loaded", what)
		}
	}
	got := mustLoad(t, writeFiles(t, map[string]string{"0002_b.sql": "", "0001_a.sql": "", "notes.txt": ""}))
	if len(got) != 2 || got[0].Name != "a" || got[1].Version != 2 {
		t.Errorf("Load = %+v", got)
	}
}

// A checkout with CRLF line endings (Windows, core.autocrlf) must hash a
// file as a checkout with LF does, or every install would refuse itself.
func TestTheHashIgnoresLineEndings(t *testing.T) {
	lf := mustLoad(t, writeFiles(t, map[string]string{"0001_a.sql": "CREATE TABLE a ();\nSELECT 1;\n"}))
	crlf := mustLoad(t, writeFiles(t, map[string]string{"0001_a.sql": "CREATE TABLE a ();\r\nSELECT 1;\r\n"}))
	if lf[0].SHA256 != crlf[0].SHA256 {
		t.Errorf("LF %s, CRLF %s", lf[0].SHA256, crlf[0].SHA256)
	}
}

func TestTheShippedMigrationsLoad(t *testing.T) {
	files := mustLoad(t, filepath.Join(repoDB(t), "migrations"))
	if files[0].Name != "baseline" {
		t.Errorf("the first migration is %s, want baseline", files[0].Name)
	}
}

func TestPendingFilesAreAppliedInOrderOnce(t *testing.T) {
	conn := throwaway(t)
	ctx := context.Background()
	dir := writeFiles(t, map[string]string{
		"0001_a.sql": "CREATE TABLE a (id int);",
		// Needs 0001 first.
		"0002_b.sql": "ALTER TABLE a ADD COLUMN note text; CREATE TABLE b (a_id int);",
	})
	done, err := Run(ctx, conn, mustLoad(t, dir), nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(done) != 2 || fmt.Sprint(versions(t, conn)) != "[1 2]" {
		t.Fatalf("applied %d, history %v", len(done), versions(t, conn))
	}
	again, err := Run(ctx, conn, mustLoad(t, dir), nil)
	if err != nil || len(again) != 0 {
		t.Errorf("a second run applied %d: %v", len(again), err)
	}
	// A later release adds a file: only it runs.
	if err := os.WriteFile(filepath.Join(dir, "0003_c.sql"), []byte("CREATE TABLE c ();"), 0o600); err != nil {
		t.Fatal(err)
	}
	pending, err := Pending(ctx, conn, mustLoad(t, dir))
	if err != nil || len(pending) != 1 || pending[0].Version != 3 {
		t.Fatalf("pending = %v, %v", pending, err)
	}
	if done, err := Run(ctx, conn, mustLoad(t, dir), nil); err != nil || len(done) != 1 || !tableExists(t, conn, "c") {
		t.Errorf("upgrade applied %d: %v", len(done), err)
	}
}

func TestAFailingFileIsRolledBackAndStops(t *testing.T) {
	conn := throwaway(t)
	ctx := context.Background()
	dir := writeFiles(t, map[string]string{
		"0001_a.sql": "CREATE TABLE a (id int);",
		"0002_b.sql": "CREATE TABLE b (id int); INSERT INTO b VALUES ('not a number');",
		"0003_c.sql": "CREATE TABLE c (id int);",
	})
	done, err := Run(ctx, conn, mustLoad(t, dir), nil)
	if err == nil || !strings.Contains(err.Error(), "0002_b.sql") {
		t.Fatalf("err = %v", err)
	}
	if len(done) != 1 || fmt.Sprint(versions(t, conn)) != "[1]" {
		t.Errorf("applied %d, history %v", len(done), versions(t, conn))
	}
	if tableExists(t, conn, "b") || tableExists(t, conn, "c") {
		t.Error("the failed file's table, or a later file's, exists")
	}
	if !tableExists(t, conn, "a") {
		t.Error("the file before the failure was undone")
	}
}

func TestAnEditedAppliedFileIsRefused(t *testing.T) {
	conn := throwaway(t)
	ctx := context.Background()
	dir := writeFiles(t, map[string]string{"0001_a.sql": "CREATE TABLE a (id int);"})
	if _, err := Run(ctx, conn, mustLoad(t, dir), nil); err != nil {
		t.Fatal(err)
	}
	edited := writeFiles(t, map[string]string{
		"0001_a.sql": "CREATE TABLE a (id bigint);",
		"0002_b.sql": "CREATE TABLE b ();",
	})
	_, err := Run(ctx, conn, mustLoad(t, edited), nil)
	if !errors.Is(err, ErrHashMismatch) {
		t.Fatalf("err = %v", err)
	}
	if tableExists(t, conn, "b") {
		t.Error("a pending file ran after the refusal")
	}
}

// A database migrated by a release before the fresh start has another
// 0001: it is refused, and the message says why and what to do.
func TestADatabaseFromBeforeTheFreshStartIsRefused(t *testing.T) {
	conn := throwaway(t)
	ctx := context.Background()
	old := writeFiles(t, map[string]string{"0001_baseline.sql": "CREATE TABLE a (id int);", "0002_b.sql": "CREATE TABLE b ();"})
	if _, err := Run(ctx, conn, mustLoad(t, old), nil); err != nil {
		t.Fatal(err)
	}
	fresh := writeFiles(t, map[string]string{"0001_baseline.sql": "CREATE TABLE a (id bigint);"})
	_, err := Run(ctx, conn, mustLoad(t, fresh), nil)
	if !errors.Is(err, ErrHashMismatch) || !strings.Contains(err.Error(), "before IntelliDocs' fresh start") ||
		!strings.Contains(err.Error(), "back it up") {
		t.Errorf("err = %v", err)
	}
}

func TestANewerDatabaseIsRefused(t *testing.T) {
	conn := throwaway(t)
	ctx := context.Background()
	newer := writeFiles(t, map[string]string{"0001_a.sql": "CREATE TABLE a ();", "0002_b.sql": "CREATE TABLE b ();"})
	if _, err := Run(ctx, conn, mustLoad(t, newer), nil); err != nil {
		t.Fatal(err)
	}
	older := writeFiles(t, map[string]string{"0001_a.sql": "CREATE TABLE a ();"})
	if _, err := Run(ctx, conn, mustLoad(t, older), nil); !errors.Is(err, ErrDowngrade) {
		t.Errorf("err = %v", err)
	}
	if _, err := Pending(ctx, conn, mustLoad(t, older)); !errors.Is(err, ErrDowngrade) {
		t.Errorf("Pending err = %v", err)
	}
}

func TestADatabaseLoadedFromTheSchemaFileIsRefused(t *testing.T) {
	conn := throwaway(t)
	ctx := context.Background()
	if _, err := conn.Exec(ctx, "CREATE TABLE organizations (id int)"); err != nil {
		t.Fatal(err)
	}
	dir := writeFiles(t, map[string]string{"0001_a.sql": "CREATE TABLE a ();"})
	if _, err := Run(ctx, conn, mustLoad(t, dir), nil); !errors.Is(err, ErrNotMigrated) {
		t.Errorf("err = %v", err)
	}
}

// roleScripts copies the two role scripts with their role names made
// unique to the test, so a shared Postgres never gets intellidocs_api or
// intellidocs_ai from a test run, and drops the roles afterwards (after the
// databases that hold their grants, which the throwaway cleanup drops
// first, since cleanups run last-in first-out).
func roleScripts(t *testing.T) []string {
	t.Helper()
	suffix := "_test_" + randomHex(4)
	dir := t.TempDir()
	var paths []string
	var roles []string
	for _, name := range []string{"api_role.sql", "ai_service_role.sql"} {
		data, err := os.ReadFile(filepath.Join(repoDB(t), name))
		if err != nil {
			t.Fatal(err)
		}
		text := strings.ReplaceAll(string(data), "intellidocs_api", "intellidocs_api"+suffix)
		text = strings.ReplaceAll(text, "intellidocs_ai", "intellidocs_ai"+suffix)
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte(text), 0o600); err != nil {
			t.Fatal(err)
		}
		paths = append(paths, p)
	}
	roles = append(roles, "intellidocs_api"+suffix, "intellidocs_ai"+suffix)
	t.Cleanup(func() {
		admin, err := pgx.Connect(context.Background(), adminURL())
		if err != nil {
			return
		}
		defer admin.Close(context.Background())
		for _, r := range roles {
			_, _ = admin.Exec(context.Background(), "DROP ROLE IF EXISTS "+r)
		}
	})
	return paths
}

// The test that keeps the two ways of building a database the same: one
// loads db/schema.sql (development and the test suites), the other applies
// every migration in order (an installed copy). Their catalogs must match,
// so a change to schema.sql without its migration, or a migration that
// does something else, fails here.
func TestTheSchemaFileAndTheMigrationsBuildTheSameDatabase(t *testing.T) {
	compareSchemaWithMigrations(t, filepath.Join(repoDB(t), "schema.sql"))
}

// A checkout that gives schema.sql Windows line endings compares the same:
// the file is read as the migrations are, with CRLF made LF, so function
// bodies and comments don't differ by a carriage return.
func TestASchemaFileWithCRLFLineEndingsComparesTheSame(t *testing.T) {
	data, err := os.ReadFile(filepath.Join(repoDB(t), "schema.sql"))
	if err != nil {
		t.Fatal(err)
	}
	crlf := strings.ReplaceAll(strings.ReplaceAll(string(data), "\r\n", "\n"), "\n", "\r\n")
	path := filepath.Join(t.TempDir(), "schema.sql")
	if err := os.WriteFile(path, []byte(crlf), 0o600); err != nil {
		t.Fatal(err)
	}
	compareSchemaWithMigrations(t, path)
}

func compareSchemaWithMigrations(t *testing.T, schemaPath string) {
	t.Helper()
	scripts := roleScripts(t)
	fromFile := throwaway(t)
	migrated := throwaway(t)
	ctx := context.Background()

	data, err := os.ReadFile(schemaPath)
	if err != nil {
		t.Fatal(err)
	}
	// Read as Load reads the migrations: a CRLF checkout is LF here.
	schema := strings.ReplaceAll(string(data), "\r\n", "\n")
	if _, err := fromFile.Exec(ctx, schema, pgx.QueryExecModeSimpleProtocol); err != nil {
		t.Fatalf("load schema.sql: %v", err)
	}
	for _, p := range scripts {
		if err := runScript(ctx, fromFile, p); err != nil {
			t.Fatalf("%s: %v", p, err)
		}
	}
	if _, err := Run(ctx, migrated, mustLoad(t, filepath.Join(repoDB(t), "migrations")), scripts); err != nil {
		t.Fatalf("migrate: %v", err)
	}

	a, b := catalog(t, fromFile), catalog(t, migrated)
	onlyA, onlyB := difference(a, b), difference(b, a)
	if len(onlyA) > 0 || len(onlyB) > 0 {
		t.Errorf("db/schema.sql and db/migrations/ differ. Add a migration that makes the same change as the schema file.\nonly from schema.sql:\n  %s\nonly from the migrations:\n  %s",
			strings.Join(onlyA, "\n  "), strings.Join(onlyB, "\n  "))
	}
	if len(a) < 100 {
		t.Errorf("the catalog has only %d entries; the query is missing something", len(a))
	}
}

// catalogQueries describe every object the schema defines, outside the
// system schemas and the runner's own, one line per fact.
var catalogQueries = []string{
	// schemas and their privileges
	`SELECT 'schema ' || nspname || ' acl=' || coalesce(nspacl::text, '')
	   FROM pg_namespace WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', '` + MetaSchema + `') AND nspname NOT LIKE 'pg_temp%' AND nspname NOT LIKE 'pg_toast_temp%'`,
	// tables, views, sequences: kind, row security, privileges
	`SELECT 'relation ' || n.nspname || '.' || c.relname || ' kind=' || c.relkind::text || ' rls=' || c.relrowsecurity || ' acl=' || coalesce(c.relacl::text, '')
	   FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
	  WHERE c.relkind IN ('r', 'v', 'm', 'S', 'p', 'f') AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', '` + MetaSchema + `')`,
	// columns
	`SELECT 'column ' || n.nspname || '.' || c.relname || '.' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
	        || ' notnull=' || a.attnotnull || ' default=' || coalesce(pg_get_expr(d.adbin, d.adrelid), '')
	        || ' identity=' || a.attidentity::text || ' generated=' || a.attgenerated::text || ' acl=' || coalesce(a.attacl::text, '')
	   FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
	   LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
	  WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
	    AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', '` + MetaSchema + `')`,
	// constraints
	`SELECT 'constraint ' || n.nspname || '.' || coalesce(c.relname, '-') || '.' || con.conname || ' ' || pg_get_constraintdef(con.oid)
	   FROM pg_constraint con JOIN pg_namespace n ON n.oid = con.connamespace LEFT JOIN pg_class c ON c.oid = con.conrelid
	  WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', '` + MetaSchema + `')`,
	// indexes
	`SELECT 'index ' || schemaname || '.' || indexname || ' ' || indexdef FROM pg_indexes
	  WHERE schemaname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', '` + MetaSchema + `')`,
	// triggers
	`SELECT 'trigger ' || pg_get_triggerdef(t.oid) || ' enabled=' || t.tgenabled::text
	   FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
	  WHERE NOT t.tgisinternal AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', '` + MetaSchema + `')`,
	// functions and procedures, in full, and who may run them
	`SELECT 'function ' || pg_get_functiondef(p.oid) || ' acl=' || coalesce(p.proacl::text, '')
	   FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
	  WHERE p.prokind IN ('f', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', '` + MetaSchema + `')`,
	// view bodies
	`SELECT 'view ' || schemaname || '.' || viewname || ' ' || definition FROM pg_views
	  WHERE schemaname NOT IN ('pg_catalog', 'information_schema', '` + MetaSchema + `')`,
	// types: enums and domains
	`SELECT 'enum ' || t.typname || ' ' || string_agg(e.enumlabel, ',' ORDER BY e.enumsortorder)
	   FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid GROUP BY t.typname`,
	`SELECT 'domain ' || n.nspname || '.' || t.typname || ' ' || format_type(t.typbasetype, t.typtypmod) || ' notnull=' || t.typnotnull
	   FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
	  WHERE t.typtype = 'd' AND n.nspname NOT IN ('pg_catalog', 'information_schema', '` + MetaSchema + `')`,
	// row-level security policies
	`SELECT 'policy ' || schemaname || '.' || tablename || '.' || policyname || ' ' || cmd || ' ' || coalesce(qual, '') || ' ' || coalesce(with_check, '') || ' ' || roles::text
	   FROM pg_policies`,
	// default privileges and extensions
	`SELECT 'default_acl ' || defaclrole::regrole || ' ' || coalesce(defaclnamespace::regnamespace::text, '-') || ' ' || defaclobjtype::text || ' ' || defaclacl::text FROM pg_default_acl`,
	`SELECT 'extension ' || extname || ' ' || extversion FROM pg_extension`,
}

func catalog(t *testing.T, conn *pgx.Conn) map[string]bool {
	t.Helper()
	out := map[string]bool{}
	for _, q := range catalogQueries {
		rows, err := conn.Query(context.Background(), q)
		if err != nil {
			t.Fatalf("%v\n%s", err, q)
		}
		lines, err := pgx.CollectRows(rows, pgx.RowTo[string])
		if err != nil {
			t.Fatal(err)
		}
		for _, l := range lines {
			out[l] = true
		}
	}
	return out
}

func difference(a, b map[string]bool) []string {
	var d []string
	for k := range a {
		if !b[k] {
			d = append(d, k)
		}
	}
	return d
}

// Checking what is pending changes nothing, not even on a database that
// has never been migrated: the bookkeeping table is left for Run to make.
func TestCheckingAnUnmigratedDatabaseCreatesNothing(t *testing.T) {
	conn := throwaway(t)
	ctx := context.Background()
	files := mustLoad(t, writeFiles(t, map[string]string{
		"0001_first.sql":  "CREATE TABLE a (id int);",
		"0002_second.sql": "CREATE TABLE b (id int);",
	}))
	pending, err := Pending(ctx, conn, files)
	if err != nil || len(pending) != 2 {
		t.Fatalf("pending = %+v, %v", pending, err)
	}
	var meta, table *string
	if err := conn.QueryRow(ctx, `SELECT to_regnamespace($1)::text, to_regclass($1 || '.schema_migrations')::text`, MetaSchema).Scan(&meta, &table); err != nil {
		t.Fatal(err)
	}
	if meta != nil || table != nil {
		t.Errorf("checking made %v %v", meta, table)
	}
	if _, err := Run(ctx, conn, files, nil); err != nil {
		t.Fatal(err)
	}
	if pending, err := Pending(ctx, conn, files); err != nil || len(pending) != 0 {
		t.Errorf("after Run: %+v, %v", pending, err)
	}
}
