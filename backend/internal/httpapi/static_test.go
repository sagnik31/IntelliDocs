package httpapi

import (
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"
	"testing"

	"backend/internal/db"
)

// builtApp writes a small stand-in for frontend/dist.
func builtApp(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	files := map[string]string{
		"index.html":         "<!doctype html><title>IntelliDocs</title><div id=root></div>",
		"assets/app-1a2b.js": "console.log(1)",
		"favicon.svg":        "<svg/>",
	}
	for name, body := range files {
		p := filepath.Join(dir, filepath.FromSlash(name))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func get(t *testing.T, h http.Handler, path, host string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(http.MethodGet, path, nil)
	if host != "" {
		req.Host = host
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestTheServerServesTheBuiltAppWithItsPolicy(t *testing.T) {
	e := newTestEnvWith(t, func(c *Config) { c.StaticDir = builtApp(t) })
	for path, want := range map[string]string{
		"/":                    "<div id=root>",
		"/index.html":          "<div id=root>",
		"/assets/app-1a2b.js":  "console.log",
		"/favicon.svg":         "<svg/>",
		"/patients/123":        "<div id=root>", // an app route: index.html
		"/documents/abc/audit": "<div id=root>",
	} {
		rec := get(t, e.server, path, "")
		if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), want) {
			t.Errorf("GET %s = %d %q", path, rec.Code, rec.Body.String())
			continue
		}
		h := rec.Header()
		if h.Get("Content-Security-Policy") != AppPolicy || h.Get("X-Frame-Options") != "DENY" ||
			h.Get("X-Content-Type-Options") != "nosniff" || h.Get("Referrer-Policy") != "no-referrer" {
			t.Errorf("GET %s headers = %v", path, h)
		}
	}
	if c := get(t, e.server, "/", "").Header().Get("Cache-Control"); c != "no-cache" {
		t.Errorf("index.html Cache-Control = %q", c)
	}
	if c := get(t, e.server, "/assets/app-1a2b.js", "").Header().Get("Cache-Control"); !strings.Contains(c, "immutable") {
		t.Errorf("asset Cache-Control = %q", c)
	}
}

func TestAMissingAssetOrAPathOutsideTheAppIsNotServed(t *testing.T) {
	app := builtApp(t)
	secret := filepath.Join(filepath.Dir(app), "secret.txt")
	if err := os.WriteFile(secret, []byte("outside"), 0o600); err != nil {
		t.Fatal(err)
	}
	e := newTestEnvWith(t, func(c *Config) { c.StaticDir = app })
	for _, path := range []string{"/assets/missing.js", "/../secret.txt", "/%2e%2e/secret.txt", "/assets/"} {
		rec := get(t, e.server, path, "")
		if strings.Contains(rec.Body.String(), "outside") || strings.Contains(rec.Body.String(), "console.log") {
			t.Errorf("GET %s served %q", path, rec.Body.String())
		}
	}
	if rec := get(t, e.server, "/assets/missing.js", ""); rec.Code != http.StatusNotFound {
		t.Errorf("missing asset = %d", rec.Code)
	}
	req := httptest.NewRequest(http.MethodPost, "/patients", nil)
	rec := httptest.NewRecorder()
	e.server.ServeHTTP(rec, req)
	if rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("POST to an app route = %d, want 405 (the API is under /api)", rec.Code)
	}
}

func TestTheAPIIsUnderItsPrefixWhenTheAppIsServed(t *testing.T) {
	e := newTestEnvWith(t, func(c *Config) { c.StaticDir = builtApp(t) })
	if rec := get(t, e.server, "/api/healthz", ""); rec.Code != http.StatusOK || rec.Body.String() != "ok" {
		t.Errorf("/api/healthz = %d %q", rec.Code, rec.Body.String())
	}
	// The API's own headers, not the app's.
	if rec := get(t, e.server, "/api/healthz", ""); rec.Header().Get("Content-Security-Policy") != "default-src 'none'; frame-ancestors 'none'" {
		t.Errorf("API CSP = %q", rec.Header().Get("Content-Security-Policy"))
	}
	if rec := get(t, e.server, "/api/auth/me", ""); rec.Code != http.StatusUnauthorized {
		t.Errorf("/api/auth/me = %d, want 401", rec.Code)
	}
	// A login through the prefix, and its session, work as without one.
	e.store.addUser("prefix@example.com", db.StatusActive)
	login := e.postJSON("/api/auth/login", "", map[string]string{"email": "prefix@example.com", "password": testPassword})
	if login.Code != http.StatusOK {
		t.Fatalf("POST /api/auth/login = %d %s", login.Code, login.Body.String())
	}
	session := sessionCookieFrom(t, login).Value
	req := httptest.NewRequest(http.MethodGet, "/api/auth/me", nil)
	req.AddCookie(&http.Cookie{Name: sessionCookie, Value: session})
	rec := httptest.NewRecorder()
	e.server.ServeHTTP(rec, req)
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "prefix@example.com") {
		t.Errorf("/api/auth/me logged in = %d %s", rec.Code, rec.Body.String())
	}
	// /apix is not the API.
	if rec := get(t, e.server, "/apix", ""); !strings.Contains(rec.Body.String(), "<div id=root>") {
		t.Errorf("/apix = %d %q", rec.Code, rec.Body.String())
	}
}

func TestWithoutTheAppTheAPIStaysAtTheRoot(t *testing.T) {
	e := newTestEnv(t)
	if rec := get(t, e.server, "/healthz", ""); rec.Code != http.StatusOK {
		t.Errorf("/healthz = %d", rec.Code)
	}
}

func TestOnlyTheAllowedHostsAreAnswered(t *testing.T) {
	e := newTestEnvWith(t, func(c *Config) {
		c.StaticDir = builtApp(t)
		c.AllowedHosts = []string{"127.0.0.1:58080", "localhost:58080"}
	})
	for host, want := range map[string]int{
		"127.0.0.1:58080":         http.StatusOK,
		"LOCALHOST:58080":         http.StatusOK,
		"localhost:58081":         http.StatusMisdirectedRequest,
		"evil.example:58080":      http.StatusMisdirectedRequest, // DNS rebinding
		"127.0.0.1":               http.StatusMisdirectedRequest,
		"rebind.127.0.0.1.nip.io": http.StatusMisdirectedRequest,
	} {
		for _, path := range []string{"/", "/api/healthz"} {
			rec := get(t, e.server, path, host)
			if rec.Code != want {
				t.Errorf("Host %q %s = %d, want %d", host, path, rec.Code, want)
			}
		}
	}
}

// The app's policy here and in vite.config.js (which `vite preview` sends
// and frontend/src/csp.test.js checks) must be the same text.
func TestTheAppPolicyMatchesTheFrontendsOwn(t *testing.T) {
	_, thisFile, _, _ := runtime.Caller(0)
	data, err := os.ReadFile(filepath.Join(filepath.Dir(thisFile), "..", "..", "..", "frontend", "vite.config.js"))
	if err != nil {
		t.Fatal(err)
	}
	block := regexp.MustCompile(`(?s)export const APP_POLICY = \[(.*?)\]\.join\("; "\)`).FindSubmatch(data)
	if block == nil {
		t.Fatal("APP_POLICY not found in vite.config.js")
	}
	var parts []string
	for _, m := range regexp.MustCompile(`"([^"]*)"`).FindAllSubmatch(block[1], -1) {
		parts = append(parts, string(m[1]))
	}
	if got := strings.Join(parts, "; "); got != AppPolicy {
		t.Errorf("vite.config.js APP_POLICY = %q\nAppPolicy                = %q", got, AppPolicy)
	}
}
