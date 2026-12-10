package httpapi

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"backend/internal/db"
	"backend/internal/trace"
)

// Traces through the API: admins only, the caller's organisation, audited
// with ids and counts; and which of the API's own spans are stored.

const aTrace = "4bf92f3577b34da6a3ce929d0e0e4736"

func TestATraceIsItsOrganisationsAndAudited(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.loginWith("admin@hospital.test", db.RoleAdmin)
	other := strings.Repeat("ab", 16)
	span := db.TraceSpan{SpanID: "00f067aa0ba902b7", Name: "POST /documents", Status: "ok"}
	e.store.spans = map[string][]db.TraceSpan{"org-1/" + aTrace: {span, span}, "org-2/" + other: {span}}

	before := e.store.eventCount()
	rec := e.do(http.MethodGet, "/admin/traces/"+aTrace, auth, nil, "")
	if rec.Code != http.StatusOK || strings.Count(rec.Body.String(), "POST /documents") != 2 {
		t.Fatalf("trace = %d %s", rec.Code, rec.Body)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actOneTraceViewed || *events[0].TargetID != aTrace ||
		events[0].Details["spans"] != 2 || len(events[0].Details) != 1 {
		t.Errorf("audit = %+v", events)
	}
	for _, id := range []string{other, "", "nonsense", strings.ToUpper(aTrace), aTrace + "/x"} {
		if rec := e.do(http.MethodGet, "/admin/traces/"+id, auth, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("trace %q = %d", id, rec.Code)
		}
	}
}

func TestATraceNamesItsDocumentOnlyToSomeoneWhoMayReadIt(t *testing.T) {
	for _, shown := range []bool{false, true} {
		e := newTestEnv(t)
		roles := []string{db.RoleAdmin}
		if shown {
			roles = append(roles, db.RoleReviewer)
		}
		_, auth := e.loginWith("admin@hospital.test", roles...)
		e.store.spans = map[string][]db.TraceSpan{"org-1/" + aTrace: {{
			Name: "pipeline run", Attributes: json.RawMessage(`{"intellidocs.document_id": "the-doc", "intellidocs.run_id": "the-run"}`),
		}}}
		body := e.do(http.MethodGet, "/admin/traces/"+aTrace, auth, nil, "").Body.String()
		if strings.Contains(body, "the-doc") != shown || !strings.Contains(body, "the-run") {
			t.Errorf("may read documents %v: %s", shown, body)
		}
	}
}

func TestTheTraceListIsFiltered(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.loginWith("admin@hospital.test", db.RoleAdmin)
	e.store.traceList = map[string][]db.TraceSummary{"org-1": {{TraceID: aTrace, Kind: "document"}}, "org-2": {{}, {}}}
	before := e.store.eventCount()
	rec := e.do(http.MethodGet, "/admin/traces?window=hour&kind=work&status=failed", auth, nil, "")
	out := decodeJSON[tracesOut](t, rec)
	if rec.Code != http.StatusOK || len(out.Traces) != 1 || out.Window != "hour" {
		t.Fatalf("traces = %d %+v", rec.Code, out)
	}
	if f := e.store.traceAsked; f.Kind != "work" || f.Status != "failed" || f.Since.IsZero() {
		t.Errorf("filter = %+v", f)
	}
	if ev := e.store.newEvents(before); len(ev) != 1 || ev[0].Action != actTracesListed || ev[0].Details["entries"] != 1 {
		t.Errorf("audit = %+v", ev)
	}
	for _, q := range []string{"window=year", "kind=x", "status=x"} {
		if rec := e.do(http.MethodGet, "/admin/traces?"+q, auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("%s = %d", q, rec.Code)
		}
	}
}

func TestTracesAreForAdmins(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	for _, path := range []string{"/admin/traces", "/admin/traces/" + aTrace, "/admin/traces/nonsense"} {
		if rec := e.do(http.MethodGet, path, auth, nil, ""); rec.Code != http.StatusForbidden {
			t.Errorf("a reviewer's %s = %d", path, rec.Code)
		}
	}
}

func TestOldSpansArePurgedByAge(t *testing.T) {
	e := newTestEnv(t)
	e.server.PurgeOldSpans(context.Background(), 48*time.Hour)
	if got := e.server.now().Sub(e.store.spansSince); got < 48*time.Hour || got > 49*time.Hour {
		t.Errorf("kept %v", got)
	}
}

type keptSpans struct {
	mu    sync.Mutex
	spans []trace.StoredSpan
}

func (k *keptSpans) InsertSpans(_ context.Context, spans []trace.StoredSpan) error {
	k.mu.Lock()
	defer k.mu.Unlock()
	k.spans = append(k.spans, spans...)
	return nil
}

func TestRequestsStoreTheirSpansWithTheOrganisation(t *testing.T) {
	e := newTestEnv(t)
	kept := &keptSpans{}
	q := trace.NewQueue(100, &trace.DatabaseSink{Store: kept})
	e.server.tracer = trace.New(q)
	e.server.handler = trace.Middleware(e.server.tracer, trace.Route(e.server.mux))
	_, auth := e.loginWith("admin@hospital.test", db.RoleAdmin)
	e.ai.respond = liveAI

	e.do(http.MethodGet, "/admin/metrics", auth, nil, "") // calls the AI service
	e.do(http.MethodGet, "/auth/me", auth, nil, "")       // polled
	e.do(http.MethodGet, "/nothing-here", auth, nil, "")  // no route
	e.server.ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(http.MethodGet, "/admin/runs", nil))
	q.Close()

	if len(kept.spans) != 2 {
		t.Fatalf("stored = %+v", kept.spans)
	}
	call, request := kept.spans[0], kept.spans[1]
	if request.Name != "GET /admin/metrics" || request.Kind != "server" || request.OrgID != "org-1" || request.ParentID != "" {
		t.Errorf("request = %+v", request)
	}
	if call.Kind != "client" || call.OrgID != "org-1" || call.TraceID != request.TraceID || call.ParentID != request.SpanID {
		t.Errorf("call = %+v", call)
	}
}

func TestEveryRouteNotStoredExists(t *testing.T) {
	e := newTestEnv(t)
	for name := range trace.NotStored {
		method, path, _ := strings.Cut(name, " ")
		if _, pattern := e.server.mux.Handler(httptest.NewRequest(method, path, nil)); pattern != path {
			t.Errorf("%s is listed, but the route is %q", name, pattern)
		}
	}
}
