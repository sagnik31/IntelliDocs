package trace

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type payload struct {
	ResourceMetrics []struct {
		ScopeMetrics []struct {
			Metrics []struct {
				Name      string
				Histogram *struct{ DataPoints []point }
				Sum       *struct{ DataPoints []point }
			}
		}
	}
}

type point struct {
	Attributes     []struct{ Key string }
	Count          string
	Sum            float64
	BucketCounts   []string
	ExplicitBounds []float64
	AsInt          string
}

func request(kind Kind, route string, d time.Duration) *Span {
	s := &Span{Kind: kind, Start: time.Unix(0, 0), End: time.Unix(0, 0).Add(d)}
	s.Set("http.request.method", "GET")
	s.Set("http.route", route)
	s.Set("http.response.status_code", 200)
	s.Set("intellidocs.document_id", "11111111-2222-3333-4444-555555555555")
	return s
}

func TestMetricsCountRequestsWithoutIds(t *testing.T) {
	m := NewMetrics(time.Unix(0, 0))
	m.Observe(request(KindServer, "/documents/", 20*time.Millisecond))
	m.Observe(request(KindServer, "/documents/", 5*time.Minute))
	m.Observe(request(KindClient, "/internal/replay/11111111-2222-3333-4444-555555555555", time.Second))
	m.Observe(request(KindClient, "/internal/replay/99999999-2222-3333-4444-555555555555", time.Second))
	m.Observe(request(KindInternal, "x", time.Second))
	raw, err := json.Marshal(m.OTLP(ServiceName, time.Unix(60, 0), Health{Dropped: 4}))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(raw), "2222") {
		t.Errorf("a metric holds an id: %s", raw)
	}
	var p payload
	if err := json.Unmarshal(raw, &p); err != nil {
		t.Fatal(err)
	}
	var names []string
	for _, metric := range p.ResourceMetrics[0].ScopeMetrics[0].Metrics {
		names = append(names, metric.Name)
		if metric.Histogram == nil {
			continue
		}
		// One series each: two requests of one route, two replays of two ids.
		pts := metric.Histogram.DataPoints
		if len(pts) != 1 || pts[0].Count != "2" || len(pts[0].BucketCounts) != len(pts[0].ExplicitBounds)+1 {
			t.Errorf("%s = %+v", metric.Name, pts)
		}
		for _, a := range pts[0].Attributes {
			if !AllowedMetricAttributes[a.Key] {
				t.Errorf("%s carries %s", metric.Name, a.Key)
			}
		}
	}
	want := "http.client.request.duration http.server.request.duration intellidocs.export.dropped intellidocs.export.failed"
	if strings.Join(names, " ") != want {
		t.Errorf("names = %v", names)
	}
}

func TestMetricsGoToTheirOwnFileThroughTheQueue(t *testing.T) {
	dir := t.TempDir()
	q := NewQueue(8, &FileSink{Path: filepath.Join(dir, "spans-api.jsonl"), Service: ServiceName})
	q.Export(request(KindServer, "/documents/", time.Second))
	q.Report(time.Now())
	q.Close()
	for name, key := range map[string]string{"spans-api.jsonl": "resourceSpans", "metrics-api.jsonl": "resourceMetrics"} {
		raw, err := os.ReadFile(filepath.Join(dir, name))
		if err != nil || !strings.HasPrefix(string(raw), `{"`+key) || strings.Count(string(raw), "\n") != 1 {
			t.Errorf("%s: %s %v", name, raw, err)
		}
	}
}

func TestTheMetricsEndpointIsBesideTheTraces(t *testing.T) {
	for in, want := range map[string]string{
		"http://127.0.0.1:4318/v1/traces": "http://127.0.0.1:4318/v1/metrics",
		"http://127.0.0.1:4318/custom":    "",
	} {
		if got := MetricsEndpoint(in); got != want {
			t.Errorf("%s -> %q", in, got)
		}
	}
	if got := MetricsPath(filepath.Join("logs", "x.jsonl")); got != filepath.Join("logs", "metrics-x.jsonl") {
		t.Errorf("path = %q", got)
	}
}
