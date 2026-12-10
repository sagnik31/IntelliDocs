// Package migrate upgrades a database in place with the numbered SQL files
// in db/migrations/, so an installed copy of IntelliDocs keeps its data across
// releases. See docs/adr/0014-desktop-release.md.
//
// The rules, all checked before anything is changed:
//
//   - Files are named NNNN_<name>.sql, numbered from 0001 with no gaps, and
//     never edited once released: an applied file whose SHA-256 differs from
//     the one recorded refuses the whole run.
//   - Forward only: a database that records a version this build doesn't
//     ship (a newer release's) is refused, since nothing here can undo it.
//   - Each pending file runs in its own transaction with its row in
//     intellidocs_meta.schema_migrations, so a failure rolls that file back and
//     stops, leaving every earlier file applied.
//
// After the files, the role scripts (db/api_role.sql, db/ai_service_role.sql)
// are run again so new tables get their grants. Run it as a superuser.
package migrate

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// MetaSchema holds the runner's own bookkeeping. It is kept out of public
// so the AI service's hash of the table structure, and the catalog test,
// are the same for a database loaded from schema.sql and a migrated one.
const MetaSchema = "intellidocs_meta"

// lockKey serialises migrate runs on one database (pg_advisory_lock).
const lockKey int64 = 0x6d6564_6d6967 // "med" "mig"

// File is one migration file.
type File struct {
	Version int
	Name    string // the part after NNNN_, without .sql
	Path    string
	SQL     string
	SHA256  string // of the text with CRLF read as LF, so a Windows checkout hashes the same
}

// Applied is a row of schema_migrations.
type Applied struct {
	Version   int
	Name      string
	SHA256    string
	AppliedAt time.Time
}

var fileName = regexp.MustCompile(`^(\d{4})_([a-z0-9][a-z0-9_]*)\.sql$`)

// Load reads the migration files in dir, in order. Any other .sql file, a
// duplicate number or a gap in the numbering is an error.
func Load(dir string) ([]File, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, fmt.Errorf("read migrations: %w", err)
	}
	var files []File
	for _, e := range entries {
		if e.IsDir() || !strings.HasSuffix(e.Name(), ".sql") {
			continue
		}
		m := fileName.FindStringSubmatch(e.Name())
		if m == nil {
			return nil, fmt.Errorf("migration %s: the name must be NNNN_<lowercase_name>.sql", e.Name())
		}
		v, _ := strconv.Atoi(m[1])
		path := filepath.Join(dir, e.Name())
		data, err := os.ReadFile(path)
		if err != nil {
			return nil, err
		}
		text := strings.ReplaceAll(string(data), "\r\n", "\n")
		sum := sha256.Sum256([]byte(text))
		files = append(files, File{Version: v, Name: m[2], Path: path, SQL: text, SHA256: hex.EncodeToString(sum[:])})
	}
	sort.Slice(files, func(i, j int) bool { return files[i].Version < files[j].Version })
	for i, f := range files {
		if f.Version != i+1 {
			if i > 0 && f.Version == files[i-1].Version {
				return nil, fmt.Errorf("migrations %04d: two files have this number", f.Version)
			}
			return nil, fmt.Errorf("migrations: expected %04d next, found %04d_%s.sql", i+1, f.Version, f.Name)
		}
	}
	if len(files) == 0 {
		return nil, fmt.Errorf("no migrations in %s", dir)
	}
	return files, nil
}

// Error kinds a caller (the desktop launcher) shows its own fix for.
var (
	ErrHashMismatch = errors.New("an applied migration differs from the shipped file")
	ErrDowngrade    = errors.New("the database is newer than this build")
	ErrNotMigrated  = errors.New("the database has tables but no migration history")
)

// Pending says which files would be applied, after the same checks Run
// makes, without changing anything. A database with no bookkeeping table
// has no history; Run creates the table, Pending doesn't.
func Pending(ctx context.Context, conn *pgx.Conn, files []File) ([]File, error) {
	var exists bool
	if err := conn.QueryRow(ctx, `SELECT to_regclass($1) IS NOT NULL`, MetaSchema+".schema_migrations").Scan(&exists); err != nil {
		return nil, err
	}
	var applied []Applied
	if exists {
		var err error
		if applied, err = History(ctx, conn); err != nil {
			return nil, err
		}
	}
	return check(ctx, conn, files, applied)
}

