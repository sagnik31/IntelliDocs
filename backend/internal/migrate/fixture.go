package migrate

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/jackc/pgx/v5"
)

// Fixture is an upgrade fixture (db/upgrade-fixtures/NNNN_<name>.sql):
// synthetic data in a database at migration Version, and what the app must
// still show once that database is upgraded to the current schema. The
// release's self-test and this package's tests load it, so a migration
// that breaks an installed copy's data fails before it ships.
// See docs/adr/0014-desktop-release.md.
type Fixture struct {
	Path    string
	Version int
	SQL     string
	Expect  FixtureExpect
}

// FixtureExpect is the fixture's .json beside its .sql: the live patients
// and the live documents, with their status, that the upgraded API lists.
type FixtureExpect struct {
	Patients  []FixturePatient  `json:"patients"`
	Documents []FixtureDocument `json:"documents"`
}

type FixturePatient struct {
	ID       string  `json:"id"`
	FullName string  `json:"full_name"`
	MRN      *string `json:"mrn"`
}

type FixtureDocument struct {
	DocumentID string `json:"document_id"`
	Status     string `json:"status"`
}

// LoadFixture reads a fixture's .sql and the .json beside it; the version
// is the number its name starts with, as for a migration.
func LoadFixture(path string) (Fixture, error) {
	fx := Fixture{Path: path}
	m := fileName.FindStringSubmatch(filepath.Base(path))
	if m == nil {
		return fx, fmt.Errorf("%s: an upgrade fixture is named NNNN_<name>.sql after the migration it stands at", filepath.Base(path))
	}
	fx.Version, _ = strconv.Atoi(m[1])
	data, err := os.ReadFile(path)
	if err != nil {
		return fx, err
	}
	fx.SQL = string(data)
	exp, err := os.ReadFile(strings.TrimSuffix(path, ".sql") + ".json")
	if err != nil {
		return fx, fmt.Errorf("the fixture's expectations: %w", err)
	}
	if err := json.Unmarshal(exp, &fx.Expect); err != nil {
		return fx, fmt.Errorf("%s: %w", filepath.Base(strings.TrimSuffix(path, ".sql")+".json"), err)
	}
	if len(fx.Expect.Patients) == 0 || len(fx.Expect.Documents) == 0 {
		return fx, fmt.Errorf("%s: expects no patients or no documents, so it would check nothing", filepath.Base(path))
	}
	return fx, nil
}

// Seed brings an empty database to the fixture's version with files
// (without the role scripts, which the upgrade runs) and loads its data in
// one transaction. files are the shipped migrations; the fixture's version
// must be one of them and not the newest, or there is nothing to upgrade.
func (fx Fixture) Seed(ctx context.Context, conn *pgx.Conn, files []File) error {
	var upTo []File
	for _, f := range files {
		if f.Version <= fx.Version {
			upTo = append(upTo, f)
		}
	}
	if len(upTo) == 0 || upTo[len(upTo)-1].Version != fx.Version {
		return fmt.Errorf("fixture %04d: no shipped migration has that number", fx.Version)
	}
	if len(upTo) == len(files) {
		return fmt.Errorf("fixture %04d: the newest migration, so an upgrade applies nothing", fx.Version)
	}
	applied, err := History(ctx, conn)
	if err == nil && len(applied) > 0 {
		return fmt.Errorf("fixture %04d: the database already has migrations", fx.Version)
	}
	if _, err := Run(ctx, conn, upTo, nil); err != nil {
		return err
	}
	tx, err := conn.Begin(ctx)
	if err != nil {
		return err
	}
	defer func() { _ = tx.Rollback(context.Background()) }()
	if _, err := tx.Exec(ctx, fx.SQL, pgx.QueryExecModeSimpleProtocol); err != nil {
		return fmt.Errorf("fixture %s: %w", filepath.Base(fx.Path), err)
	}
	return tx.Commit(ctx)
}
