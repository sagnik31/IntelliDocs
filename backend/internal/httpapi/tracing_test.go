package httpapi

import (
	"net/http"
	"sync"
	"testing"

	"backend/internal/trace"
)

// spanRecorder keeps every span the API ends.
type spanRecorder struct {
	mu    sync.Mutex
	spans []*trace.Span
}

func (r *spanRecorder) Export(s *trace.Span) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.spans = append(r.spans, s)
}

func (r *spanRecorder) ended() []*trace.Span {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]*trace.Span(nil), r.spans...)
}

func TestAnUploadAndItsAICallAreOneTrace(t *testing.T) {
	rec := &spanRecorder{}
	e := newTestEnvWith(t, func(c *Config) { c.SpanExporter = rec })
	_, auth := e.login("me@hospital.test")
	body, contentType := multipartFile(t, "file", "cbc.pdf", pdfBytes)

	if got := e.do(http.MethodPost, e.uploadPath(), auth, body, contentType); got.Code != http.StatusCreated {
		t.Fatalf("upload: %d %s", got.Code, got.Body)
	}

	calls := e.ai.received()
	if len(calls) != 1 {
		t.Fatalf("AI service got %d calls, want 1", len(calls))
	}
	sent, ok := trace.Parse(calls[0].Traceparent)
	if !ok {
		t.Fatalf("traceparent = %q, not a valid header", calls[0].Traceparent)
	}

	var server, client *trace.Span
	for _, s := range rec.ended() {
		switch {
		case s.Kind == trace.KindServer && s.Attributes()["http.request.method"] == http.MethodPost:
			server = s
		case s.Kind == trace.KindClient:
			client = s
		}
	}
	if server == nil || client == nil {
		t.Fatalf("spans = %+v, want the upload's server span and its AI call", rec.ended())
	}
	if sent.TraceID != server.TraceID || client.TraceID != server.TraceID {
		t.Errorf("trace ids: sent %s, client %s, server %s", sent.TraceID, client.TraceID, server.TraceID)
	}
	if sent.SpanID != client.SpanID || client.ParentID != server.SpanID {
		t.Errorf("the AI call's parent is %s (client span %s, its parent %s, server %s)",
			sent.SpanID, client.SpanID, client.ParentID, server.SpanID)
	}
	if got := client.Attributes()["http.route"]; got != "/internal/generate-insights" {
		t.Errorf("client route = %v", got)
	}
	attrs := server.Attributes()
	if attrs["http.route"] == nil || attrs["http.response.status_code"] != http.StatusCreated {
		t.Errorf("server span attributes = %v", attrs)
	}
}

func TestEveryRequestIsTheRootOfItsOwnTrace(t *testing.T) {
	rec := &spanRecorder{}
	e := newTestEnvWith(t, func(c *Config) { c.SpanExporter = rec })
	req := func() {
		r := e.do(http.MethodGet, "/healthz", "", nil, "")
		if r.Code != http.StatusOK {
			t.Fatalf("healthz: %d", r.Code)
		}
	}
	req()
	req()
	spans := rec.ended()
	if len(spans) != 2 || spans[0].TraceID == spans[1].TraceID {
		t.Fatalf("spans = %+v, want two traces", spans)
	}
	for _, s := range spans {
		if s.ParentID != "" || s.Kind != trace.KindServer {
			t.Errorf("span = %+v, want a server root", s)
		}
	}
}
