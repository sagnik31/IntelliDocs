package desktop

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"testing"

	"backend/internal/migrate"
)

var fixtureWant = migrate.FixtureExpect{
	Folders: []migrate.FixtureFolder{
		{ID: "f1", Kind: "entity", Name: "One", Documents: 1},
		{ID: "f2", Kind: "custom", Name: "Two", Documents: 1},
	},
	Documents: []migrate.FixtureDocument{
		{DocumentID: "d1", Status: "checks_passed"},
		{DocumentID: "d2", Status: "verified"},
	},
}

// fakeAPI answers the routes CheckFixture uses, as the API does in
// desktop mode: a launch token for the internal token, a Secure session
// cookie for the launch token, and the two lists for that cookie only.
func fakeAPI(t *testing.T, folders any, documents any) int {
	t.Helper()
	mux := http.NewServeMux()
	mux.HandleFunc("/api/internal/desktop/launch-token", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.Header.Get("X-Internal-Token") != "itok" {
			http.Error(w, "no", http.StatusUnauthorized)
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]string{"token": "launch-1"})
	})
	mux.HandleFunc("/api/auth/desktop-launch", func(w http.ResponseWriter, r *http.Request) {
		var req struct{ Token string }
		_ = json.NewDecoder(r.Body).Decode(&req)
		if r.Header.Get("X-Requested-With") != "intellidocs" || req.Token != "launch-1" {
			http.Error(w, "no", http.StatusUnauthorized)
			return
		}
		http.SetCookie(w, &http.Cookie{Name: "intellidocs_session", Value: "s1", Secure: true, HttpOnly: true, Path: "/"})
		_, _ = w.Write([]byte(`{}`))
	})
	list := func(v any) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) {
			if c, err := r.Cookie("intellidocs_session"); err != nil || c.Value != "s1" {
				http.Error(w, "no session", http.StatusUnauthorized)
				return
			}
			_ = json.NewEncoder(w).Encode(v)
		}
	}
	mux.HandleFunc("/api/folders", list(folders))
	mux.HandleFunc("/api/documents", list(documents))
	srv := httptest.NewServer(mux)
	t.Cleanup(srv.Close)
	u, _ := url.Parse(srv.URL)
	port, _ := strconv.Atoi(u.Port())
	return port
}

func TestCheckFixtureSignsInAndFindsTheFixturesData(t *testing.T) {
	// The API adds fields of its own; extra fields don't matter, the
	// order doesn't either.
	folders := []map[string]any{
		{"id": "f2", "kind": "custom", "name": "Two", "documents": 1, "attention": 0},
		{"id": "f1", "kind": "entity", "name": "One", "documents": 1, "domain": "medical"},
	}
	docs := map[string]any{"documents": []map[string]any{
		{"document_id": "d2", "status": "verified", "folder_id": "f2"},
		{"document_id": "d1", "status": "checks_passed", "folder_id": "f1"},
	}}
	port := fakeAPI(t, folders, docs)
	if err := CheckFixture(t.Context(), http.DefaultClient, port, "itok", fixtureWant); err != nil {
		t.Fatal(err)
	}
	if err := CheckFixture(t.Context(), http.DefaultClient, port, "wrong", fixtureWant); err == nil {
		t.Error("passed without a launch token")
	}
}

func TestCheckFixtureFailsOnLostChangedOrUncoveredData(t *testing.T) {
	both := []map[string]any{{"id": "f1", "kind": "entity", "name": "One", "documents": 1}, {"id": "f2", "kind": "custom", "name": "Two", "documents": 1}}
	okDocs := map[string]any{"documents": []map[string]any{
		{"document_id": "d1", "status": "checks_passed"}, {"document_id": "d2", "status": "verified"}}}
	cases := map[string]struct {
		folders, docs any
		want          string
	}{
		"a lost folder":   {both[:1], okDocs, "folders"},
		"a count changed": {[]map[string]any{both[0], {"id": "f2", "kind": "custom", "name": "Two", "documents": 0}}, okDocs, "folders"},
		"a name changed":  {[]map[string]any{both[0], {"id": "f2", "kind": "custom", "name": "Too", "documents": 1}}, okDocs, "folders"},
		"a deleted document shown": {both, map[string]any{"documents": []map[string]any{
			{"document_id": "d1", "status": "checks_passed"}, {"document_id": "d2", "status": "verified"},
			{"document_id": "d3", "status": "failed"}}}, "documents"},
		"a status changed": {both, map[string]any{"documents": []map[string]any{
			{"document_id": "d1", "status": "verified"}, {"document_id": "d2", "status": "verified"}}}, "documents"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			port := fakeAPI(t, c.folders, c.docs)
			err := CheckFixture(t.Context(), http.DefaultClient, port, "itok", fixtureWant)
			if err == nil || !strings.Contains(err.Error(), c.want) {
				t.Errorf("got %v, want an error about %s", err, c.want)
			}
		})
	}
}

func TestCheckUpgradeWantsABackupAndEveryLaterMigration(t *testing.T) {
	fx := migrate.Fixture{Version: 1}
	three := []migrate.File{{Version: 2}, {Version: 3}, {Version: 4}}
	if err := CheckUpgrade(MigrateResult{Backup: "b.dump", Applied: three}, fx, 4); err != nil {
		t.Error(err)
	}
	if err := CheckUpgrade(MigrateResult{Applied: three}, fx, 4); err == nil {
		t.Error("passed without a backup")
	}
	if err := CheckUpgrade(MigrateResult{Backup: "b.dump", Applied: three[:2]}, fx, 4); err == nil {
		t.Error("passed with a migration left out")
	}
	// A fixture at the newest migration: nothing to apply, so no backup.
	if err := CheckUpgrade(MigrateResult{}, fx, 1); err != nil {
		t.Errorf("a fixture at the newest migration: %v", err)
	}
	if err := CheckUpgrade(MigrateResult{Applied: three[:1]}, fx, 1); err == nil {
		t.Error("passed with a migration applied past the newest")
	}
}
