package desktop

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"time"

	"github.com/jackc/pgx/v5"

	"backend/internal/auth"
	"backend/internal/db"
	"backend/internal/migrate"
)

// Least-privilege roles of ADR 0010, as db/api_role.sql and
// db/ai_service_role.sql create them.
const (
	APIRole       = "intellidocs_api"
	AIServiceRole = "intellidocs_ai"
)

// MigrateResult says what Migrate did.
type MigrateResult struct {
	Applied []migrate.File
	Backup  string // the backup taken first, when an existing database was upgraded
}

// Migrate brings intellidocs to this build's schema: on a new database every
// migration; on an existing one, when anything is pending, a backup first
// (keeping the last three), then the pending files. A refused history (an
// edited file, a newer database) changes nothing. The role scripts run
// after, and the two roles get their passwords.
func Migrate(ctx context.Context, pg *Postgres, s Secrets, fresh bool, lastVersion string, now time.Time) (MigrateResult, error) {
	var res MigrateResult
	files, err := migrate.Load(filepath.Join(pg.L.DBDir(), "migrations"))
	if err != nil {
		return res, Failure(FixBrokenInstall, err)
	}
	conn, err := pgx.Connect(ctx, pg.SuperURL(DatabaseName))
	if err != nil {
		return res, Failure(FixDatabase, err)
	}
	defer conn.Close(context.Background())

	pending, err := migrate.Pending(ctx, conn, files)
	if err != nil {
		return res, refusal(err)
	}
	if len(pending) > 0 && !fresh {
		if res.Backup, err = pg.Backup(ctx, lastVersion, now, 3); err != nil {
			return res, err
		}
	}
	roles := []string{filepath.Join(pg.L.DBDir(), "api_role.sql"), filepath.Join(pg.L.DBDir(), "ai_service_role.sql")}
	res.Applied, err = migrate.Run(ctx, conn, files, roles)
	if err != nil {
		return res, refusal(err)
	}
	// Role passwords: set every start, so a role script run elsewhere (which
	// creates the roles without one) can't leave them unable to log in.
	for role, pw := range map[string]string{APIRole: s.APIPassword, AIServiceRole: s.AIServicePassword} {
		if _, err := conn.Exec(ctx, fmt.Sprintf(`ALTER ROLE %s WITH LOGIN PASSWORD %s`,
			pgx.Identifier{role}.Sanitize(), quoteLiteral(pw))); err != nil {
			return res, Failure(FixDatabase, err)
		}
	}
	return res, nil
}

func refusal(err error) error {
	switch {
	case errors.Is(err, migrate.ErrHashMismatch), errors.Is(err, migrate.ErrDowngrade), errors.Is(err, migrate.ErrNotMigrated):
		return Failure(FixMigrationRefused, err)
	default:
		return Failure(FixMigrationFailed, err)
	}
}

// quoteLiteral quotes a generated secret (hex) as an SQL literal.
func quoteLiteral(s string) string {
	out := []byte{'\''}
	for i := 0; i < len(s); i++ {
		if s[i] == '\'' {
			out = append(out, '\'')
		}
		out = append(out, s[i])
	}
	return string(append(out, '\''))
}

// EnsureOwner creates the organisation and the owner account on the first
// run: both roles, active, with a random password nobody is told, since
// the launcher signs the owner in with a launch token. An owner left
// without a password by an interrupted first run is finished the same way;
// an active or disabled owner is left alone. made reports either change.
func EnsureOwner(ctx context.Context, pg *Postgres, s Secrets, fullName string, now time.Time) (made bool, err error) {
	store, err := db.New(ctx, pg.SuperURL(DatabaseName))
	if err != nil {
		return false, Failure(FixDatabase, err)
	}
	defer store.Close()
	return ensureOwner(ctx, store, s.OwnerEmail, fullName, now)
}

func ensureOwner(ctx context.Context, store *db.Store, email, fullName string, now time.Time) (bool, error) {
	u, err := store.GetUserByEmail(ctx, email)
	if err != nil {
		return false, Failure(FixDatabase, err)
	}
	if u != nil {
		if u.Status == db.StatusDisabled || (u.Status == db.StatusActive && u.PasswordHash != nil) {
			return false, nil
		}
		// Created, but the run stopped before its password was set: the
		// launch exchange refuses such an account, so finish it.
		return true, setOwnerPassword(ctx, store, u.ID, now)
	}
	orgs, err := store.ListOrganizations(ctx)
	if err != nil {
		return false, Failure(FixDatabase, err)
	}
	var orgID string
	if len(orgs) > 0 {
		orgID = orgs[0].ID
	} else {
		org, err := store.CreateOrganization(ctx, "This computer")
		if err != nil {
			return false, Failure(FixDatabase, err)
		}
		orgID = org.ID
	}
	if fullName == "" {
		fullName = "Owner"
	}
	u, err = store.CreateUser(ctx, db.NewUser{OrgID: orgID, Email: email, FullName: fullName,
		Roles: []string{db.RoleClinician, db.RoleAdmin}}, nil)
	if err != nil {
		return false, Failure(FixDatabase, err)
	}
	return true, setOwnerPassword(ctx, store, u.ID, now)
}

// setOwnerPassword gives the owner a random password through the setup
// path every account uses, so the account ends active like any other.
func setOwnerPassword(ctx context.Context, store *db.Store, userID string, now time.Time) error {
	_, hash, err := auth.NewToken()
	if err != nil {
		return err
	}
	if err := store.CreateOneTimeToken(ctx, db.OneTimeToken{TokenHash: hash, UserID: userID, Purpose: db.PurposeSetup,
		CreatedAt: now, ExpiresAt: now.Add(time.Hour)}, nil); err != nil {
		return Failure(FixDatabase, err)
	}
	password, err := randomSecret()
	if err != nil {
		return err
	}
	hasher, err := auth.NewHasher(auth.DefaultParams)
	if err != nil {
		return err
	}
	pwHash, err := hasher.Hash(password)
	if err != nil {
		return err
	}
	if _, err := store.CompletePasswordSetup(ctx, hash, pwHash, now, nil); err != nil {
		return Failure(FixDatabase, err)
	}
	return nil
}

// OwnerName is the Windows user's name, for the owner account.
func OwnerName() string {
	if n := os.Getenv("USERNAME"); n != "" {
		return n
	}
	return "Owner"
}
