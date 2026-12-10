package trace

import (
	"context"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

// The API's own metrics, exported beside its spans in OTLP JSON shape: how
// long its requests and its calls to the AI service took, counted from the
// spans as they end, and what the exporter dropped or failed to write. The
// names are OpenTelemetry's where it has one. A metric's attributes are
// limited to AllowedMetricAttributes, none of them an id, a value or a name.
// See docs/adr/0006-durable-traceable-runs.md.

// MetricsInterval is how often each process reports its metrics.
const MetricsInterval = 60 * time.Second

// AllowedMetricAttributes are the only attribute keys a metric carries.
var AllowedMetricAttributes = map[string]bool{
	"http.request.method":       true,
	"http.route":                true,
	"http.response.status_code": true,
}

// durationBounds are the histograms' bucket bounds in seconds, as
// OpenTelemetry advises for HTTP, with two more for calls that wait on a
// model.
var durationBounds = []float64{0.005, 0.01, 0.025, 0.05, 0.075, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 7.5, 10, 30, 120}

// Health is the exporter's state: spans waiting, spans dropped because the
// queue was full, and batches a sink failed to write.
type Health struct {
	Queued  int   `json:"queued"`
	Dropped int64 `json:"dropped"`
	Failed  int64 `json:"failed"`
}

// Health is the queue's state now.
func (q *Queue) Health() Health {
	return Health{Queued: len(q.ch), Dropped: q.Dropped(), Failed: q.Failed()}
}

// ReportEvery queues a metrics report at each interval until ctx ends.
func (q *Queue) ReportEvery(ctx context.Context, every time.Duration) {
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case now := <-t.C:
			q.Report(now)
		}
	}
}

// Report queues the metrics as they are now, or skips the report when the
// queue is full: the counts are cumulative, so the next one has them.
func (q *Queue) Report(now time.Time) {
	select {
	case q.ch <- item{metrics: q.metrics.OTLP(ServiceName, now, q.Health())}:
	default:
	}
}

type series struct {
	attrs  map[string]any
	counts []uint64
	count  uint64
	sum    float64
}

// Metrics is the process's histograms since it started.
type Metrics struct {
	mu    sync.Mutex
	start time.Time
	hist  map[string]map[string]*series // metric name -> attributes -> series
}

// NewMetrics starts counting at start.
func NewMetrics(start time.Time) *Metrics {
	return &Metrics{start: start, hist: map[string]map[string]*series{}}
}

var idSegment = regexp.MustCompile(`[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}`)

// Observe counts an ended request or client span's duration.
func (m *Metrics) Observe(s *Span) {
	var name string
	switch s.Kind {
	case KindServer:
		name = "http.server.request.duration"
	case KindClient:
		name = "http.client.request.duration"
	default:
		return
	}
	attrs := map[string]any{}
	for k, v := range s.Attributes() {
		if !AllowedMetricAttributes[k] {
			continue
		}
		if route, ok := v.(string); ok && k == "http.route" {
			v = withoutIDs(route)
		}
		attrs[k] = v
	}
	// HTTP lets a client send any word as the method.
	if method, ok := attrs["http.request.method"].(string); ok && !knownMethods[method] {
		attrs["http.request.method"] = "_OTHER"
	}
	secs := s.End.Sub(s.Start).Seconds()
	key := seriesKey(attrs)

	m.mu.Lock()
	defer m.mu.Unlock()
	if m.hist[name] == nil {
		m.hist[name] = map[string]*series{}
	}
	p := m.hist[name][key]
	if p == nil {
		p = &series{attrs: attrs, counts: make([]uint64, len(durationBounds)+1)}
		m.hist[name][key] = p
	}
	// A bucket holds the values up to and including its bound.
	p.counts[sort.SearchFloat64s(durationBounds, secs)]++
	p.count++
	p.sum += secs
}

var knownMethods = map[string]bool{"GET": true, "HEAD": true, "POST": true, "PUT": true, "PATCH": true,
	"DELETE": true, "OPTIONS": true, "CONNECT": true, "TRACE": true}

func seriesKey(attrs map[string]any) string {
	parts := make([]string, 0, len(attrs))
	for k, v := range attrs {
		if n, ok := v.(int); ok {
			v = strconv.Itoa(n)
		}
		s, _ := v.(string)
		parts = append(parts, k+"="+s)
	}
	sort.Strings(parts)
	return strings.Join(parts, "\x00")
}

// cumulative is OTLP's AGGREGATION_TEMPORALITY_CUMULATIVE.
const cumulative = 2

// OTLP is the OTLP/JSON export request for the metrics
// (ExportMetricsServiceRequest).
func (m *Metrics) OTLP(service string, now time.Time, h Health) map[string]any {
	m.mu.Lock()
	defer m.mu.Unlock()
	from, at := strconv.FormatInt(m.start.UnixNano(), 10), strconv.FormatInt(now.UnixNano(), 10)
	metrics := []any{}
	names := make([]string, 0, len(m.hist))
	for name := range m.hist {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		points := []any{}
		for _, p := range m.hist[name] {
			counts := make([]string, len(p.counts))
			for i, c := range p.counts {
				counts[i] = strconv.FormatUint(c, 10)
			}
			points = append(points, map[string]any{
				"attributes": otlpAttributes(p.attrs), "startTimeUnixNano": from, "timeUnixNano": at,
				"count": strconv.FormatUint(p.count, 10), "sum": p.sum,
				"bucketCounts": counts, "explicitBounds": durationBounds,
			})
		}
		metrics = append(metrics, map[string]any{"name": name, "unit": "s",
			"histogram": map[string]any{"aggregationTemporality": cumulative, "dataPoints": points}})
	}
	for _, c := range []struct {
		name  string
		value int64
	}{{"intellidocs.export.dropped", h.Dropped}, {"intellidocs.export.failed", h.Failed}} {
		metrics = append(metrics, map[string]any{"name": c.name, "unit": "1", "sum": map[string]any{
			"aggregationTemporality": cumulative, "isMonotonic": true,
			"dataPoints": []any{map[string]any{"attributes": []any{}, "startTimeUnixNano": from, "timeUnixNano": at,
				"asInt": strconv.FormatInt(c.value, 10)}},
		}})
	}
	return map[string]any{"resourceMetrics": []any{map[string]any{
		"resource":     map[string]any{"attributes": otlpAttributes(map[string]any{"service.name": service})},
		"scopeMetrics": []any{map[string]any{"scope": map[string]any{"name": "intellidocs"}, "metrics": metrics}},
	}}}
}

// withoutIDs is a path with each id in it as {id}.
func withoutIDs(path string) string { return idSegment.ReplaceAllString(path, "{id}") }
