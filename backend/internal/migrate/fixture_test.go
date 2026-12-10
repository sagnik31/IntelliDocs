package migrate

import (
	"context"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

func fixturePaths(t *testing.T) []string {
	t.Helper()
	paths, err := filepath.Glob(filepath.Join(repoDB(t), "upgrade-fixtures", "*.sql"))
	if err != nil {
		t.Fatal(err)
	}
	if len(paths) == 0 {
		t.Fatal("no upgrade fixtures in db/upgrade-fixtures")
	}
	return paths
}

func TestTheUpgradeFixturesLoad(t *testing.T) {
	for _, p := range fixturePaths(t) {
		fx, err := LoadFixture(p)
		if err != nil {
			t.Fatal(err)
		}
		if fx.Version < 1 {
			t.Errorf("%s: version %d", p, fx.Version)
		}
	}
}

func TestAFixtureNeedsItsExpectationsAndAName(t *testing.T) {
	dir := t.TempDir()
	write := func(name, body string) string {
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		return p
	}
	if _, err := LoadFixture(write("fixture.sql", "SELECT 1;")); err == nil {
		t.Error("a fixture without a migration number loaded")
	}
	if _, err := LoadFixture(write("0001_x.sql", "SELECT 1;")); err == nil {
		t.Error("a fixture without its .json loaded")
	}
	write("0001_y.json", `{"patients": [], "documents": []}`)
	if _, err := LoadFixture(write("0001_y.sql", "SELECT 1;")); err == nil || !strings.Contains(err.Error(), "check nothing") {
		t.Errorf("a fixture that expects nothing: %v", err)
	}
}

// Each fixture, loaded at its version and upgraded through every later
// migration with the role scripts, keeps its patients and documents: the
// upgrade an installed copy makes, in every CI run rather than only in a
// release build's self-test.
//
// Migration 0020 keeps only the new model and deletes the old one's rows,
// so a fixture of patients is upgraded through the migrations before it.
func TestTheUpgradeFixturesSurviveEveryLaterMigration(t *testing.T) {
	files := before(mustLoad(t, filepath.Join(repoDB(t), "migrations")), oldModelRetired)
	for _, p := range fixturePaths(t) {
		t.Run(filepath.Base(p), func(t *testing.T) {
			fx, err := LoadFixture(p)
			if err != nil {
				t.Fatal(err)
			}
			conn := throwaway(t)
			ctx := context.Background()
			if err := fx.Seed(ctx, conn, files); err != nil {
				t.Fatalf("seed: %v", err)
			}
			if got := versions(t, conn); got[len(got)-1] != fx.Version {
				t.Fatalf("seeded to %v, want %d", got, fx.Version)
			}
			applied, err := Run(ctx, conn, files, roleScripts(t))
			if err != nil {
				t.Fatalf("upgrade: %v", err)
			}
			if len(applied) != len(files)-fx.Version {
				t.Errorf("applied %d migrations, want %d", len(applied), len(files)-fx.Version)
			}

			var patients []string
			rows, err := conn.Query(ctx, `SELECT id::text || ' ' || full_name || ' ' || coalesce(mrn, '-') FROM patients WHERE deleted_at IS NULL ORDER BY 1`)
			if err != nil {
				t.Fatal(err)
			}
			for rows.Next() {
				var s string
				if err := rows.Scan(&s); err != nil {
					t.Fatal(err)
				}
				patients = append(patients, s)
			}
			var want []string
			for _, p := range fx.Expect.Patients {
				mrn := "-"
				if p.MRN != nil {
					mrn = *p.MRN
				}
				want = append(want, p.ID+" "+p.FullName+" "+mrn)
			}
			sort.Strings(want)
			if strings.Join(patients, "\n") != strings.Join(want, "\n") {
				t.Errorf("patients after the upgrade:\n%s\nwant:\n%s", strings.Join(patients, "\n"), strings.Join(want, "\n"))
			}

			var docs []string
			rows, err = conn.Query(ctx, `SELECT d.id::text || ' ' || coalesce(i.status, 'not_started')
			                               FROM documents d JOIN patients p ON p.id = d.patient_id
			                               LEFT JOIN insights i ON i.document_id = d.id
			                              WHERE d.deleted_at IS NULL AND p.deleted_at IS NULL ORDER BY 1`)
			if err != nil {
				t.Fatal(err)
			}
			for rows.Next() {
				var s string
				if err := rows.Scan(&s); err != nil {
					t.Fatal(err)
				}
				docs = append(docs, s)
			}
			want = nil
			for _, d := range fx.Expect.Documents {
				want = append(want, d.DocumentID+" "+d.Status)
			}
			sort.Strings(want)
			if strings.Join(docs, "\n") != strings.Join(want, "\n") {
				t.Errorf("documents after the upgrade:\n%s\nwant:\n%s", strings.Join(docs, "\n"), strings.Join(want, "\n"))
			}
		})
	}
}

func TestAFixtureIsNotSeededOverAMigratedDatabase(t *testing.T) {
	files := mustLoad(t, filepath.Join(repoDB(t), "migrations"))
	fx, err := LoadFixture(fixturePaths(t)[0])
	if err != nil {
		t.Fatal(err)
	}
	conn := throwaway(t)
	if _, err := Run(context.Background(), conn, files[:1], nil); err != nil {
		t.Fatal(err)
	}
	if err := fx.Seed(context.Background(), conn, files); err == nil {
		t.Error("seeded a database that already had migrations")
	}
}
