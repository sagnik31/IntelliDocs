package trace

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type recorder struct{ spans []*Span }

func (r *recorder) Export(s *Span) { r.spans = append(r.spans, s) }

func TestATraceparentIsParsedAndFormatted(t *testing.T) {
	good := "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
	p, ok := Parse(good)
	if !ok || p.TraceID != "4bf92f3577b34da6a3ce929d0e0e4736" || p.SpanID != "00f067aa0ba902b7" || p.Flags != "01" {
		t.Fatalf("Parse(%q) = %+v, %v", good, p, ok)
	}
	if p.String() != good {
		t.Errorf("String() = %q", p.String())
	}
}

func TestAMalformedOrAllZeroTraceparentIsRefused(t *testing.T) {
	for _, bad := range []string{
		"",
		"garbage",
		"01-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01", // unknown version
		"00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01", // upper case
		"00-4bf92f3577b34da6a3ce929d0e0e473-00f067aa0ba902b7-01",  // short trace id
		"00-00000000000000000000000000000000-00f067aa0ba902b7-01", // zero trace id
		"00-4bf92f3577b34da6a3ce929d0e0e4736-0000000000000000-01", // zero span id
		"00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01-extra",
	} {
		if p, ok := Parse(bad); ok {
			t.Errorf("Parse(%q) = %+v, want refused", bad, p)
		}
	}
}

func TestNewIdsAreHexOfTheirSizeAndNeverZero(t *testing.T) {
	for range 100 {
		tr, sp := NewTraceID(), NewSpanID()
		if _, ok := Parse("00-" + tr + "-" + sp + "-01"); !ok {
			t.Fatalf("ids %s %s are not a valid traceparent", tr, sp)
		}
	}
}

func TestAChildSpanSharesItsParentsTrace(t *testing.T) {
	rec := &recorder{}
	tr := New(rec)
	ctx, root := tr.Start(context.Background(), "root", KindServer)
	_, child := tr.Start(ctx, "child", KindClient)
	tr.End(child)
	tr.End(root)
	tr.End(root) // once only
	if root.ParentID != "" || child.TraceID != root.TraceID || child.ParentID != root.SpanID {
		t.Errorf("root %+v, child %+v", root, child)
	}
	if len(rec.spans) != 2 {
		t.Errorf("exported %d spans, want 2", len(rec.spans))
	}
	p, ok := Parse(child.Traceparent())
	if !ok || p.TraceID != root.TraceID || p.SpanID != child.SpanID {
		t.Errorf("child traceparent = %q", child.Traceparent())
	}
}

func TestOnlyAllowedAttributesAreKept(t *testing.T) {
	_, s := New(nil).Start(context.Background(), "x", KindInternal)
	s.Set("http.route", "/documents/")
	s.Set("http.request.body", "secret")
	s.Set("patient.name", "Asha")
	got := s.Attributes()
	if len(got) != 1 || got["http.route"] != "/documents/" {
		t.Errorf("attributes = %v", got)
	}
}

func TestTheMiddlewareGivesEachRequestARootSpanWithItsRouteAndStatus(t *testing.T) {
	rec := &recorder{}
	tr := New(rec)
	mux := http.NewServeMux()
	var seen *Span
	mux.HandleFunc("/documents/", func(w http.ResponseWriter, r *http.Request) {
		seen = FromContext(r.Context())
		w.WriteHeader(http.StatusTeapot)
	})
	h := Middleware(tr, Route(mux))

	req := httptest.NewRequest(http.MethodGet, "/documents/abc?name=secret", nil)
	req.Header.Set(Header, "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")
	h.ServeHTTP(httptest.NewRecorder(), req)

	if len(rec.spans) != 1 || seen != rec.spans[0] {
		t.Fatalf("spans = %+v, handler saw %+v", rec.spans, seen)
	}
	s := rec.spans[0]
	if s.ParentID != "" || s.TraceID == "4bf92f3577b34da6a3ce929d0e0e4736" {
		t.Errorf("a browser's traceparent was trusted: %+v", s)
	}
	attrs := s.Attributes()
	if attrs["http.route"] != "/documents/" || attrs["http.response.status_code"] != http.StatusTeapot ||
		attrs["http.request.method"] != http.MethodGet || s.Name != "GET /documents/" {
		t.Errorf("span %q attributes = %v", s.Name, attrs)
	}
	for k, v := range attrs {
		if str, ok := v.(string); ok && strings.Contains(str, "secret") {
			t.Errorf("attribute %s holds the query string: %v", k, v)
		}
	}
}
