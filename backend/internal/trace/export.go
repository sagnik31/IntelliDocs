package trace

import (
	"bytes"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// ServiceName names the API's spans' resource.
const ServiceName = "intellidocs-api"

// DefaultMaxFileBytes is the size at which a span file is rotated: the file
// is renamed with a ".1" suffix (replacing the last one) and a new one begun.
const DefaultMaxFileBytes = 10 << 20

// DefaultQueue is how many ended spans wait for export before new ones are
// dropped.
const DefaultQueue = 1024

// Sink writes a batch of spans; it runs on the exporter's own goroutine.
type Sink interface {
	Write(spans []*Span) error
}

// MetricsSink is a Sink that also writes the process's metrics, an OTLP
// export request (metrics.go).
type MetricsSink interface {
	WriteMetrics(payload map[string]any) error
}

// item is one entry of the queue: a span, or a metrics report.
type item struct {
	span    *Span
	metrics map[string]any
}

// Queue is the Exporter the server uses: Export hands the span to a bounded
// queue and returns at once; one goroutine drains it into the sinks. A full
// queue drops the span and counts it. Metrics reports go through the same
// queue. A sink's error is counted, never
// returned: an export never fails a request.
type Queue struct {
	ch      chan item
	sinks   []Sink
	dropped atomic.Int64
	failed  atomic.Int64
	done    chan struct{}
	once    sync.Once
	metrics *Metrics
}

// NewQueue starts the exporter goroutine over the sinks.
func NewQueue(size int, sinks ...Sink) *Queue {
	if size <= 0 {
		size = DefaultQueue
	}
	q := &Queue{ch: make(chan item, size), sinks: sinks, done: make(chan struct{}), metrics: NewMetrics(time.Now())}
	go q.run()
	return q
}

// Export counts the span in the metrics and queues it, or drops it when the
// queue is full.
func (q *Queue) Export(s *Span) {
	q.metrics.Observe(s)
	select {
	case q.ch <- item{span: s}:
	default:
		q.dropped.Add(1)
	}
}

// Dropped is how many spans a full queue dropped.
func (q *Queue) Dropped() int64 { return q.dropped.Load() }

// Failed is how many batches a sink failed to write.
func (q *Queue) Failed() int64 { return q.failed.Load() }

// Close stops taking spans and waits until those queued are written.
func (q *Queue) Close() {
	q.once.Do(func() { close(q.ch) })
	<-q.done
}

func (q *Queue) run() {
	defer close(q.done)
	for it := range q.ch {
		var batch []*Span
		var reports []map[string]any
		add := func(it item) {
			if it.span != nil {
				batch = append(batch, it.span)
			} else {
				reports = append(reports, it.metrics)
			}
		}
		add(it)
	more:
		for len(batch) < 256 {
			select {
			case next, ok := <-q.ch:
				if !ok {
					break more
				}
				add(next)
			default:
				break more
			}
		}
		for _, sink := range q.sinks {
			if len(batch) > 0 {
				if err := sink.Write(batch); err != nil {
					q.failed.Add(1)
				}
			}
			ms, ok := sink.(MetricsSink)
			if !ok {
				continue
			}
			for _, m := range reports {
				if err := ms.WriteMetrics(m); err != nil {
					q.failed.Add(1)
				}
			}
		}
	}
}

// OTLP is the OTLP/JSON export request for spans (ExportTraceServiceRequest).
func OTLP(service string, spans []*Span) map[string]any {
	out := make([]map[string]any, 0, len(spans))
	for _, s := range spans {
		span := map[string]any{
			"traceId":           s.TraceID,
			"spanId":            s.SpanID,
			"name":              s.Name,
			"kind":              int(s.Kind),
			"startTimeUnixNano": strconv.FormatInt(s.Start.UnixNano(), 10),
			"endTimeUnixNano":   strconv.FormatInt(s.End.UnixNano(), 10),
			"attributes":        otlpAttributes(s.Attributes()),
		}
		if s.ParentID != "" {
			span["parentSpanId"] = s.ParentID
		}
		if s.Error {
			span["status"] = map[string]any{"code": 2}
		}
		out = append(out, span)
	}
	return map[string]any{"resourceSpans": []any{map[string]any{
		"resource": map[string]any{"attributes": otlpAttributes(map[string]any{"service.name": service})},
		"scopeSpans": []any{map[string]any{
			"scope": map[string]any{"name": "intellidocs"},
			"spans": out,
		}},
	}}}
}

func otlpAttributes(attrs map[string]any) []any {
	out := []any{}
	for k, v := range attrs {
		var value map[string]any
		switch x := v.(type) {
		case int:
			value = map[string]any{"intValue": strconv.Itoa(x)}
		case int64:
			value = map[string]any{"intValue": strconv.FormatInt(x, 10)}
		case bool:
			value = map[string]any{"boolValue": x}
		default:
			value = map[string]any{"stringValue": fmt.Sprint(x)}
		}
		out = append(out, map[string]any{"key": k, "value": value})
	}
	return out
}

// FileSink appends each batch as one line of OTLP JSON to a file, rotating
// it at MaxBytes. It is on by default (logs/spans-api.jsonl).
// Metrics go to a file of their own beside it (MetricsPath).
type FileSink struct {
	Path     string
	MaxBytes int64
	Service  string
}

func (f *FileSink) Write(spans []*Span) error {
	return f.appendLine(f.Path, OTLP(f.Service, spans))
}

// WriteMetrics appends a metrics report as one line of the metrics file.
func (f *FileSink) WriteMetrics(payload map[string]any) error {
	return f.appendLine(MetricsPath(f.Path), payload)
}

// MetricsPath is the metrics file beside a spans file: spans in its name
// becomes metrics (logs/metrics-api.jsonl); any other name gets a metrics-
// prefix.
func MetricsPath(spans string) string {
	dir, name := filepath.Split(spans)
	if strings.Contains(name, "spans") {
		return dir + strings.Replace(name, "spans", "metrics", 1)
	}
	return dir + "metrics-" + name
}

func (f *FileSink) appendLine(path string, payload map[string]any) error {
	line, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	max := f.MaxBytes
	if max <= 0 {
		max = DefaultMaxFileBytes
	}
	if st, err := os.Stat(path); err == nil && st.Size()+int64(len(line)) > max {
		_ = os.Rename(path, path+".1")
	}
	file, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return err
	}
	defer file.Close()
	_, err = file.Write(append(line, '\n'))
	return err
}

