package trace

import (
	"context"
	"time"
)

// NotStored are the requests whose spans are not kept in the database: they
// start no traced work, and the app sends them over and over (the session
// and health checks, the reads a screen polls while a document is read or a
// question answered, and the trace screens themselves). Static files match
// no route, and a request with no session has no organisation, so neither
// is stored. One of these that fails is kept all the same.
var NotStored = map[string]bool{
	"GET /healthz":       true,
	"GET /auth/mode":     true,
	"GET /auth/me":       true,
	"GET /environment":   true,
	"GET /models":        true,
	"GET /documents":     true,
	"GET /documents/":    true,
	"GET /folders/":      true,
	"GET /chat/":         true,
	"GET /admin/traces":  true,
	"GET /admin/traces/": true,
}

// StoredSpan is a span as the trace_spans table keeps it.
type StoredSpan struct {
	TraceID    string
	SpanID     string
	ParentID   string // "" for a trace's root
	OrgID      string
	Name       string
	Kind       string // server, client or internal
	Start      time.Time
	End        time.Time
	Failed     bool
	Attributes map[string]any
}

// SpanStore keeps spans in the database.
type SpanStore interface {
	InsertSpans(ctx context.Context, spans []StoredSpan) error
}

// storeTimeout bounds one batch's write, so a slow database fills the queue,
// which drops spans, and holds up nothing else.
const storeTimeout = 5 * time.Second

// DatabaseSink keeps the spans of requests made for an organisation, for the
// app's trace view, except those NotStored lists. Ids in a route are left
// out of it. See docs/adr/0006-durable-traceable-runs.md.
type DatabaseSink struct {
	Store SpanStore
}

func (d *DatabaseSink) Write(spans []*Span) error {
	var out []StoredSpan
	for _, s := range spans {
		attrs := s.Attributes()
		s.mu.Lock()
		keep := s.orgID != "" && (!s.unstored || s.Error)
		row := StoredSpan{
			TraceID: s.TraceID, SpanID: s.SpanID, ParentID: s.ParentID, OrgID: s.orgID,
			Name: withoutIDs(s.Name), Kind: s.Kind.String(), Start: s.Start, End: s.End, Failed: s.Error,
			Attributes: attrs,
		}
		s.mu.Unlock()
		if !keep {
			continue
		}
		if route, ok := attrs["http.route"].(string); ok {
			attrs["http.route"] = withoutIDs(route)
		}
		out = append(out, row)
	}
	if len(out) == 0 {
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), storeTimeout)
	defer cancel()
	return d.Store.InsertSpans(ctx, out)
}

// String is the kind as the database keeps it.
func (k Kind) String() string {
	switch k {
	case KindServer:
		return "server"
	case KindClient:
		return "client"
	default:
		return "internal"
	}
}
