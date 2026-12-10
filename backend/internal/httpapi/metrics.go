package httpapi

import (
	"context"
	"log"
	"net/http"
	"time"

	"backend/internal/db"
	"backend/internal/trace"
)

// The metrics page: the organisation's queue, step latency, model calls,
// review rate, routing, filing and re-checks over a window, counted from
// what the runs stored, with the AI service's live state beside them. Admins
// only, and no content: ids of nodes, models and signals, counts and
// timings. See docs/adr/0006-durable-traceable-runs.md.

const (
	actMetricsViewed = "metrics_viewed"
	targetMetrics    = "metrics"
)

// metricsWindows are the windows the page offers.
var metricsWindows = map[string]time.Duration{
	"hour": time.Hour, "day": 24 * time.Hour, "month": 30 * 24 * time.Hour,
}

// liveTimeout bounds the call for the AI service's live state: the page
// shows the rest without it.
const liveTimeout = 3 * time.Second

// breakerState is one model's circuit breaker in the AI service.
type breakerState struct {
	Model               string   `json:"model"`
	State               string   `json:"state"` // closed, open or half_open
	ConsecutiveFailures int      `json:"consecutive_failures"`
	RetryInS            *float64 `json:"retry_in_s"`
}

// liveMetrics is the AI service's state now.
type liveMetrics struct {
	Breakers []breakerState `json:"breakers"`
	Worker   struct {
		State string  `json:"state"` // off, idle or running
		Job   *string `json:"job"`   // what it is running
	} `json:"worker"`
	Exporter *trace.Health `json:"exporter"`
}

type metricsOut struct {
	Window string    `json:"window"`
	Since  time.Time `json:"since"`
	At     time.Time `json:"at"`
	*db.Metrics
	Live        *liveMetrics  `json:"live"` // null when the AI service doesn't answer
	APIExporter *trace.Health `json:"api_exporter"`
}

// ----- GET /admin/metrics?window=hour|day|month -----

func (s *Server) handleMetrics(w http.ResponseWriter, r *http.Request) {
	window := r.URL.Query().Get("window")
	if window == "" {
		window = "day"
	}
	length, ok := metricsWindows[window]
	if !ok {
		http.Error(w, "window must be hour, day or month", http.StatusBadRequest)
		return
	}
	now := time.Now().UTC()
	m, err := s.db.GetMetrics(r.Context(), callerOrg(r.Context()), now.Add(-length))
	if err != nil {
		log.Printf("GetMetrics error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	documents := 0
	for _, d := range m.Review {
		documents += d.Documents
	}
	ev := with(on(s.auditEvent(r, actMetricsViewed), targetMetrics, ""), map[string]any{
		"window": window, "documents": documents,
	})
	if !s.recordAudit(w, r, ev) {
		return
	}
	out := metricsOut{Window: window, Since: now.Add(-length), At: now, Metrics: m}
	ctx, cancel := context.WithTimeout(r.Context(), liveTimeout)
	defer cancel()
	var live liveMetrics
	if err := s.getInsights(ctx, "/internal/metrics/live", &live); err != nil {
		log.Printf("live metrics error: %v", err)
	} else {
		out.Live = &live
	}
	if s.exportHealth != nil {
		h := s.exportHealth()
		out.APIExporter = &h
	}
	writeJSON(w, http.StatusOK, out)
}
