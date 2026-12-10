package main

import (
	"errors"
	"fmt"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"backend/internal/httpapi"
	"backend/internal/trace"
)

// minTokenLength is the shortest INTERNAL_API_TOKEN accepted: 32
// characters, as from `openssl rand -hex 16` or longer.
const minTokenLength = 32

// defaultTraceRetentionDays is how many days stored spans are kept.
const defaultTraceRetentionDays = 30

// config is what the server reads from its environment.
type config struct {
	databaseURL    string
	internalToken  string
	uploadsDir     string
	insightsURL    string
	allowedOrigins []string
	cookieSecure   bool
	appURL         string
	httpAddress    string
	// How long a review waits for the AI service (REVIEW_APPLY_TIMEOUT).
	reviewApplyTimeout time.Duration
	environment        string // INTELLIDOCS_ENV
	trustedProxies     []netip.Addr
	staticDir          string   // STATIC_DIR: the built frontend, served at / with the API under /api
	allowedHosts       []string // ALLOWED_HOSTS: the Host values accepted (host:port); empty accepts any
	mode               string   // INTELLIDOCS_MODE: "desktop" or ""
	desktopOwner       string   // INTELLIDOCS_DESKTOP_OWNER: the owner's email (desktop mode)
	dataDir            string   // INTELLIDOCS_DATA_DIR: the data folder (desktop mode, for /environment)
	version            string   // INTELLIDOCS_CODE_VERSION: the release (desktop mode, for /environment)
	// INTELLIDOCS_SPANS_FILE: where the API's spans go as OTLP JSON lines
	// ("off" for none); INTELLIDOCS_OTLP_ENDPOINT: a collector on this
	// machine that also receives them. See internal/trace.
	spansFile    string
	otlpEndpoint string
	// INTELLIDOCS_TRACE_RETENTION_DAYS: how long the spans stored for the
	// app's trace view are kept.
	traceRetention time.Duration
}

