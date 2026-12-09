package httpapi

import (
	"encoding/json"
	"net/http"
	"testing"

	"backend/internal/db"
)

// The spend view through the API: the AI service builds it for the
// caller's organisation, the parameters are checked first, and the read
// is audited with counts only. See docs/finance.md#spend.

func spendAI(path string, raw []byte) (int, []byte) {
	if path != "/internal/org-view" {
		return 0, nil
	}
	var in struct {
		Domain string            `json:"domain"`
		View   string            `json:"view"`
		OrgID  string            `json:"org_id"`
		Params map[string]string `json:"params"`
	}
	_ = json.Unmarshal(raw, &in)
	if in.Domain != "finance" || in.View != "spend" {
		return http.StatusUnprocessableEntity, []byte(`{"detail":"unknown view"}`)
	}
	out, _ := json.Marshal(map[string]any{
		"group": in.Params["group"], "org": in.OrgID, "from": in.Params["from"],
		"rows": []any{map[string]any{"key": "2026-04", "label": "April 2026", "currency": "INR", "sum": "100.00",
			"documents": []any{map[string]any{"document_id": "d1", "name": "Acme bill.pdf", "amount": "100.00"}}}},
		"counted": 3, "left_out": []any{map[string]any{"document_id": "d2", "reason": "duplicate"}},
	})
	return http.StatusOK, out
}

func TestTheSpendViewIsBuiltForTheCallersOrganisationAndAudited(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = spendAI
	before := e.store.eventCount()

	rec := e.do(http.MethodGet, "/spend?group=vendor&from=2026-04-01&to=2026-04-30", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("GET /spend = %d %s", rec.Code, rec.Body)
	}
	view := decodeJSON[map[string]any](t, rec)
	if view["group"] != "vendor" || view["org"] != "org-1" || view["from"] != "2026-04-01" {
		t.Errorf("view = %v", view)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actSpendViewed || deref(events[0].TargetType) != targetSpend {
		t.Fatalf("audit = %+v", events)
	}
	d := events[0].Details
	if d["group"] != "vendor" || d["rows"] != 1 || d["documents"] != 3 || d["left_out"] != 1 {
		t.Errorf("details = %v", d)
	}
	e.noNames(before, "Acme")

	// With no grouping, by month.
	rec = e.do(http.MethodGet, "/spend", auth, nil, "")
	if v := decodeJSON[map[string]any](t, rec); v["group"] != "month" {
		t.Errorf("default group = %v", v["group"])
	}
}

func TestTheSpendViewsParametersAreCheckedFirst(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = spendAI
	for _, q := range []string{"?group=weekday", "?from=01/04/2026", "?to=2026-13-01", "?from=2026-05-01&to=2026-04-01"} {
		if rec := e.do(http.MethodGet, "/spend"+q, auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("%s = %d", q, rec.Code)
		}
	}
	for _, c := range e.ai.received() {
		if c.Path == "/internal/org-view" {
			t.Errorf("a refused request reached the AI service")
		}
	}
	if rec := e.do(http.MethodPost, "/spend", auth, nil, ""); rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("POST = %d", rec.Code)
	}
}

func TestTheSpendViewNeedsSummaryReadAndAnAnsweringService(t *testing.T) {
	e := newTestEnv(t)
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	if rec := e.do(http.MethodGet, "/spend", admin, nil, ""); rec.Code != http.StatusForbidden {
		t.Errorf("an admin = %d", rec.Code)
	}
	_, auth := e.login("me@hospital.test")
	e.ai.status = http.StatusInternalServerError
	before := e.store.eventCount()
	if rec := e.do(http.MethodGet, "/spend", auth, nil, ""); rec.Code != http.StatusServiceUnavailable {
		t.Errorf("AI down = %d", rec.Code)
	}
	for _, ev := range e.store.newEvents(before) {
		if ev.Action == actSpendViewed {
			t.Error("an unbuilt view was audited as read")
		}
	}
}

func TestMeNamesThePacksTheOrganisationHasDocumentsFor(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	if me := decodeJSON[meResponse](t, e.do(http.MethodGet, "/auth/me", auth, nil, "")); me.Domains == nil || len(me.Domains) != 0 {
		t.Errorf("no documents = %v", me.Domains)
	}
	doc := e.uploadToOrg(auth, "", pdfBytes)
	if me := decodeJSON[meResponse](t, e.do(http.MethodGet, "/auth/me", auth, nil, "")); len(me.Domains) != 0 {
		t.Errorf("not yet routed = %v", me.Domains)
	}
	e.store.mu.Lock()
	e.store.documents[doc.ID].Domain = "finance"
	e.store.mu.Unlock()
	if me := decodeJSON[meResponse](t, e.do(http.MethodGet, "/auth/me", auth, nil, "")); len(me.Domains) != 1 || me.Domains[0] != "finance" {
		t.Errorf("one document = %v", me.Domains)
	}
}
