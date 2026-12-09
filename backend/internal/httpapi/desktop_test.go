package httpapi

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"backend/internal/db"
)

const testOwner = "owner@desktop.intellidocs.test"

func desktopEnv(t *testing.T) *testEnv {
	t.Helper()
	e := newTestEnvWith(t, func(c *Config) {
		c.Mode = ModeDesktop
		c.DesktopOwner = testOwner
		c.DataDir = `C:\Users\someone\AppData\Local\IntelliDocs`
		c.Version = "v0.1.0"
	})
	e.store.addUser(testOwner, db.StatusActive, db.RoleClinician, db.RoleAdmin)
	return e
}

// mint asks for a launch token as the launcher does.
func (e *testEnv) mint(internalToken string) *httptest.ResponseRecorder {
	e.t.Helper()
	req := httptest.NewRequest(http.MethodPost, "/internal/desktop/launch-token", nil)
	req.Header.Set(csrfHeader, csrfValue)
	if internalToken != "" {
		req.Header.Set("X-Internal-Token", internalToken)
	}
	rec := httptest.NewRecorder()
	e.server.ServeHTTP(rec, req)
	return rec
}

func (e *testEnv) launchToken() string {
	e.t.Helper()
	rec := e.mint(testInternalToken)
	if rec.Code != http.StatusOK {
		e.t.Fatalf("mint: %d %s", rec.Code, rec.Body.String())
	}
	out := decodeJSON[map[string]any](e.t, rec)
	if out["expires_in"] != float64(60) {
		e.t.Errorf("expires_in = %v", out["expires_in"])
	}
	return out["token"].(string)
}

func (e *testEnv) launch(token string) *httptest.ResponseRecorder {
	e.t.Helper()
	return e.postJSON("/auth/desktop-launch", "", map[string]string{"token": token})
}

func TestOutsideDesktopModeTheLaunchRoutesDontExist(t *testing.T) {
	e := newTestEnv(t)
	if rec := e.mint(testInternalToken); rec.Code != http.StatusNotFound {
		t.Errorf("mint = %d", rec.Code)
	}
	if rec := e.launch("anything"); rec.Code != http.StatusNotFound {
		t.Errorf("launch = %d", rec.Code)
	}
	rec := e.do(http.MethodGet, "/auth/mode", "", nil, "")
	if decodeJSON[map[string]string](t, rec)["mode"] != "standard" {
		t.Errorf("mode = %s", rec.Body.String())
	}
	_, session := e.login("asha@hospital.test")
	env := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/environment", session, nil, ""))
	if env["desktop"] != false || env["version"] != nil || env["data_folder"] != nil {
		t.Errorf("environment = %v", env)
	}
}

func TestALaunchTokenSignsTheOwnerInOnce(t *testing.T) {
	e := desktopEnv(t)
	if rec := e.do(http.MethodGet, "/auth/mode", "", nil, ""); !strings.Contains(rec.Body.String(), `"desktop"`) {
		t.Errorf("mode = %s", rec.Body.String())
	}
	token := e.launchToken()
	rec := e.launch(token)
	if rec.Code != http.StatusOK {
		t.Fatalf("launch = %d %s", rec.Code, rec.Body.String())
	}
	me := decodeJSON[meResponse](t, rec)
	if me.Email != testOwner || len(me.Roles) != 2 {
		t.Errorf("signed in as %+v", me)
	}
	session := sessionCookieFrom(t, rec)
	if session == nil || !session.HttpOnly || !session.Secure || session.SameSite != http.SameSiteStrictMode {
		t.Fatalf("cookie = %+v", session)
	}
	if rec := e.do(http.MethodGet, "/auth/me", session.Value, nil, ""); rec.Code != http.StatusOK {
		t.Errorf("/auth/me = %d", rec.Code)
	}
	// Single use.
	if rec := e.launch(token); rec.Code != http.StatusUnauthorized || !strings.Contains(rec.Body.String(), "tray") {
		t.Errorf("second use = %d %s", rec.Code, rec.Body.String())
	}
	actions := strings.Join(e.store.auditActions(), " ")
	if actions != actLoginSucceeded+" "+actLoginFailed {
		t.Errorf("audit = %s", actions)
	}
	// The event says how, never the token.
	for _, ev := range e.store.audit {
		raw, _ := json.Marshal(ev)
		if strings.Contains(string(raw), token) {
			t.Error("the token reached the audit log")
		}
		if ev.Details["method"] != "desktop" {
			t.Errorf("%s details = %v", ev.Action, ev.Details)
		}
	}
}

func TestALaunchTokenExpiresAfterAMinute(t *testing.T) {
	e := desktopEnv(t)
	token := e.launchToken()
	e.advance(61 * time.Second)
	if rec := e.launch(token); rec.Code != http.StatusUnauthorized {
		t.Errorf("expired token = %d", rec.Code)
	}
	for _, bad := range []string{"", "made-up", strings.Repeat("x", 300)} {
		if rec := e.launch(bad); rec.Code != http.StatusUnauthorized {
			t.Errorf("token %q = %d", bad[:min(len(bad), 10)], rec.Code)
		}
	}
}