// loadConfig reads the configuration and fails when a secret is missing
// or too weak, so the server never starts with a guessable token or no
// database. getenv is os.Getenv outside tests.
func loadConfig(getenv func(string) string) (config, error) {
	get := func(key, def string) string {
		if v := strings.TrimSpace(getenv(key)); v != "" {
			return v
		}
		return def
	}
	c := config{
		databaseURL:   get("DATABASE_URL", ""),
		internalToken: get("INTERNAL_API_TOKEN", ""),
		insightsURL:   get("INSIGHTS_SERVICE_URL", "http://localhost:9000"),
		cookieSecure:  get("COOKIE_SECURE", "true") != "false",
		appURL:        get("INTELLIDOCS_APP_URL", "http://localhost:5173"),
		httpAddress:   get("HTTP_ADDRESS", ":8080"),
		environment:   get("INTELLIDOCS_ENV", ""),
	}
	var errs []error
	if c.databaseURL == "" {
		errs = append(errs, errors.New("DATABASE_URL is required"))
	}
	// Shared with the AI service, which rejects /internal/* calls without it.
	switch {
	case c.internalToken == "":
		errs = append(errs, errors.New("INTERNAL_API_TOKEN is required"))
	case len(c.internalToken) < minTokenLength:
		errs = append(errs, fmt.Errorf("INTERNAL_API_TOKEN must be at least %d characters", minTokenLength))
	}

	// Stored as an absolute path so the AI service finds uploads no matter
	// which directory either process was started from.
	uploads, err := filepath.Abs(get("UPLOADS_DIR", "uploads"))
	if err != nil {
		errs = append(errs, fmt.Errorf("invalid UPLOADS_DIR: %w", err))
	}
	c.uploadsDir = uploads

	// Browser origins allowed to call the API with the session cookie. The
	// Vite dev server proxies /api to this server and forwards its origin.
	c.allowedOrigins = httpapi.ParseOrigins(get("ALLOWED_ORIGINS", "http://localhost:5173"))
	for _, o := range c.allowedOrigins {
		if o == "*" {
			errs = append(errs, errors.New("ALLOWED_ORIGINS must list origins; * can't be used with cookies"))
		}
	}
	// The proxies in front of the API, whose X-Forwarded-For is believed.
	for _, v := range strings.Split(get("TRUSTED_PROXIES", ""), ",") {
		if v = strings.TrimSpace(v); v == "" {
			continue
		}
		a, err := netip.ParseAddr(v)
		if err != nil {
			errs = append(errs, fmt.Errorf("TRUSTED_PROXIES must list IP addresses: %q is not one", v))
			continue
		}
		c.trustedProxies = append(c.trustedProxies, a)
	}
	if v := get("STATIC_DIR", ""); v != "" {
		dir, err := filepath.Abs(v)
		if err == nil {
			_, err = os.Stat(filepath.Join(dir, "index.html"))
		}
		if err != nil {
			errs = append(errs, errors.New("STATIC_DIR must be the built frontend, a folder holding index.html"))
		}
		c.staticDir = dir
	}
	for _, h := range strings.Split(get("ALLOWED_HOSTS", ""), ",") {
		if h = strings.TrimSpace(h); h == "" {
			continue
		}
		if _, port, err := net.SplitHostPort(h); err != nil || port == "" {
			errs = append(errs, fmt.Errorf("ALLOWED_HOSTS must list host:port values: %q is not one", h))
			continue
		}
		c.allowedHosts = append(c.allowedHosts, h)
	}
	// Desktop mode signs in its one owner by launch token, so it must know
	// the owner and answer its own loopback Host only. See
	// docs/adr/0014-desktop-release.md.
	switch c.mode = strings.ToLower(get("INTELLIDOCS_MODE", "")); c.mode {
	case "":
	case httpapi.ModeDesktop:
		c.desktopOwner = strings.ToLower(get("INTELLIDOCS_DESKTOP_OWNER", ""))
		c.dataDir = get("INTELLIDOCS_DATA_DIR", "")
		c.version = get("INTELLIDOCS_CODE_VERSION", "unknown")
		if c.desktopOwner == "" {
			errs = append(errs, errors.New("INTELLIDOCS_DESKTOP_OWNER is required in desktop mode"))
		}
		if len(c.allowedHosts) == 0 {
			errs = append(errs, errors.New("ALLOWED_HOSTS is required in desktop mode"))
		}
	default:
		errs = append(errs, fmt.Errorf("INTELLIDOCS_MODE must be desktop or unset, not %q", c.mode))
	}
	days, err := strconv.Atoi(get("INTELLIDOCS_TRACE_RETENTION_DAYS", strconv.Itoa(defaultTraceRetentionDays)))
	if err != nil || days < 1 || days > 3650 {
		errs = append(errs, errors.New("INTELLIDOCS_TRACE_RETENTION_DAYS must be a number of days from 1 to 3650"))
	}
	c.traceRetention = time.Duration(days) * 24 * time.Hour
	c.spansFile = get("INTELLIDOCS_SPANS_FILE", filepath.Join("logs", "spans-api.jsonl"))
	if c.otlpEndpoint = get("INTELLIDOCS_OTLP_ENDPOINT", ""); c.otlpEndpoint != "" {
		if err := trace.CheckLoopback(c.otlpEndpoint); err != nil {
			errs = append(errs, err)
		}
	}
	c.reviewApplyTimeout = httpapi.DefaultReviewApplyTimeout
	if v := get("REVIEW_APPLY_TIMEOUT", ""); v != "" {
		d, err := time.ParseDuration(v)
		if err != nil || d <= 0 || d > 10*time.Minute {
			errs = append(errs, errors.New("REVIEW_APPLY_TIMEOUT must be a duration such as 90s, at most 10m"))
		} else {
			c.reviewApplyTimeout = d
		}
	}
	return c, errors.Join(errs...)
}
