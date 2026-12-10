package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"backend/internal/httpapi"
)

const goodToken = "0123456789abcdef0123456789abcdef"

func envOf(m map[string]string) func(string) string {
	return func(k string) string { return m[k] }
}

func TestStartUpNeedsTheDatabaseAndAStrongToken(t *testing.T) {
	for name, c := range map[string]struct {
		env  map[string]string
		want string
	}{
		"nothing set":      {map[string]string{}, "DATABASE_URL is required"},
		"no token":         {map[string]string{"DATABASE_URL": "postgres://x"}, "INTERNAL_API_TOKEN is required"},
		"blank token":      {map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": "   "}, "INTERNAL_API_TOKEN is required"},
		"short token":      {map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": "dev-internal-token"}, "at least 32"},
		"no database":      {map[string]string{"INTERNAL_API_TOKEN": goodToken}, "DATABASE_URL is required"},
		"wildcard origins": {map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken, "ALLOWED_ORIGINS": "*"}, "ALLOWED_ORIGINS"},
	} {
		_, err := loadConfig(envOf(c.env))
		if err == nil || !strings.Contains(err.Error(), c.want) {
			t.Errorf("%s: err = %v, want it to mention %q", name, err, c.want)
		}
		if err != nil && strings.Contains(err.Error(), goodToken) {
			t.Errorf("%s: the error repeats the token", name)
		}
	}
}

func TestConfigDefaults(t *testing.T) {
	c, err := loadConfig(envOf(map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken}))
	if err != nil {
		t.Fatal(err)
	}
	if !c.cookieSecure || c.httpAddress != ":8080" || c.insightsURL != "http://localhost:9000" ||
		len(c.allowedOrigins) != 1 || !filepath.IsAbs(c.uploadsDir) {
		t.Errorf("config = %+v", c)
	}
	c, _ = loadConfig(envOf(map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken,
		"COOKIE_SECURE": "false"}))
	if c.cookieSecure {
		t.Error("COOKIE_SECURE=false is ignored")
	}
}

func TestTheReviewApplyTimeout(t *testing.T) {
	base := map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken}
	with := func(v string) (config, error) {
		env := map[string]string{"REVIEW_APPLY_TIMEOUT": v}
		for k, x := range base {
			env[k] = x
		}
		return loadConfig(envOf(env))
	}
	if c, err := with(""); err != nil || c.reviewApplyTimeout != httpapi.DefaultReviewApplyTimeout {
		t.Errorf("default = %v, %v", c.reviewApplyTimeout, err)
	}
	if c, err := with("90s"); err != nil || c.reviewApplyTimeout != 90*time.Second {
		t.Errorf("90s = %v, %v", c.reviewApplyTimeout, err)
	}
	for _, bad := range []string{"90", "-1s", "0s", "11m"} {
		if _, err := with(bad); err == nil {
			t.Errorf("%q accepted", bad)
		}
	}
}

func TestTheTrustedProxies(t *testing.T) {
	env := map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken}
	if c, err := loadConfig(envOf(env)); err != nil || len(c.trustedProxies) != 0 {
		t.Errorf("default = %v, %v; want none", c.trustedProxies, err)
	}
	env["TRUSTED_PROXIES"] = "127.0.0.1, ::1"
	c, err := loadConfig(envOf(env))
	if err != nil || len(c.trustedProxies) != 2 || c.trustedProxies[1].String() != "::1" {
		t.Errorf("two = %v, %v", c.trustedProxies, err)
	}
	for _, bad := range []string{"localhost", "10.0.0.0/8"} {
		env["TRUSTED_PROXIES"] = bad
		if _, err := loadConfig(envOf(env)); err == nil {
			t.Errorf("%q accepted", bad)
		}
	}
}