func TestOnlyTheLauncherCanMintAToken(t *testing.T) {
	e := desktopEnv(t)
	for _, token := range []string{"", "wrong-token-wrong-token-wrong-token"} {
		if rec := e.mint(token); rec.Code != http.StatusUnauthorized {
			t.Errorf("internal token %q = %d", token, rec.Code)
		}
	}
	// A page can't mint one: without the CSRF header the request is refused
	// before the token is even checked.
	req := httptest.NewRequest(http.MethodPost, "/internal/desktop/launch-token", nil)
	req.Header.Set("X-Internal-Token", testInternalToken)
	rec := httptest.NewRecorder()
	e.server.ServeHTTP(rec, req)
	if rec.Code != http.StatusForbidden {
		t.Errorf("without the CSRF header = %d", rec.Code)
	}
}

func TestPasswordsAndLinksAreOffInDesktopMode(t *testing.T) {
	e := desktopEnv(t)
	body := func() *bytes.Reader { return bytes.NewReader([]byte(`{}`)) }
	for _, path := range []string{"/auth/login", "/auth/setup", "/auth/setup/info", "/auth/password", "/admin/users", "/admin/users/0b6e1a3e-0000-4000-8000-000000000001/reset-link"} {
		if rec := e.do(http.MethodPost, path, "", body(), "application/json"); rec.Code != http.StatusNotFound {
			t.Errorf("POST %s = %d", path, rec.Code)
		}
	}
	rec := e.launch(e.launchToken())
	session := sessionCookieFrom(t, rec).Value
	// The owner, an admin, still sees the staff list and the audit log.
	for _, path := range []string{"/admin/users", "/admin/audit"} {
		if rec := e.do(http.MethodGet, path, session, nil, ""); rec.Code != http.StatusOK {
			t.Errorf("GET %s = %d", path, rec.Code)
		}
	}
	if rec := e.postJSON("/api/auth/login", "", map[string]string{"email": testOwner, "password": testPassword}); rec.Code == http.StatusOK {
		t.Error("a password login worked")
	}
}

func TestTheDesktopEnvironmentNamesTheVersionAndDataFolder(t *testing.T) {
	e := desktopEnv(t)
	session := sessionCookieFrom(t, e.launch(e.launchToken())).Value
	env := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/environment", session, nil, ""))
	if env["desktop"] != true || env["version"] != "v0.1.0" || env["data_folder"] != `C:\Users\someone\AppData\Local\IntelliDocs` || env["environment"] != "unset" {
		t.Errorf("environment = %v", env)
	}
}

func TestAMissingOwnerIsNotSignedIn(t *testing.T) {
	e := newTestEnvWith(t, func(c *Config) { c.Mode, c.DesktopOwner = ModeDesktop, testOwner })
	if rec := e.launch(e.launchToken()); rec.Code != http.StatusConflict {
		t.Errorf("launch = %d", rec.Code)
	}
}

func TestTheModelsRouteAsksTheAIService(t *testing.T) {
	e := desktopEnv(t)
	e.ai.respond = func(path string, _ []byte) (int, []byte) {
		if path == "/internal/models" {
			return http.StatusOK, []byte(`{"ollama_reachable":true,"models":[{"name":"qwen3.5:4b","evaluated_build":false}]}`)
		}
		return 0, nil
	}
	if rec := e.do(http.MethodGet, "/models", "", nil, ""); rec.Code != http.StatusUnauthorized {
		t.Errorf("without a session = %d", rec.Code)
	}
	session := sessionCookieFrom(t, e.launch(e.launchToken())).Value
	rec := e.do(http.MethodGet, "/models", session, nil, "")
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"evaluated_build":false`) {
		t.Errorf("/models = %d %s", rec.Code, rec.Body.String())
	}
	calls := e.ai.received()
	if last := calls[len(calls)-1]; last.Path != "/internal/models" || last.Token != testInternalToken {
		t.Errorf("AI call = %+v", last)
	}
	e.ai.respond = nil
	e.ai.status = http.StatusInternalServerError
	if rec := e.do(http.MethodGet, "/models", session, nil, ""); rec.Code != http.StatusBadGateway {
		t.Errorf("AI down = %d", rec.Code)
	}
}

func TestLaunchTokensAreBounded(t *testing.T) {
	l := newLaunchTokens()
	now := time.Now()
	first, _ := l.issue(now)
	var last string
	for i := 1; i <= maxLaunchTokens; i++ {
		last, _ = l.issue(now.Add(time.Duration(i) * time.Millisecond))
	}
	if len(l.issued) != maxLaunchTokens {
		t.Errorf("%d kept", len(l.issued))
	}
	if l.use(first, now) {
		t.Error("the oldest token survived")
	}
	if !l.use(last, now) {
		t.Error("the newest token was dropped")
	}
}

// A desktop session has no idle timeout, only the absolute one (ADR 0014):
// hours without a request don't end it, and the header the page's idle
// warning reads counts down to the absolute end.
func TestADesktopSessionHasNoIdleTimeout(t *testing.T) {
	e := desktopEnv(t)
	session := sessionCookieFrom(t, e.launch(e.launchToken())).Value
	e.advance(3 * time.Hour)
	rec := e.do(http.MethodGet, "/auth/me", session, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("after 3 idle hours: %d, want 200", rec.Code)
	}
	if left := rec.Header().Get(sessionExpiresHeader); left != "32400" {
		t.Errorf("%s = %s, want the 9 hours to the absolute timeout", sessionExpiresHeader, left)
	}
	e.server.PurgeExpiredSessions(t.Context())
	if len(e.store.sessions) != 1 {
		t.Fatal("the hourly purge removed an idle desktop session")
	}
	e.advance(9 * time.Hour)
	if rec := e.do(http.MethodGet, "/auth/me", session, nil, ""); rec.Code != http.StatusUnauthorized {
		t.Fatalf("after 12 hours: %d, want 401", rec.Code)
	}
}