// Run applies every pending file, then runs each of roleScripts. It
// returns the files it applied. On an error the file in flight is rolled
// back and the ones before it stay applied.
func Run(ctx context.Context, conn *pgx.Conn, files []File, roleScripts []string) ([]File, error) {
	if err := ensureMeta(ctx, conn); err != nil {
		return nil, err
	}
	if _, err := conn.Exec(ctx, "SELECT pg_advisory_lock($1)", lockKey); err != nil {
		return nil, err
	}
	defer func() { _, _ = conn.Exec(context.Background(), "SELECT pg_advisory_unlock($1)", lockKey) }()

	applied, err := History(ctx, conn)
	if err != nil {
		return nil, err
	}
	pending, err := check(ctx, conn, files, applied)
	if err != nil {
		return nil, err
	}
	var done []File
	for _, f := range pending {
		if err := applyOne(ctx, conn, f); err != nil {
			return done, fmt.Errorf("migration %04d_%s.sql (rolled back): %w", f.Version, f.Name, err)
		}
		done = append(done, f)
	}
	for _, path := range roleScripts {
		if err := runScript(ctx, conn, path); err != nil {
			return done, fmt.Errorf("%s: %w", filepath.Base(path), err)
		}
	}
	return done, nil
}

// History lists the applied migrations, oldest first.
func History(ctx context.Context, conn *pgx.Conn) ([]Applied, error) {
	rows, err := conn.Query(ctx, `SELECT version, name, sha256, applied_at FROM `+MetaSchema+`.schema_migrations ORDER BY version`)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(r pgx.CollectableRow) (Applied, error) {
		var a Applied
		err := r.Scan(&a.Version, &a.Name, &a.SHA256, &a.AppliedAt)
		return a, err
	})
}

// check compares the history with the shipped files and returns the
// pending ones.
func check(ctx context.Context, conn *pgx.Conn, files []File, applied []Applied) ([]File, error) {
	byVersion := map[int]File{}
	latest := 0
	for _, f := range files {
		byVersion[f.Version] = f
		latest = max(latest, f.Version)
	}
	done := map[int]bool{}
	for _, a := range applied {
		f, ok := byVersion[a.Version]
		if !ok {
			return nil, fmt.Errorf("%w: it has migration %04d_%s, and this build ships up to %04d", ErrDowngrade, a.Version, a.Name, latest)
		}
		if f.SHA256 != a.SHA256 && a.Version == 1 {
			return nil, fmt.Errorf("%w: this database is from before IntelliDocs' fresh start (its 0001_%s.sql has SHA-256 %s, this release's baseline %s); back it up and start with a new, empty database", ErrHashMismatch, a.Name, a.SHA256, f.SHA256)
		}
		if f.SHA256 != a.SHA256 {
			return nil, fmt.Errorf("%w: %04d_%s.sql was applied with SHA-256 %s, the shipped file has %s", ErrHashMismatch, a.Version, f.Name, a.SHA256, f.SHA256)
		}
		done[a.Version] = true
	}
	if len(applied) == 0 {
		var tables int
		if err := conn.QueryRow(ctx, `SELECT count(*) FROM pg_catalog.pg_tables WHERE schemaname = 'public'`).Scan(&tables); err != nil {
			return nil, err
		}
		if tables > 0 {
			return nil, fmt.Errorf("%w: it was probably loaded from db/schema.sql, which is for development; migrate an empty database", ErrNotMigrated)
		}
	}
	// Versions are applied in order, so the history is 1..k; a hole means
	// it was edited by hand.
	for i, a := range applied {
		if a.Version != i+1 {
			return nil, fmt.Errorf("the migration history skips %04d", i+1)
		}
	}
	var pending []File
	for _, f := range files {
		if !done[f.Version] {
			pending = append(pending, f)
		}
	}
	return pending, nil
}

func ensureMeta(ctx context.Context, conn *pgx.Conn) error {
	_, err := conn.Exec(ctx, `CREATE SCHEMA IF NOT EXISTS `+MetaSchema+`;
CREATE TABLE IF NOT EXISTS `+MetaSchema+`.schema_migrations (
    version    integer PRIMARY KEY CHECK (version > 0),
    name       text NOT NULL,
    sha256     text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    applied_at timestamptz NOT NULL DEFAULT now()
)`, pgx.QueryExecModeSimpleProtocol)
	return err
}

func applyOne(ctx context.Context, conn *pgx.Conn, f File) error {
	tx, err := conn.Begin(ctx)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback(context.Background()) }()
	// Simple protocol: a file holds many statements.
	if _, err := tx.Exec(ctx, f.SQL, pgx.QueryExecModeSimpleProtocol); err != nil {
		return err
	}
	if _, err := tx.Exec(ctx, `INSERT INTO `+MetaSchema+`.schema_migrations (version, name, sha256) VALUES ($1, $2, $3)`,
		f.Version, f.Name, f.SHA256); err != nil {
		return err
	}
	return tx.Commit(ctx)
}

func runScript(ctx context.Context, conn *pgx.Conn, path string) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	tx, err := conn.Begin(ctx)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback(context.Background()) }()
	if _, err := tx.Exec(ctx, string(data), pgx.QueryExecModeSimpleProtocol); err != nil {
		return err
	}
	return tx.Commit(ctx)
}
