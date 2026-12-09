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

// Queue is the Exporter the server uses: Export hands the span to a bounded
// queue and returns at once; one goroutine drains it into the sinks. A full
// queue drops the span and counts it. A sink's error is counted, never
// returned: an export never fails a request.
type Queue struct {
	ch      chan *Span
	sinks   []Sink
	dropped atomic.Int64
	failed  atomic.Int64
	done    chan struct{}
	once    sync.Once
}

// NewQueue starts the exporter goroutine over the sinks.
func NewQueue(size int, sinks ...Sink) *Queue {
	if size <= 0 {
		size = DefaultQueue
	}
	q := &Queue{ch: make(chan *Span, size), sinks: sinks, done: make(chan struct{})}
	go q.run()
	return q
}

// Export queues the span, or drops it when the queue is full.
func (q *Queue) Export(s *Span) {
	select {
	case q.ch <- s:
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
	for s := range q.ch {
		batch := []*Span{s}
	more:
		for len(batch) < 256 {
			select {
			case next, ok := <-q.ch:
				if !ok {
					break more
				}
				batch = append(batch, next)
			default:
				break more
			}
		}
		for _, sink := range q.sinks {
			if err := sink.Write(batch); err != nil {
				q.failed.Add(1)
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
type FileSink struct {
	Path     string
	MaxBytes int64
	Service  string
}

func (f *FileSink) Write(spans []*Span) error {
	line, err := json.Marshal(OTLP(f.Service, spans))
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(f.Path), 0o755); err != nil {
		return err
	}
	max := f.MaxBytes
	if max <= 0 {
		max = DefaultMaxFileBytes
	}
	if st, err := os.Stat(f.Path); err == nil && st.Size()+int64(len(line)) > max {
		_ = os.Rename(f.Path, f.Path+".1")
	}
	file, err := os.OpenFile(f.Path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return err
	}
	defer file.Close()
	_, err = file.Write(append(line, '\n'))
	return err
}

// HTTPSink posts each batch as OTLP/HTTP JSON to a collector on this
// machine (INTELLIDOCS_OTLP_ENDPOINT, e.g. http://127.0.0.1:4318/v1/traces).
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
	body, err := json.Marshal(OTLP(h.Service, spans))
	if err != nil {
		return err
	}
	resp, err := h.Client.Post(h.Endpoint, "application/json", bytes.NewReader(body))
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
