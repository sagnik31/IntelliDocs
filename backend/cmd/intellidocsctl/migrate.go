package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"github.com/jackc/pgx/v5"

	"backend/internal/migrate"
)

// migrateCmd applies the pending files in <db-dir>/migrations, then re-runs
// the role scripts beside them so new tables get their grants. DATABASE_URL
// must name a superuser (the role scripts create roles). With --check it
// only lists what would be applied. See docs/adr/0014-desktop-release.md.
func migrateCmd(ctx context.Context, dsn string, args []string, out io.Writer) error {
	fs := flag.NewFlagSet("migrate", flag.ContinueOnError)
	dbDir := fs.String("db-dir", "", "folder holding migrations/, api_role.sql and ai_service_role.sql (default: found from the executable or the working directory)")
	check := fs.Bool("check", false, "list the pending migrations and change nothing")
	if err := fs.Parse(args); err != nil {
		return err
	}
	dir := *dbDir
	if dir == "" {
		var err error
		if dir, err = findDBDir(); err != nil {
			return err
		}
	}
	files, err := migrate.Load(filepath.Join(dir, "migrations"))
	if err != nil {
		return err
	}
	conn, err := pgx.Connect(ctx, dsn)
	if err != nil {
		return fmt.Errorf("connect: %w", err)
	}
	defer conn.Close(context.Background())

	if *check {
		pending, err := migrate.Pending(ctx, conn, files)
		if err != nil {
			return err
		}
		for _, f := range pending {
			fmt.Fprintf(out, "pending %04d_%s\n", f.Version, f.Name)
		}
		fmt.Fprintf(out, "%d pending of %d\n", len(pending), len(files))
		return nil
	}
	roles := []string{filepath.Join(dir, "api_role.sql"), filepath.Join(dir, "ai_service_role.sql")}
	done, err := migrate.Run(ctx, conn, files, roles)
	for _, f := range done {
		fmt.Fprintf(out, "applied %04d_%s\n", f.Version, f.Name)
	}
	if err != nil {
		return err
	}
	fmt.Fprintf(out, "database at %04d (%d applied now); role grants refreshed\n", files[len(files)-1].Version, len(done))
	return nil
}

// findDBDir looks for a db folder holding migrations/ next to the
// executable (an installed copy), then in the working directory and its
// parents (a checkout).
func findDBDir() (string, error) {
	var starts []string
	if exe, err := os.Executable(); err == nil {
		starts = append(starts, filepath.Join(filepath.Dir(exe), "db"))
	}
	if wd, err := os.Getwd(); err == nil {
		for d := wd; ; d = filepath.Dir(d) {
			starts = append(starts, filepath.Join(d, "db"))
			if filepath.Dir(d) == d {
				break
			}
		}
	}
	for _, d := range starts {
		if st, err := os.Stat(filepath.Join(d, "migrations")); err == nil && st.IsDir() {
			return d, nil
		}
	}
	return "", errors.New("no db/migrations folder found: pass --db-dir")
}
