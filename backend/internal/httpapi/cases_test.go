package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"backend/internal/db"
)

// A case is created in a known domain, listed by domain, read and deleted
// within the caller's organisation, and every one of those is audited with
// ids and counts, never the case's name. See docs/adr/0018-domain-packs.md.
func TestCasesAreCreatedListedReadAndAudited(t *testing.T) {
	e := newTestEnv(t)
	meID, auth := e.login("me@hospital.test")
	before := e.store.eventCount()

	rec := e.postJSON("/cases", auth, map[string]any{"domain": "invoices", "name": "  Sharma   household "})
	if rec.Code != http.StatusCreated {
		t.Fatalf("create = %d: %s", rec.Code, rec.Body)
	}
	c := decodeJSON[db.Case](t, rec)
	if c.Domain != "invoices" || c.Name != "Sharma household" || c.CreatedBy == nil || *c.CreatedBy != meID {
		t.Errorf("case = %+v", c)
	}

	cases := decodeJSON[[]db.Case](t, e.do(http.MethodGet, "/cases?domain=invoices", auth, nil, ""))
	if len(cases) != 1 || cases[0].ID != c.ID || cases[0].Documents == nil || *cases[0].Documents != 0 {
		t.Errorf("cases = %+v", cases)
	}
	got := decodeJSON[db.Case](t, e.do(http.MethodGet, "/cases/"+c.ID, auth, nil, ""))
	if got.ID != c.ID || got.Name != c.Name {
		t.Errorf("case = %+v", got)
	}

	events := e.store.newEvents(before)
	want := []string{actCaseCreated, actCasesListed, actCaseViewed}
	if len(events) != len(want) {
		t.Fatalf("audit = %+v", events)
	}
	for i, ev := range events {
		if ev.Action != want[i] {
			t.Errorf("event %d = %s, want %s", i, ev.Action, want[i])
		}
		raw, _ := json.Marshal(ev.Details)
		if strings.Contains(string(raw), "Sharma") {
			t.Errorf("audit details hold the case's name: %s", raw)
		}
	}
	if events[0].TargetType == nil || *events[0].TargetType != targetCase || events[0].TargetID == nil || *events[0].TargetID != c.ID {
		t.Errorf("created event = %+v", events[0])
	}
	ids, _ := events[1].Details["case_ids"].([]string)
	if len(ids) != 1 || ids[0] != c.ID {
		t.Errorf("listed event = %+v", events[1].Details)
	}
}

func TestACaseNeedsAKnownDomainAndAName(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	for name, body := range map[string]map[string]any{
		"medical is a patient": {"domain": "medical", "name": "X"},
		"unknown domain":       {"domain": "recipes", "name": "X"},
		"no name":              {"domain": "invoices", "name": "   "},
		"long name":            {"domain": "invoices", "name": strings.Repeat("a", maxCaseName+1)},
		"unknown field":        {"domain": "invoices", "name": "X", "owner": "Y"},
	} {
		if rec := e.postJSON("/cases", auth, body); rec.Code != http.StatusBadRequest {
			t.Errorf("%s: %d", name, rec.Code)
		}
	}
	for _, q := range []string{"", "?domain=medical", "?domain=recipes"} {
		if rec := e.do(http.MethodGet, "/cases"+q, auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("GET /cases%s = %d", q, rec.Code)
		}
	}
	if rec := e.postJSON("/cases", auth, map[string]any{"domain": "invoices", "name": strings.Repeat("a", maxCaseName)}); rec.Code != http.StatusCreated {
		t.Errorf("longest name = %d", rec.Code)
	}
}

func TestAnotherOrganisationsCaseIsNotFound(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	theirs, _ := e.store.CreateCase(t.Context(), "org-2", "", "invoices", "Theirs", nil)
	for _, m := range []string{http.MethodGet, http.MethodDelete} {
		if rec := e.do(m, "/cases/"+theirs.ID, auth, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("%s = %d", m, rec.Code)
		}
	}
	if rec := e.do(http.MethodGet, "/cases/"+theirs.ID+"/documents", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("documents = %d", rec.Code)
	}
	body, contentType := multipartFile(t, "file", "bill.pdf", pdfBytes)
	if rec := e.do(http.MethodPost, "/cases/"+theirs.ID+"/documents", auth, body, contentType); rec.Code != http.StatusNotFound {
		t.Errorf("upload = %d", rec.Code)
	}
	cases := decodeJSON[[]db.Case](t, e.do(http.MethodGet, "/cases?domain=invoices", auth, nil, ""))
	if len(cases) != 0 {
		t.Errorf("cases = %+v", cases)
	}
}