// HTTPSink posts each batch as OTLP/HTTP JSON to a collector on this
// machine (INTELLIDOCS_OTLP_ENDPOINT, e.g. http://127.0.0.1:4318/v1/traces).
// Metrics go to the same collector's /v1/metrics (MetricsEndpoint).
type HTTPSink struct {
	Endpoint string
	Service  string
	Client   *http.Client
}

// NewHTTPSink checks that the endpoint is on this machine: nothing leaves
// it (docs/adr/0008-patient-data-protection.md).
func NewHTTPSink(endpoint, service string) (*HTTPSink, error) {
	if err := CheckLoopback(endpoint); err != nil {
		return nil, err
	}
	return &HTTPSink{Endpoint: endpoint, Service: service, Client: &http.Client{Timeout: 5 * time.Second}}, nil
}

func (h *HTTPSink) Write(spans []*Span) error {
	return h.post(h.Endpoint, OTLP(h.Service, spans))
}

// WriteMetrics posts a metrics report, when the endpoint names a collector
// whose metrics path is known.
func (h *HTTPSink) WriteMetrics(payload map[string]any) error {
	endpoint := MetricsEndpoint(h.Endpoint)
	if endpoint == "" {
		return nil
	}
	return h.post(endpoint, payload)
}

// MetricsEndpoint is the metrics URL beside a traces URL: /v1/traces at the
// end becomes /v1/metrics. "" for a URL with another path, which gets spans
// only.
func MetricsEndpoint(traces string) string {
	base, ok := strings.CutSuffix(traces, "/v1/traces")
	if !ok {
		return ""
	}
	return base + "/v1/metrics"
}

func (h *HTTPSink) post(endpoint string, payload map[string]any) error {
	body, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	resp, err := h.Client.Post(endpoint, "application/json", bytes.NewReader(body))
	if err != nil {
		return err
	}
	resp.Body.Close()
	if resp.StatusCode >= 300 {
		return fmt.Errorf("otlp endpoint answered %s", resp.Status)
	}
	return nil
}

// CheckLoopback refuses an OTLP endpoint that is not http(s) on a loopback
// address (localhost, 127.0.0.0/8, ::1).
func CheckLoopback(endpoint string) error {
	u, err := url.Parse(endpoint)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return fmt.Errorf("INTELLIDOCS_OTLP_ENDPOINT must be an http(s) URL, not %q", endpoint)
	}
	host := u.Hostname()
	if host == "localhost" {
		return nil
	}
	if ip := net.ParseIP(host); ip != nil && ip.IsLoopback() {
		return nil
	}
	return fmt.Errorf("INTELLIDOCS_OTLP_ENDPOINT must be on this machine (localhost, 127.0.0.1 or ::1), not %q: spans never leave it", host)
}
