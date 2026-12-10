package httpapi

import (
	"net/http"
	"strings"
	"testing"
	"time"

	"backend/internal/db"
)

// The metrics page through the API: admins only, the caller's organisation
// over the window asked for, the AI service's live state when it answers,
// and an audit row with counts only.

func liveAI(path string, _ []byte) (int, []byte) {
	if path != "/internal/metrics/live" {
		return 0, nil
	}
	return http.StatusOK, []byte(`{"breakers": [{"model": "m", "state": "open", "consecutive_failures": 3, "retry_in_s": 40}],
	 "worker": {"state": "running", "job": "process"}, "exporter": {"queued": 0, "dropped": 2, "failed": 0}}`)
}

func TestMetricsAreTheOrganisationsOverTheWindow(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.loginWith("admin@hospital.test", db.RoleAdmin)
	e.ai.respond = liveAI
	e.store.metrics = map[string]*db.Metrics{"org-1": {
		Review: []db.ReviewMetrics{{Domain: "medical", Documents: 3, NeedsReview: 1}, {Domain: "finance", Documents: 2}},
	}, "org-2": {Review: []db.ReviewMetrics{{Domain: "medical", Documents: 99}}}}

	for window, length := range map[string]time.Duration{"": 24 * time.Hour, "hour": time.Hour, "month": 720 * time.Hour} {
		before := e.store.eventCount()
		rec := e.do(http.MethodGet, "/admin/metrics?window="+window, auth, nil, "")
		if rec.Code != http.StatusOK {
			t.Fatalf("window %q = %d %s", window, rec.Code, rec.Body)
		}
		if d := time.Since(e.store.metricsAt) - length; d < 0 || d > time.Minute {
			t.Errorf("window %q starts %v off", window, d)
		}
		out := decodeJSON[metricsOut](t, rec)
		if len(out.Review) != 2 || out.Review[0].Documents != 3 || out.Live == nil || out.Live.Breakers[0].State != "open" ||
			*out.Live.Worker.Job != "process" || out.Live.Exporter.Dropped != 2 {
			t.Errorf("metrics = %+v", out)
		}
		events := e.store.newEvents(before)
		if len(events) != 1 || events[0].Action != actMetricsViewed || events[0].Details["documents"] != 5 ||
			len(events[0].Details) != 2 {
			t.Errorf("audit = %+v", events)
		}
	}
	if rec := e.do(http.MethodGet, "/admin/metrics?window=year", auth, nil, ""); rec.Code != http.StatusBadRequest {
		t.Errorf("an unknown window = %d", rec.Code)
	}
}

func TestMetricsAreShownWithoutTheAIService(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.loginWith("admin@hospital.test", db.RoleAdmin)
	e.ai.status = http.StatusServiceUnavailable
	rec := e.do(http.MethodGet, "/admin/metrics", auth, nil, "")
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"live":null`) {
		t.Errorf("without the AI service = %d %s", rec.Code, rec.Body)
	}
}

func TestMetricsAreForAdmins(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	if rec := e.do(http.MethodGet, "/admin/metrics", auth, nil, ""); rec.Code != http.StatusForbidden {
		t.Errorf("a reviewer = %d", rec.Code)
	}
}