// A case's document is uploaded, listed and processed like a patient's;
// it has no patient, so no patient summary is asked for, and its audit row
// names the case.
func TestACasesDocumentIsUploadedAndProcessed(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	c := decodeJSON[db.Case](t, e.postJSON("/cases", auth, map[string]any{"domain": "invoices", "name": "Home"}))
	before := e.store.eventCount()

	body, contentType := multipartFile(t, "file", "bill.pdf", pdfBytes)
	rec := e.do(http.MethodPost, "/cases/"+c.ID+"/documents", auth, body, contentType)
	if rec.Code != http.StatusCreated {
		t.Fatalf("upload = %d: %s", rec.Code, rec.Body)
	}
	doc := decodeJSON[db.Document](t, rec)
	if doc.CaseID == nil || *doc.CaseID != c.ID || doc.PatientID != "" || doc.Domain != "invoices" {
		t.Errorf("document = %+v", doc)
	}
	calls := e.ai.received()
	if len(calls) != 1 || calls[0].Path != "/internal/generate-insights" || calls[0].Body["document_id"] != doc.ID {
		t.Errorf("AI calls = %+v", calls)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actDocumentUploaded || events[0].PatientID != nil ||
		events[0].Details["case_id"] != c.ID {
		t.Errorf("audit = %+v", events)
	}

	docs := decodeJSON[[]db.Document](t, e.do(http.MethodGet, "/cases/"+c.ID+"/documents", auth, nil, ""))
	if len(docs) != 1 || docs[0].ID != doc.ID {
		t.Errorf("documents = %+v", docs)
	}
	if rec := e.do(http.MethodGet, "/documents/"+doc.ID, auth, nil, ""); rec.Code != http.StatusOK {
		t.Errorf("GET document = %d", rec.Code)
	}
	cases := decodeJSON[[]db.Case](t, e.do(http.MethodGet, "/cases?domain=invoices", auth, nil, ""))
	if len(cases) != 1 || *cases[0].Documents != 1 {
		t.Errorf("cases = %+v", cases)
	}
}

func TestDeletingACaseHidesItAndItsDocuments(t *testing.T) {
	e := newTestEnv(t)
	meID, auth := e.login("me@hospital.test")
	c := decodeJSON[db.Case](t, e.postJSON("/cases", auth, map[string]any{"domain": "invoices", "name": "Home"}))
	body, contentType := multipartFile(t, "file", "bill.pdf", pdfBytes)
	doc := decodeJSON[db.Document](t, e.do(http.MethodPost, "/cases/"+c.ID+"/documents", auth, body, contentType))
	before := e.store.eventCount()

	if rec := e.do(http.MethodDelete, "/cases/"+c.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete = %d: %s", rec.Code, rec.Body)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actCaseDeleted || events[0].Details["documents"] != 1 {
		t.Fatalf("audit = %+v", events)
	}
	if e.store.deleted[doc.ID] != meID {
		t.Error("the case's document was not deleted with it")
	}
	for _, path := range []string{"/cases/" + c.ID, "/cases/" + c.ID + "/documents", "/documents/" + doc.ID} {
		if rec := e.do(http.MethodGet, path, auth, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("GET %s = %d, want 404", path, rec.Code)
		}
	}
	if rec := e.do(http.MethodDelete, "/cases/"+c.ID, auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("second delete = %d", rec.Code)
	}
}

func TestCaseRoutesNeedTheirPermissions(t *testing.T) {
	e := newTestEnv(t)
	_, admin := e.loginWith(testAdmin, db.RoleAdmin)
	if rec := e.do(http.MethodGet, "/cases?domain=invoices", admin, nil, ""); rec.Code != http.StatusForbidden {
		t.Errorf("admin list = %d", rec.Code)
	}
	if rec := e.postJSON("/cases", admin, map[string]any{"domain": "invoices", "name": "X"}); rec.Code != http.StatusForbidden {
		t.Errorf("admin create = %d", rec.Code)
	}
	if rec := e.do(http.MethodGet, "/cases/not-a-uuid", admin, nil, ""); rec.Code != http.StatusBadRequest {
		t.Errorf("bad id = %d", rec.Code)
	}
}
