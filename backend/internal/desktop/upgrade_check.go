package desktop

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"path/filepath"
	"sort"
	"strings"

	"github.com/jackc/pgx/v5"

	"backend/internal/migrate"
)

// The self-test's upgrade check (intellidocs.exe --selftest --upgrade-from):
// a new data folder gets an older release's database from an upgrade
// fixture, the launcher then starts as it would after an update (a backup,
// then the pending migrations), and the API must list the fixture's
// folders and documents. See docs/adr/0014-desktop-release.md.

// SeedFixture is an Options.BeforeMigrate that creates intellidocs and loads
// fx into it at the fixture's version. It refuses a data folder that
// already has a database.
func SeedFixture(fx migrate.Fixture) func(ctx context.Context, pg *Postgres) error {
	return func(ctx context.Context, pg *Postgres) error {
		created, err := pg.EnsureDatabase(ctx)
		if err != nil {
			return err
		}
		if !created {
			return Failuref(FixDataFolder, "the upgrade check needs a new data folder; this one has a database")
		}
		files, err := migrate.Load(filepath.Join(pg.L.DBDir(), "migrations"))
		if err != nil {
			return Failure(FixBrokenInstall, err)
		}
		conn, err := pgx.Connect(ctx, pg.SuperURL(DatabaseName))
		if err != nil {
			return Failure(FixDatabase, err)
		}
		defer conn.Close(context.Background())
		if err := fx.Seed(ctx, conn, files); err != nil {
			return Failure(FixMigrationFailed, err)
		}
		return nil
	}
}

// CheckUpgrade checks what the launcher's Migrate did for a fixture: a
// backup first, and every migration after the fixture's version applied.
// A fixture at the newest migration has nothing to apply, and the launcher
// takes no backup then.
func CheckUpgrade(res MigrateResult, fx migrate.Fixture, shipped int) error {
	if shipped > fx.Version && res.Backup == "" {
		return fmt.Errorf("no backup was taken before the upgrade")
	}
	if want := shipped - fx.Version; len(res.Applied) != want {
		return fmt.Errorf("applied %d migrations, want %d (%04d to %04d)", len(res.Applied), want, fx.Version+1, shipped)
	}
	return nil
}

// CheckFixture signs in to the running API on port with a launch token,
// as the app window does, and checks that the folder list and the
// documents list are exactly the fixture's.
func CheckFixture(ctx context.Context, client *http.Client, port int, internalToken string, want migrate.FixtureExpect) error {
	launch, err := MintLaunchURL(ctx, client, port, internalToken)
	if err != nil {
		return err
	}
	_, token, ok := strings.Cut(launch, "#launch=")
	if !ok || token == "" {
		return fmt.Errorf("the launch address has no token")
	}
	base := fmt.Sprintf("http://127.0.0.1:%d/api", port)
	body, _ := json.Marshal(map[string]string{"token": token})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/auth/desktop-launch", bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Requested-With", "intellidocs")
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 1<<16))
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("signing in with the launch token: %s", resp.Status)
	}
	// The session cookie is Secure, which a cookie jar won't send over
	// http; the app's origin is loopback, so pass it on by hand.
	cookies := resp.Cookies()
	if len(cookies) == 0 {
		return fmt.Errorf("signing in set no cookie")
	}
	get := func(path string, out any) error {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, base+path, nil)
		if err != nil {
			return err
		}
		for _, c := range cookies {
			req.AddCookie(&http.Cookie{Name: c.Name, Value: c.Value})
		}
		resp, err := client.Do(req)
		if err != nil {
			return err
		}
		defer resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			return fmt.Errorf("GET %s: %s", path, resp.Status)
		}
		return json.NewDecoder(io.LimitReader(resp.Body, 8<<20)).Decode(out)
	}

	var folders []migrate.FixtureFolder
	if err := get("/folders", &folders); err != nil {
		return err
	}
	var docs struct {
		Documents []migrate.FixtureDocument `json:"documents"`
	}
	if err := get("/documents", &docs); err != nil {
		return err
	}
	if got, exp := folderLines(folders), folderLines(want.Folders); got != exp {
		return fmt.Errorf("the API lists these folders:\n%s\nwant:\n%s", got, exp)
	}
	if got, exp := documentLines(docs.Documents), documentLines(want.Documents); got != exp {
		return fmt.Errorf("the API lists these documents:\n%s\nwant:\n%s", got, exp)
	}
	return nil
}

func folderLines(fs []migrate.FixtureFolder) string {
	var out []string
	for _, f := range fs {
		out = append(out, fmt.Sprintf("%s %s %q %d", f.ID, f.Kind, f.Name, f.Documents))
	}
	sort.Strings(out)
	return strings.Join(out, "\n")
}

func documentLines(ds []migrate.FixtureDocument) string {
	var out []string
	for _, d := range ds {
		out = append(out, d.DocumentID+" "+d.Status)
	}
	sort.Strings(out)
	return strings.Join(out, "\n")
}
