package trace

import (
	"bufio"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

func endedSpan(t *testing.T) *Span {
	t.Helper()
	tr := New(nil)
	ctx, root := tr.Start(context.Background(), "POST /patients/", KindServer)
	root.Set("http.request.method", "POST")
	root.Set("http.response.status_code", 201)
	_, child := tr.Start(ctx, "POST /internal/generate-insights", KindClient)
	child.Set("http.route", "/internal/generate-insights")
	child.Error = true
	tr.End(child)
	return child
}

func TestTheFileSinkWritesOTLPJSONWithOnlyAllowedKeys(t *testing.T) {
	path := filepath.Join(t.TempDir(), "logs", "spans-api.jsonl")
	q := NewQueue(8, &FileSink{Path: path, Service: ServiceName})
	s := endedSpan(t)
	q.Export(s)
	q.Close()

	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	if !sc.Scan() {
		t.Fatal("no line written")
	}
	var req struct {
		ResourceSpans []struct {
			Resource struct {
				Attributes []struct{ Key string } `json:"attributes"`
			} `json:"resource"`
			ScopeSpans []struct {
				Spans []struct {
					TraceID      string `json:"traceId"`
					SpanID       string `json:"spanId"`
					ParentSpanID string `json:"parentSpanId"`
					Name         string `json:"name"`
					Kind         int    `json:"kind"`
					Start        string `json:"startTimeUnixNano"`
					End          string `json:"endTimeUnixNano"`
					Attributes   []struct {
						Key   string         `json:"key"`
						Value map[string]any `json:"value"`
					} `json:"attributes"`
					Status *struct{ Code int } `json:"status"`
				} `json:"spans"`
			} `json:"scopeSpans"`
		} `json:"resourceSpans"`
	}
	if err := json.Unmarshal(sc.Bytes(), &req); err != nil {
		t.Fatalf("not JSON: %v", err)
	}
	got := req.ResourceSpans[0].ScopeSpans[0].Spans[0]
	if got.TraceID != s.TraceID || got.SpanID != s.SpanID || got.ParentSpanID != s.ParentID ||
		got.Kind != int(KindClient) || got.Start == "" || got.End == "" || got.Status == nil || got.Status.Code != 2 {
		t.Errorf("span = %+v", got)
	}
	for _, a := range got.Attributes {
		if !AllowedAttributes[a.Key] {
			t.Errorf("attribute %q is not allowed", a.Key)
		}
	}
	if req.ResourceSpans[0].Resource.Attributes[0].Key != "service.name" {
		t.Errorf("resource = %+v", req.ResourceSpans[0].Resource)
	}
}

func TestTheFileSinkRotatesAtItsCap(t *testing.T) {
	path := filepath.Join(t.TempDir(), "spans.jsonl")
	sink := &FileSink{Path: path, MaxBytes: 200, Service: ServiceName}
	for range 5 {
		if err := sink.Write([]*Span{endedSpan(t)}); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := os.Stat(path + ".1"); err != nil {
		t.Errorf("no rotated file: %v", err)
	}
	if st, _ := os.Stat(path); st == nil || st.Size() > 2000 {
		t.Errorf("current file = %+v", st)
	}
}

type blockedSink struct{ release chan struct{} }

func (b blockedSink) Write([]*Span) error { <-b.release; return nil }

func TestAFullQueueDropsInsteadOfBlocking(t *testing.T) {
	release := make(chan struct{})
	q := NewQueue(2, blockedSink{release})
	start := time.Now()
	for range 50 {
		q.Export(endedSpan(t))
	}
	if time.Since(start) > time.Second {
		t.Error("Export blocked")
	}
	if q.Dropped() == 0 {
		t.Error("nothing was dropped")
	}
	close(release)
	q.Close()
}

func TestAnOTLPEndpointMustBeOnThisMachine(t *testing.T) {
	for _, ok := range []string{"http://127.0.0.1:4318/v1/traces", "http://localhost:4318/v1/traces", "http://[::1]:4318/v1/traces"} {
		if err := CheckLoopback(ok); err != nil {
			t.Errorf("%s refused: %v", ok, err)
		}
	}
	for _, bad := range []string{"http://collector.example.com/v1/traces", "http://10.0.0.5:4318", "ftp://127.0.0.1", "127.0.0.1:4318", ""} {
		if err := CheckLoopback(bad); err == nil {
			t.Errorf("%s accepted", bad)
		}
	}
	if _, err := NewHTTPSink("http://collector.example.com/v1/traces", ServiceName); err == nil {
		t.Error("NewHTTPSink accepted a remote endpoint")
	}
}

func TestTheHTTPSinkPostsOTLPJSON(t *testing.T) {
	var mu sync.Mutex
	var got []byte
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		buf := new(strings.Builder)
		_, _ = bufio.NewReader(r.Body).WriteTo(buf)
		got = []byte(buf.String())
	}))
	defer srv.Close()
	sink, err := NewHTTPSink(srv.URL+"/v1/traces", ServiceName)
	if err != nil {
		t.Fatal(err)
	}
	if err := sink.Write([]*Span{endedSpan(t)}); err != nil {
		t.Fatal(err)
	}
	mu.Lock()
	defer mu.Unlock()
	if !strings.Contains(string(got), `"resourceSpans"`) {
		t.Errorf("posted %s", got)
	}
}
