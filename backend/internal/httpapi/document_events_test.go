package httpapi

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"backend/internal/db"
)

func (e *testEnv) documentEvents(internalToken, since string) *httptest.ResponseRecorder {
	e.t.Helper()
	path := "/internal/desktop/document-events"
	if since != "" {
		path += "?since=" + since
	}
	req := httptest.NewRequest(http.MethodGet, path, nil)
	if internalToken != "" {
		req.Header.Set("X-Internal-Token", internalToken)
	}
	rec := httptest.NewRecorder()
	e.server.ServeHTTP(rec, req)
	return rec
}

func TestDocumentEventsGiveIdsAndStatusesOnlyToTheLauncher(t *testing.T) {
	e := desktopEnv(t)
	owner, _ := e.store.GetUserByEmail(context.Background(), testOwner)
	p := e.store.addPatient(owner.OrgID, "EV-1")
	since := time.Date(2026, 11, 30, 9, 0, 0, 0, time.UTC)
	add := func(status string, at time.Time) string {
		id := e.store.addDocument(p, owner.ID, "/uploads/x.pdf")
		e.store.insights[id] = &db.Insight{DocumentID: id, Status: status, UpdatedAt: &at}
		return id
	}
	flagged := add("needs_review", since.Add(time.Minute))
	add("processing", since.Add(time.Minute))
	add("verified", since.Add(time.Minute))
	add("failed", since.Add(-time.Minute))
	audits := len(e.store.audit)

	if rec := e.documentEvents("", since.Format(time.RFC3339)); rec.Code != http.StatusUnauthorized {
		t.Fatalf("no token: %d", rec.Code)
	}
	if rec := e.documentEvents("wrong", since.Format(time.RFC3339)); rec.Code != http.StatusUnauthorized {
		t.Fatalf("wrong token: %d", rec.Code)
	}
	if rec := e.documentEvents(testInternalToken, "yesterday"); rec.Code != http.StatusBadRequest {
		t.Fatalf("bad since: %d", rec.Code)
	}

	rec := e.documentEvents(testInternalToken, since.Format(time.RFC3339))
	if rec.Code != http.StatusOK {
		t.Fatalf("events: %d %s", rec.Code, rec.Body.String())
	}
	body := rec.Body.String()
	if strings.Contains(body, "EV-1") || strings.Contains(body, "report.pdf") || strings.Contains(body, p.FullName) {
		t.Fatalf("an event names the patient or the document: %s", body)
	}
	out := decodeJSON[map[string]any](t, rec)
	events := out["events"].([]any)
	if len(events) != 1 {
		t.Fatalf("events = %v", events)
	}
	ev := events[0].(map[string]any)
	if ev["document_id"] != flagged || ev["status"] != "needs_review" || len(ev) != 3 {
		t.Fatalf("event = %v", ev)
	}
	if out["now"] == nil {
		t.Fatal("no now")
	}

	// Without since: only the time to ask from.
	first := decodeJSON[map[string]any](t, e.documentEvents(testInternalToken, ""))
	if len(first["events"].([]any)) != 0 || first["now"] == nil {
		t.Fatalf("first = %v", first)
	}
	if len(e.store.audit) != audits {
		t.Fatal("the launcher's polls are not audited: they read no patient data")
	}
}

func TestOutsideDesktopModeThereAreNoDocumentEvents(t *testing.T) {
	e := newTestEnv(t)
	if rec := e.documentEvents(testInternalToken, ""); rec.Code != http.StatusNotFound {
		t.Fatalf("events = %d", rec.Code)
	}
}
