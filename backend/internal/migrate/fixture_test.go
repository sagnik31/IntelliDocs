package migrate

import (
	"context"
	"fmt"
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
	write("0001_y.json", `{"folders": [], "documents": []}`)
	if _, err := LoadFixture(write("0001_y.sql", "SELECT 1;")); err == nil || !strings.Contains(err.Error(), "check nothing") {
		t.Errorf("a fixture that expects nothing: %v", err)
	}
}

// Each fixture, loaded at its version and upgraded through every later
// migration with the role scripts, keeps its folders and documents: the
// upgrade an installed copy makes, in every CI run rather than only in a
// release build's self-test. The folders are those the API lists (a system
// folder only while it holds a document), with their counts of live
// documents.
func TestTheUpgradeFixturesSurviveEveryLaterMigration(t *testing.T) {
	files := mustLoad(t, filepath.Join(repoDB(t), "migrations"))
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

			lines := func(query string) []string {
				rows, err := conn.Query(ctx, query)
				if err != nil {
					t.Fatal(err)
				}
				defer rows.Close()
				var out []string
				for rows.Next() {
					var s string
					if err := rows.Scan(&s); err != nil {
						t.Fatal(err)
					}
					out = append(out, s)
				}
				return out
			}
			compare := func(what string, got, want []string) {
				sort.Strings(want)
				if g, w := strings.Join(got, "|"), strings.Join(want, "|"); g != w {
					t.Errorf("%s after the upgrade: %s; want %s", what, g, w)
				}
			}

			folders := lines(`
SELECT f.id::text || ' ' || f.kind || ' ' || f.name || ' ' || n
  FROM folders f,
       LATERAL (SELECT count(*) AS n FROM documents d
                 WHERE d.deleted_at IS NULL
                   AND (d.folder_id = f.id
                        OR (f.kind = 'custom' AND EXISTS (SELECT 1 FROM folder_documents m
                                                           WHERE m.folder_id = f.id AND m.document_id = d.id)))) c
 WHERE f.deleted_at IS NULL AND (f.kind <> 'system' OR n > 0)
 ORDER BY 1`)
			var want []string
			for _, f := range fx.Expect.Folders {
				want = append(want, fmt.Sprintf("%s %s %s %d", f.ID, f.Kind, f.Name, f.Documents))
			}
			compare("folders", folders, want)

			docs := lines(`SELECT d.id::text || ' ' || coalesce(i.status, 'not_started')
			                 FROM documents d LEFT JOIN insights i ON i.document_id = d.id
			                WHERE d.deleted_at IS NULL ORDER BY 1`)
			want = nil
			for _, d := range fx.Expect.Documents {
				want = append(want, d.DocumentID+" "+d.Status)
			}
			compare("documents", docs, want)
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
