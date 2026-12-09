package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"backend/internal/db"
)

// A patient's or a vendor's folder summary: read, asked for and printed
// like a patient's, audited on the folder; a custom folder has none.
// See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

// summaryAsks are the folders whose summary the AI service was asked for.
func summaryAsks(e *testEnv) []string {
	var out []string
	for _, c := range e.ai.received() {
		if c.Path == "/internal/generate-summary" {
			out = append(out, c.Body["domain"]+" "+c.Body["owner_id"])
		}
	}
	return out
}

func TestAVendorFoldersSummaryIsReadAskedForAndPrinted(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	f := e.folderVia(auth, map[string]any{"domain": "finance", "name": "Acme"})
	path := "/folders/" + f.ID + "/summary"

	resp := decodeJSON[folderSummaryResponse](t, e.do(http.MethodGet, path, auth, nil, ""))
	if resp.Status != "none" || resp.FolderID != f.ID {
		t.Errorf("never asked for: %+v", resp)
	}
	if rec := e.do(http.MethodGet, path+"/print", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("print without a summary: %d", rec.Code)
	}

	before := e.store.eventCount()
	if rec := e.do(http.MethodPost, path, auth, nil, ""); rec.Code != http.StatusAccepted {
		t.Fatalf("POST = %d %s", rec.Code, rec.Body)
	}
	if got := summaryAsks(e); len(got) != 1 || got[0] != "finance "+f.ID {
		t.Errorf("AI asked = %v", got)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actSummaryRequested || deref(events[0].FolderID) != f.ID ||
		deref(events[0].TargetType) != targetFolder {
		t.Errorf("audit = %+v", events)
	}

	html := "<!DOCTYPE html><body>\n<p>vendor summary</p>"
	e.store.mu.Lock()
	e.store.ff().summaries[f.ID] = &db.PatientSummary{HTML: &html, Status: strPtr("completed")}
	e.store.mu.Unlock()
	resp = decodeJSON[folderSummaryResponse](t, e.do(http.MethodGet, path, auth, nil, ""))
	if resp.Status != "completed" || deref(resp.InsightsHTML) != html {
		t.Errorf("completed: %+v", resp)
	}
	if ev := e.store.audit[len(e.store.audit)-1]; ev.Action != actSummaryViewed || deref(ev.FolderID) != f.ID {
		t.Errorf("view audit = %+v", ev)
	}

	e.ai.respond = func(p string, raw []byte) (int, []byte) {
		if p == "/internal/print-view/summary" {
			return http.StatusOK, []byte(`{"html": "<p>printed vendor</p>"}`)
		}
		return folderAI(p, raw)
	}
	rec := e.do(http.MethodGet, path+"/print", auth, nil, "")
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "printed vendor") {
		t.Fatalf("print: %d %s", rec.Code, rec.Body)
	}
	calls := e.ai.received()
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
	if ev := e.store.audit[len(e.store.audit)-1]; ev.Action != actSummaryPrinted || deref(ev.FolderID) != f.ID {
		t.Errorf("print audit = %+v", ev)
	}
}

func TestOnlyTheOrganisationsEntityFoldersHaveASummary(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	label := e.folderVia(auth, map[string]any{"name": "Tax"})
	mine := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Arjun"})
	e.store.addUserIn("org-2", "someone@elsewhere.test", db.StatusActive)
	other := e.loginAs("someone@elsewhere.test", testPassword)
	for _, c := range []struct {
		path, auth string
	}{
		{"/folders/" + label.ID + "/summary", auth},
		{"/folders/" + mine.ID + "/summary", other},
		{"/folders/" + mine.ID + "/summary/print", other},
	} {
		if rec := e.do(http.MethodGet, c.path, c.auth, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("GET %s = %d", c.path, rec.Code)
		}
	}
	if rec := e.do(http.MethodPost, "/folders/"+label.ID+"/summary", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("POST custom = %d", rec.Code)
	}
	if got := summaryAsks(e); len(got) != 0 {
		t.Errorf("AI asked = %v", got)
	}
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	if rec := e.do(http.MethodPost, "/folders/"+mine.ID+"/summary", admin, nil, ""); rec.Code != http.StatusForbidden {
		t.Errorf("admin = %d", rec.Code)
	}
}

// A move rebuilds the summaries of both folders that have one; a folder
// whose summary was never asked for is left alone. A delete rebuilds its
// folder's.
func TestAMoveOrADeleteRebuildsTheFoldersSummaries(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	arjun := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Arjun"})
	ravi := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Ravi"})
	meera := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Meera"})
	doc := e.uploadToOrg(auth, "", pdfBytes)
	e.routedBy(doc.ID, "rule", "medical", "checks_passed")
	e.store.mu.Lock()
	e.store.documents[doc.ID].FolderID = &arjun.ID
	for _, id := range []string{arjun.ID, ravi.ID} {
		e.store.ff().summaries[id] = &db.PatientSummary{Status: strPtr("completed")}
	}
	e.store.mu.Unlock()

	if rec := e.postJSON("/documents/"+doc.ID+"/move", auth, map[string]any{"folder_id": ravi.ID}); rec.Code != http.StatusOK {
		t.Fatalf("move = %d %s", rec.Code, rec.Body)
	}
	if got := summaryAsks(e); len(got) != 2 || got[0] != "medical "+arjun.ID || got[1] != "medical "+ravi.ID {
		t.Errorf("after the move: %v", got)
	}
	if rec := e.postJSON("/documents/"+doc.ID+"/move", auth, map[string]any{"folder_id": meera.ID}); rec.Code != http.StatusOK {
		t.Fatalf("second move = %d", rec.Code)
	}
	if got := summaryAsks(e); len(got) != 3 || got[2] != "medical "+ravi.ID {
		t.Errorf("Meera has no summary, Ravi had: %v", got)
	}
	e.store.mu.Lock()
	e.store.ff().summaries[meera.ID] = &db.PatientSummary{Status: strPtr("completed")}
	e.store.mu.Unlock()
	if rec := e.do(http.MethodDelete, "/documents/"+doc.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete = %d %s", rec.Code, rec.Body)
	}
	if got := summaryAsks(e); len(got) != 4 || got[3] != "medical "+meera.ID {
		t.Errorf("after the delete: %v", got)
	}
}
