// Package trace gives the API's requests and its calls to the AI service
// spans of one trace, carried to the AI service in a W3C traceparent
// header, so a document's upload, its job, its run and every model call in
// it share a trace id. It is a small hand-written tracer, not the
// OpenTelemetry SDK, so the desktop build stays small; its spans are
// exported in OTLP JSON shape by an Exporter.
//
// A span holds ids, names, the method, the route pattern, the status and
// timings, never a query string, a body or a value.
// See docs/adr/0006-durable-traceable-runs.md.
package trace

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"regexp"
	"sync"
	"time"
)

// Header is the W3C trace context header.
const Header = "traceparent"

var traceparentRE = regexp.MustCompile(`^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$`)

// Parent is a parsed traceparent: the trace, the parent span and the flags.
type Parent struct {
	TraceID string // 32 lowercase hex, not all zero
	SpanID  string // 16 lowercase hex, not all zero
	Flags   string // 2 lowercase hex
}

// Parse reads a traceparent header; ok is false for a malformed one or an
// all-zero id.
func Parse(value string) (Parent, bool) {
	m := traceparentRE.FindStringSubmatch(value)
	if m == nil || allZero(m[1]) || allZero(m[2]) {
		return Parent{}, false
	}
	return Parent{TraceID: m[1], SpanID: m[2], Flags: m[3]}, true
}

// String formats the traceparent header.
func (p Parent) String() string {
	return "00-" + p.TraceID + "-" + p.SpanID + "-" + p.Flags
}

func allZero(s string) bool {
	for _, c := range s {
		if c != '0' {
			return false
		}
	}
	return true
}

func randomHex(n int) string {
	b := make([]byte, n)
	for {
		if _, err := rand.Read(b); err != nil {
			panic(err) // crypto/rand never fails on supported platforms
		}
		if s := hex.EncodeToString(b); !allZero(s) {
			return s
		}
	}
}

// NewTraceID is a random 16-byte trace id in hex.
func NewTraceID() string { return randomHex(16) }

// NewSpanID is a random 8-byte span id in hex.
func NewSpanID() string { return randomHex(8) }

// Kind is a span's OpenTelemetry kind.
type Kind int

const (
	KindInternal Kind = 1
	KindServer   Kind = 2
	KindClient   Kind = 3
)

// Span is one timed operation of a trace.
type Span struct {
	TraceID  string
	SpanID   string
	ParentID string // "" for a trace's root
	Name     string
	Kind     Kind
	Start    time.Time
	End      time.Time
	Error    bool

	mu       sync.Mutex
	attrs    map[string]any
	ended    bool
	orgID    string // the organisation the request acts for, once known
	unstored bool   // of a request NotStored lists (store.go)
}

// SetOrg records the organisation the context's span acts for, which its
// children started afterwards inherit. Only a span with one is stored in
// the database.
func SetOrg(ctx context.Context, orgID string) {
	if s := FromContext(ctx); s != nil {
		s.mu.Lock()
		s.orgID = orgID
		s.mu.Unlock()
	}
}

// Set records an attribute; only the keys in AllowedAttributes are kept.
func (s *Span) Set(key string, value any) {
	if s == nil || !AllowedAttributes[key] {
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.attrs == nil {
		s.attrs = map[string]any{}
	}
	s.attrs[key] = value
}

// Attributes is a copy of the span's attributes.
func (s *Span) Attributes() map[string]any {
	s.mu.Lock()
	defer s.mu.Unlock()
	out := make(map[string]any, len(s.attrs))
	for k, v := range s.attrs {
		out[k] = v
	}
	return out
}

// Traceparent is the header that makes the receiver's work a child of s.
func (s *Span) Traceparent() string {
	return Parent{TraceID: s.TraceID, SpanID: s.SpanID, Flags: "01"}.String()
}

// AllowedAttributes are the only attribute keys a span keeps: ids, names,
// the method, the route pattern, the status. Never a value, a query string
// or a body (docs/adr/0008-patient-data-protection.md).
var AllowedAttributes = map[string]bool{
	"http.request.method":       true,
	"http.route":                true,
	"http.response.status_code": true,
	"server.address":            true,
	"intellidocs.document_id":   true,
	"intellidocs.run_id":        true,
}

// Exporter receives every ended span. Export must not block for long: an
// exporter queues and drops rather than slow a request.
type Exporter interface {
	Export(*Span)
}

// Tracer starts spans and hands the ended ones to its exporter.
type Tracer struct {
	exporter Exporter
	now      func() time.Time
}

// New is a tracer exporting to exp; nil discards every span.
func New(exp Exporter) *Tracer {
	return &Tracer{exporter: exp, now: time.Now}
}

type ctxKey struct{}

// FromContext is the span the context carries, or nil.
func FromContext(ctx context.Context) *Span {
	s, _ := ctx.Value(ctxKey{}).(*Span)
	return s
}

// WithSpan is ctx carrying s.
func WithSpan(ctx context.Context, s *Span) context.Context {
	return context.WithValue(ctx, ctxKey{}, s)
}

// Start begins a span: a child of the context's span, or the root of a new
// trace. The returned context carries it.
func (t *Tracer) Start(ctx context.Context, name string, kind Kind) (context.Context, *Span) {
	s := &Span{SpanID: NewSpanID(), Name: name, Kind: kind, Start: t.clock()}
	if parent := FromContext(ctx); parent != nil {
		s.TraceID, s.ParentID = parent.TraceID, parent.SpanID
		parent.mu.Lock()
		s.orgID, s.unstored = parent.orgID, parent.unstored
		parent.mu.Unlock()
	} else {
		s.TraceID = NewTraceID()
	}
	return WithSpan(ctx, s), s
}

// End closes the span and exports it, once.
func (t *Tracer) End(s *Span) {
	if s == nil {
		return
	}
	s.mu.Lock()
	if s.ended {
		s.mu.Unlock()
		return
	}
	s.ended = true
	s.End = t.clock()
	s.mu.Unlock()
	if t != nil && t.exporter != nil {
		t.exporter.Export(s)
	}
}

func (t *Tracer) clock() time.Time {
	if t == nil || t.now == nil {
		return time.Now()
	}
	return t.now()
}