func TestTheStaticDirAndAllowedHosts(t *testing.T) {
	env := map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken}
	if c, err := loadConfig(envOf(env)); err != nil || c.staticDir != "" || len(c.allowedHosts) != 0 {
		t.Errorf("defaults = %q %v, %v", c.staticDir, c.allowedHosts, err)
	}
	dist := t.TempDir()
	env["STATIC_DIR"] = dist
	if _, err := loadConfig(envOf(env)); err == nil || !strings.Contains(err.Error(), "STATIC_DIR") {
		t.Errorf("a folder without index.html: %v", err)
	}
	if err := os.WriteFile(filepath.Join(dist, "index.html"), []byte("<!doctype html>"), 0o600); err != nil {
		t.Fatal(err)
	}
	env["ALLOWED_HOSTS"] = "127.0.0.1:58080, localhost:58080"
	c, err := loadConfig(envOf(env))
	if err != nil || c.staticDir != dist || len(c.allowedHosts) != 2 || c.allowedHosts[1] != "localhost:58080" {
		t.Errorf("set = %q %v, %v", c.staticDir, c.allowedHosts, err)
	}
	for _, bad := range []string{"localhost", "127.0.0.1:"} {
		env["ALLOWED_HOSTS"] = bad
		if _, err := loadConfig(envOf(env)); err == nil {
			t.Errorf("ALLOWED_HOSTS %q accepted", bad)
		}
	}
}

func TestDesktopModeNeedsItsOwnerAndHosts(t *testing.T) {
	env := map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken, "INTELLIDOCS_MODE": "desktop"}
	_, err := loadConfig(envOf(env))
	if err == nil || !strings.Contains(err.Error(), "INTELLIDOCS_DESKTOP_OWNER") || !strings.Contains(err.Error(), "ALLOWED_HOSTS") {
		t.Errorf("err = %v", err)
	}
	env["INTELLIDOCS_DESKTOP_OWNER"] = "Owner@Desktop.intellidocs.test"
	env["ALLOWED_HOSTS"] = "127.0.0.1:58080"
	env["INTELLIDOCS_DATA_DIR"] = `C:\data`
	env["INTELLIDOCS_CODE_VERSION"] = "v0.1.0"
	c, err := loadConfig(envOf(env))
	if err != nil || c.mode != httpapi.ModeDesktop || c.desktopOwner != "owner@desktop.intellidocs.test" || c.dataDir != `C:\data` || c.version != "v0.1.0" {
		t.Errorf("config = %+v, %v", c, err)
	}
	env["INTELLIDOCS_MODE"] = "kiosk"
	if _, err := loadConfig(envOf(env)); err == nil || !strings.Contains(err.Error(), "INTELLIDOCS_MODE") {
		t.Errorf("an unknown mode: %v", err)
	}
}

func TestTheTraceRetention(t *testing.T) {
	env := map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken}
	if c, err := loadConfig(envOf(env)); err != nil || c.traceRetention != 30*24*time.Hour {
		t.Errorf("default = %v, %v", c.traceRetention, err)
	}
	env["INTELLIDOCS_TRACE_RETENTION_DAYS"] = "7"
	if c, err := loadConfig(envOf(env)); err != nil || c.traceRetention != 7*24*time.Hour {
		t.Errorf("7 days = %v, %v", c.traceRetention, err)
	}
	for _, bad := range []string{"0", "-1", "a week", "99999"} {
		env["INTELLIDOCS_TRACE_RETENTION_DAYS"] = bad
		if _, err := loadConfig(envOf(env)); err == nil || !strings.Contains(err.Error(), "RETENTION") {
			t.Errorf("%q: err = %v", bad, err)
		}
	}
}

func TestTheSpanFileAndTheOTLPEndpoint(t *testing.T) {
	base := map[string]string{"DATABASE_URL": "postgres://x", "INTERNAL_API_TOKEN": goodToken}
	with := func(extra map[string]string) (config, error) {
		env := map[string]string{}
		for k, v := range base {
			env[k] = v
		}
		for k, v := range extra {
			env[k] = v
		}
		return loadConfig(envOf(env))
	}
	c, err := with(nil)
	if err != nil || c.spansFile != filepath.Join("logs", "spans-api.jsonl") || c.otlpEndpoint != "" {
		t.Errorf("defaults = %q %q, %v", c.spansFile, c.otlpEndpoint, err)
	}
	if c, err := with(map[string]string{"INTELLIDOCS_OTLP_ENDPOINT": "http://127.0.0.1:4318/v1/traces"}); err != nil ||
		c.otlpEndpoint == "" {
		t.Errorf("loopback endpoint = %q, %v", c.otlpEndpoint, err)
	}
	_, err = with(map[string]string{"INTELLIDOCS_OTLP_ENDPOINT": "https://collector.example.com/v1/traces"})
	if err == nil || !strings.Contains(err.Error(), "this machine") {
		t.Errorf("remote endpoint: err = %v", err)
	}
}
