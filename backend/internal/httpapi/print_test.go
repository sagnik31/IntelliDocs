package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"backend/internal/db"
)

// A clinician prints a document's page: the API sends the stored record
// and the document's status to the AI service, which builds the print
// layout, and audits the read.
func TestAClinicianPrintsADocumentAndTheReadIsAudited(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	doc := e.store.addDocument(p, me, "a.pdf")
	path := "/documents/" + doc + "/print"

	// No record yet: nothing to print, nothing audited.
	n := len(e.store.audit)
	if rec := e.do(http.MethodGet, path, auth, nil, ""); rec.Code != http.StatusNotFound || len(e.store.audit) != n {
		t.Fatalf("no record: %d", rec.Code)
	}

	e.store.records[doc] = &db.DocumentRecord{DocumentID: doc, SchemaVersion: 1, Record: []byte(`{"schema_version": 1}`)}
	e.store.insights[doc] = &db.Insight{DocumentID: doc, Status: "checks_passed"}
	e.ai.respond = func(path string, raw []byte) (int, []byte) {
		if path == "/internal/print-view/document" {
			return http.StatusOK, []byte(`{"html": "<p>printed</p>"}`)
		}
		return 0, nil
	}
	rec := e.do(http.MethodGet, path, auth, nil, "")
	if rec.Code != http.StatusOK || decodeJSON[map[string]string](t, rec)["html"] != "<p>printed</p>" {
		t.Fatalf("print: %d %s", rec.Code, rec.Body)
	}
	calls := e.ai.received()
	var sent map[string]any
	if err := json.Unmarshal(calls[len(calls)-1].Raw, &sent); err != nil {
		t.Fatal(err)
	}
	if sent["status"] != "checks_passed" || sent["version"] != "development build" || sent["printed_at"] == nil ||
		sent["record"] == nil {
		t.Errorf("sent = %v", sent)
	}
	ev := e.store.audit[len(e.store.audit)-1]
	if ev.Action != actDocumentPrinted || deref(ev.TargetID) != doc || deref(ev.FolderID) != p.ID {
		t.Errorf("audit = %+v", ev)
	}

	// The AI service down: 503, nothing audited.
	e.ai.respond = nil
	e.ai.status = http.StatusInternalServerError
	n = len(e.store.audit)
	if rec := e.do(http.MethodGet, path, auth, nil, ""); rec.Code != http.StatusServiceUnavailable || len(e.store.audit) != n {
		t.Fatalf("AI down: %d", rec.Code)
	}
}

func TestAnotherOrganisationsDocumentOrSummaryDoesNotPrint(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	them := e.store.addUserIn("org-2", "them@other.test", db.StatusActive)
	theirs := e.store.addPatient("org-2", "OT-1")
	doc := e.store.addDocument(theirs, them.ID, "t.pdf")
	e.store.records[doc] = &db.DocumentRecord{DocumentID: doc, SchemaVersion: 1, Record: []byte(`{}`)}
	html := "<p>theirs</p>"
	e.store.ff().summaries[theirs.ID] = &db.PatientSummary{HTML: &html}
	for _, path := range []string{"/documents/" + doc + "/print", "/folders/" + theirs.ID + "/summary/print"} {
		if rec := e.do(http.MethodGet, path, auth, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("%s: %d", path, rec.Code)
		}
	}
	if len(e.ai.received()) != 0 {
		t.Fatal("the AI service was asked")
	}
}

// The summary prints with each listed document's state now.
func TestAClinicianPrintsTheSummaryWithEachDocumentsStateNow(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	path := "/folders/" + p.ID + "/summary/print"
	if rec := e.do(http.MethodGet, path, auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Fatalf("no summary: %d", rec.Code)
	}
	a := e.store.addDocument(p, me, "a.pdf")
	b := e.store.addDocument(p, me, "b.pdf")
	e.store.insights[a] = &db.Insight{DocumentID: a, Status: "verified"}
	html := "<!DOCTYPE html><body>\n<p>summary</p>"
	e.store.ff().summaries[p.ID] = &db.PatientSummary{HTML: &html}
	e.ai.respond = func(path string, raw []byte) (int, []byte) {
		if path == "/internal/print-view/summary" {
			return http.StatusOK, []byte(`{"html": "<p>printed summary</p>"}`)
		}
		return 0, nil
	}
	rec := e.do(http.MethodGet, path, auth, nil, "")
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "printed summary") {
		t.Fatalf("print: %d %s", rec.Code, rec.Body)
	}
	calls := e.ai.received()
	var sent struct {
		HTML     string            `json:"html"`
		Statuses map[string]string `json:"statuses"`
		Domain   string            `json:"domain"`
	}
	if err := json.Unmarshal(calls[len(calls)-1].Raw, &sent); err != nil {
		t.Fatal(err)
	}
	if sent.HTML != html || sent.Domain != "medical" || sent.Statuses[a] != "verified" || sent.Statuses[b] != "not_started" || len(sent.Statuses) != 2 {
		t.Errorf("sent = %+v", sent)
	}
	ev := e.store.audit[len(e.store.audit)-1]
	if ev.Action != actSummaryPrinted || deref(ev.TargetID) != p.ID {
		t.Errorf("audit = %+v", ev)
	}
}
