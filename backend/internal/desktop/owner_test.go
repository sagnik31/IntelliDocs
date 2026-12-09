package desktop

// The owner tests run against a throwaway database
// (intellidocs_test_go_owner_*) made from db/schema.sql on the admin
// connection from INTELLIDOCS_TEST_ADMIN_URL (default: the local postgres
// database). They are skipped when Postgres or psql is unavailable;
// INTELLIDOCS_REQUIRE_DB=1 makes that a failure.

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"testing"
	"time"

	"backend/internal/auth"
	"backend/internal/db"

	"github.com/jackc/pgx/v5"
)

func ownerTestStore(t *testing.T) *db.Store {
	t.Helper()
	skip := func(why string, err error) {
		if os.Getenv("INTELLIDOCS_REQUIRE_DB") == "1" {
			t.Fatalf("database tests required: %s: %v", why, err)
		}
		t.Skipf("%s: %v", why, err)
	}
	psql, err := exec.LookPath("psql")
	if err != nil {
		skip("psql is not on PATH", err)
	}
	adminURL := os.Getenv("INTELLIDOCS_TEST_ADMIN_URL")
	if adminURL == "" {
		adminURL = "postgres://postgres:postgres@localhost:5432/postgres?sslmode=disable"
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	admin, err := pgx.Connect(ctx, adminURL)
	if err != nil {
		skip("postgres is unreachable", err)
	}
	b := make([]byte, 4)
	_, _ = rand.Read(b)
	name := "intellidocs_test_go_owner_" + hex.EncodeToString(b)
	if _, err := admin.Exec(ctx, "CREATE DATABASE "+name); err != nil {
		admin.Close(context.Background())
		t.Fatal(err)
	}
	t.Cleanup(func() {
		_, _ = admin.Exec(context.Background(), "DROP DATABASE IF EXISTS "+name+" WITH (FORCE)")
		admin.Close(context.Background())
	})
	u, _ := url.Parse(adminURL)
	u.Path = "/" + name
	_, thisFile, _, _ := runtime.Caller(0)
	schema := filepath.Join(filepath.Dir(thisFile), "..", "..", "..", "db", "schema.sql")
	if out, err := exec.Command(psql, "-q", "-v", "ON_ERROR_STOP=1", "-d", u.String(), "-f", schema).CombinedOutput(); err != nil {
		t.Fatalf("load schema: %v\n%s", err, out)
	}
	store, err := db.New(ctx, u.String())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(store.Close)
	return store
}

// signInAsLaunchDoes checks the account the way the launch exchange does,
// then records a login against its stored hash.
func signInAsLaunchDoes(t *testing.T, store *db.Store, email string, now time.Time) {
	t.Helper()
	ctx := context.Background()
	u, err := store.GetUserByEmail(ctx, email)
	if err != nil || u == nil {
		t.Fatalf("owner: %v, %v", u, err)
	}
	if u.Status != db.StatusActive || u.PasswordHash == nil {
		t.Fatalf("the owner is %s (password set: %v), which the launch exchange refuses", u.Status, u.PasswordHash != nil)
	}
	_, hash, err := auth.NewToken()
	if err != nil {
		t.Fatal(err)
	}
	sess := db.Session{TokenHash: hash, UserID: u.ID, CreatedAt: now, LastSeenAt: now, ExpiresAt: now.Add(time.Hour)}
	if err := store.RecordLogin(ctx, db.Login{UserID: u.ID, VerifiedHash: *u.PasswordHash, Session: sess, At: now}, nil); err != nil {
		t.Fatalf("sign-in: %v", err)
	}
}

func TestTheOwnerIsCreatedActive(t *testing.T) {
	store := ownerTestStore(t)
	now := time.Now()
	made, err := ensureOwner(context.Background(), store, "owner@this.computer", "Owner", now)
	if err != nil || !made {
		t.Fatalf("made %v, %v", made, err)
	}
	signInAsLaunchDoes(t, store, "owner@this.computer", now)
	if made, err := ensureOwner(context.Background(), store, "owner@this.computer", "Owner", now); err != nil || made {
		t.Errorf("a second run: made %v, %v", made, err)
	}
}

// A first run interrupted after the account was created, before its
// password was set, is finished by the next start.
func TestAnInterruptedOwnerSetupIsFinished(t *testing.T) {
	store := ownerTestStore(t)
	ctx := context.Background()
	org, err := store.CreateOrganization(ctx, "This computer")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := store.CreateUser(ctx, db.NewUser{OrgID: org.ID, Email: "owner@this.computer", FullName: "Owner",
		Roles: []string{db.RoleClinician, db.RoleAdmin}}, nil); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	made, err := ensureOwner(ctx, store, "owner@this.computer", "Owner", now)
	if err != nil || !made {
		t.Fatalf("made %v, %v", made, err)
	}
	signInAsLaunchDoes(t, store, "owner@this.computer", now)
	orgs, _ := store.ListOrganizations(ctx)
	if len(orgs) != 1 {
		t.Errorf("%d organisations", len(orgs))
	}
}

// A disabled owner stays disabled.
func TestADisabledOwnerIsLeftAlone(t *testing.T) {
	store := ownerTestStore(t)
	ctx := context.Background()
	now := time.Now()
	if _, err := ensureOwner(ctx, store, "owner@this.computer", "Owner", now); err != nil {
		t.Fatal(err)
	}
	u, _ := store.GetUserByEmail(ctx, "owner@this.computer")
	if err := store.SetUserStatus(ctx, u.ID, db.StatusDisabled, nil); err != nil {
		t.Fatal(err)
	}
	if made, err := ensureOwner(ctx, store, "owner@this.computer", "Owner", now); err != nil || made {
		t.Errorf("made %v, %v", made, err)
	}
	if u, _ := store.GetUserByEmail(ctx, "owner@this.computer"); u.Status != db.StatusDisabled {
		t.Errorf("status %s", u.Status)
	}
}
