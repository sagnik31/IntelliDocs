package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"backend/internal/db"
)

// A folder's summary is read, asked for and printed like a patient's, on
// the case, audited with the same actions.
func TestAFoldersSummaryIsReadAskedForAndPrinted(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	c := decodeJSON[db.Case](t, e.postJSON("/cases", auth, map[string]any{"domain": "finance", "name": "Home"}))

	resp := decodeJSON[caseSummaryResponse](t, e.do(http.MethodGet, "/cases/"+c.ID+"/summary", auth, nil, ""))
	if resp.Status != "none" || resp.CaseID != c.ID {
		t.Errorf("never asked for: %+v", resp)
	}
	if rec := e.do(http.MethodGet, "/cases/"+c.ID+"/summary/print", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("print without a summary: %d", rec.Code)
	}

	before := e.store.eventCount()
	rec := e.do(http.MethodPost, "/cases/"+c.ID+"/summary", auth, strings.NewReader(`{"case_id": "x"}`), "application/json")
	if rec.Code != http.StatusAccepted {
		t.Fatalf("POST = %d", rec.Code)
	}
	calls := e.ai.received()
	last := calls[len(calls)-1]
	if last.Path != "/internal/generate-summary" || last.Body["owner_id"] != c.ID || last.Body["domain"] != "finance" {
		t.Errorf("AI call = %+v", last)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actSummaryRequested || deref(events[0].TargetID) != c.ID ||
		deref(events[0].TargetType) != targetCase || events[0].PatientID != nil {
		t.Errorf("audit = %+v", events)
	}

	html := "<!DOCTYPE html><body>\n<p>folder summary</p>"
	e.store.caseSummaries[c.ID] = &db.PatientSummary{HTML: &html, Status: strPtr("completed")}
	resp = decodeJSON[caseSummaryResponse](t, e.do(http.MethodGet, "/cases/"+c.ID+"/summary", auth, nil, ""))
	if resp.Status != "completed" || deref(resp.InsightsHTML) != html {
		t.Errorf("completed: %+v", resp)
	}
	if ev := e.store.audit[len(e.store.audit)-1]; ev.Action != actSummaryViewed || deref(ev.TargetID) != c.ID {
		t.Errorf("view audit = %+v", ev)
	}

	e.ai.respond = func(path string, raw []byte) (int, []byte) {
		if path == "/internal/print-view/summary" {
			return http.StatusOK, []byte(`{"html": "<p>printed folder</p>"}`)
		}
		return 0, nil
	}
	rec = e.do(http.MethodGet, "/cases/"+c.ID+"/summary/print", auth, nil, "")
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "printed folder") {
		t.Fatalf("print: %d %s", rec.Code, rec.Body)
	}
	calls = e.ai.received()
	var sent struct {
		Domain string `json:"domain"`
		HTML   string `json:"html"`
	}
	if err := json.Unmarshal(calls[len(calls)-1].Raw, &sent); err != nil {
		t.Fatal(err)
	}
	if sent.Domain != "finance" || sent.HTML != html {
		t.Errorf("sent = %+v", sent)
	}
	if ev := e.store.audit[len(e.store.audit)-1]; ev.Action != actSummaryPrinted || deref(ev.TargetID) != c.ID {
		t.Errorf("print audit = %+v", ev)
	}
}

func TestAnotherOrganisationsFolderSummaryIsNotFound(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	theirs, _ := e.store.CreateCase(t.Context(), "org-2", "", "finance", "Theirs", nil)
	for _, m := range []struct{ method, path string }{
		{http.MethodGet, "/cases/" + theirs.ID + "/summary"},
		{http.MethodPost, "/cases/" + theirs.ID + "/summary"},
		{http.MethodGet, "/cases/" + theirs.ID + "/summary/print"},
	} {
		if rec := e.do(m.method, m.path, auth, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("%s %s = %d", m.method, m.path, rec.Code)
		}
	}
	if len(e.ai.received()) != 0 {
		t.Error("the AI service was asked")
	}
	if rec := e.do(http.MethodGet, "/cases/"+theirs.ID+"/summary/other", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("unknown route = %d", rec.Code)
	}
}

// Deleting a folder's document rebuilds the folder's summary if it has
// one, and never asks for a patient summary.
func TestDeletingAFoldersDocumentRebuildsItsSummary(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	c := decodeJSON[db.Case](t, e.postJSON("/cases", auth, map[string]any{"domain": "finance", "name": "Home"}))
	body, contentType := multipartFile(t, "file", "bill.pdf", pdfBytes)
	doc := decodeJSON[db.Document](t, e.do(http.MethodPost, "/cases/"+c.ID+"/documents", auth, body, contentType))
	e.store.caseSummaries[c.ID] = &db.PatientSummary{Status: strPtr("completed")}
	n := len(e.ai.received())

	if rec := e.do(http.MethodDelete, "/documents/"+doc.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete = %d", rec.Code)
	}
	calls := e.ai.received()[n:]
	if len(calls) != 1 || calls[0].Path != "/internal/generate-summary" || calls[0].Body["owner_id"] != c.ID || calls[0].Body["domain"] != "finance" {
		t.Errorf("AI calls = %+v", calls)
	}
}

// A folder export holds its summary's print layout when it has one.
func TestAFolderExportHoldsItsSummary(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	c := decodeJSON[db.Case](t, e.postJSON("/cases", auth, map[string]any{"domain": "finance", "name": "Home"}))
	html := "<!DOCTYPE html><body>\n<p>folder summary</p>"
	e.store.caseSummaries[c.ID] = &db.PatientSummary{HTML: &html, Status: strPtr("completed")}
	e.ai.respond = func(path string, raw []byte) (int, []byte) {
		if path == "/internal/print-view/summary" {
			return http.StatusOK, []byte(`{"html": "<p>printed folder</p>"}`)
		}
		return 0, nil
	}
	before := e.store.eventCount()
	rec := e.do(http.MethodGet, "/cases/"+c.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("export: %d %s", rec.Code, rec.Body)
	}
	files := unzip(t, rec.Body.Bytes())
	if files["summary.html"] != "<p>printed folder</p>" || !strings.Contains(files["README.txt"], "the folder summary") {
		t.Errorf("summary.html = %q", files["summary.html"])
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Details["summary"] != true {
		t.Errorf("audit = %+v", events)
	}
}
