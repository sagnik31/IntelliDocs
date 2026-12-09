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

func strp(s string) *string { return &s }

var fixtureWant = migrate.FixtureExpect{
	Patients: []migrate.FixturePatient{
		{ID: "p1", FullName: "One", MRN: strp("M1")},
		{ID: "p2", FullName: "Two", MRN: strp("M2")},
	},
	Documents: []migrate.FixtureDocument{
		{DocumentID: "d1", Status: "checks_passed"},
		{DocumentID: "d2", Status: "verified"},
	},
}

// fakeAPI answers the routes CheckFixture uses, as the API does in
// desktop mode: a launch token for the internal token, a Secure session
// cookie for the launch token, and the two lists for that cookie only.
func fakeAPI(t *testing.T, patients any, documents any) int {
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
	mux.HandleFunc("/api/patients", list(patients))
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
	patients := []map[string]any{
		{"id": "p2", "full_name": "Two", "mrn": "M2", "attention": 0},
		{"id": "p1", "full_name": "One", "mrn": "M1"},
	}
	docs := map[string]any{"documents": []map[string]any{
		{"document_id": "d2", "status": "verified", "patient_id": "p2"},
		{"document_id": "d1", "status": "checks_passed", "patient_id": "p1"},
	}}
	port := fakeAPI(t, patients, docs)
	if err := CheckFixture(t.Context(), http.DefaultClient, port, "itok", fixtureWant); err != nil {
		t.Fatal(err)
	}
	if err := CheckFixture(t.Context(), http.DefaultClient, port, "wrong", fixtureWant); err == nil {
		t.Error("passed without a launch token")
	}
}

func TestCheckFixtureFailsOnLostChangedOrUncoveredData(t *testing.T) {
	both := []map[string]any{{"id": "p1", "full_name": "One", "mrn": "M1"}, {"id": "p2", "full_name": "Two", "mrn": "M2"}}
	okDocs := map[string]any{"documents": []map[string]any{
		{"document_id": "d1", "status": "checks_passed"}, {"document_id": "d2", "status": "verified"}}}
	cases := map[string]struct {
		patients, docs any
		want           string
	}{
		"a lost patient": {both[:1], okDocs, "patients"},
		"an MRN changed": {[]map[string]any{both[0], {"id": "p2", "full_name": "Two", "mrn": nil}}, okDocs, "patients"},
		"a deleted document shown": {both, map[string]any{"documents": []map[string]any{
			{"document_id": "d1", "status": "checks_passed"}, {"document_id": "d2", "status": "verified"},
			{"document_id": "d3", "status": "failed"}}}, "documents"},
		"a status changed": {both, map[string]any{"documents": []map[string]any{
			{"document_id": "d1", "status": "verified"}, {"document_id": "d2", "status": "verified"}}}, "documents"},
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			port := fakeAPI(t, c.patients, c.docs)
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
}
