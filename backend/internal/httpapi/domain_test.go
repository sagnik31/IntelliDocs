package httpapi

import (
	"bytes"
	"context"
	"encoding/json"
	"mime/multipart"
	"net/http"
	"testing"
	"time"

	"backend/internal/db"
)

// Uploading to the organisation, the documents list's new filters, the
// decision trail, and confirming or choosing a document's domain. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.

func uploadForm(t *testing.T, name string, content []byte, forFolder string) (*bytes.Buffer, string) {
	t.Helper()
	var buf bytes.Buffer
	w := multipart.NewWriter(&buf)
	if forFolder != "" {
		if err := w.WriteField("for_folder", forFolder); err != nil {
			t.Fatal(err)
		}
	}
	part, err := w.CreateFormFile("file", name)
	if err != nil {
		t.Fatal(err)
	}
	_, _ = part.Write(content)
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return &buf, w.FormDataContentType()
}

func (e *testEnv) patientFolder(orgID, name string) *db.Folder {
	e.t.Helper()
	fo, err := e.store.CreateFolder(context.Background(), orgID, "", db.NewFolder{
		Kind: db.FolderEntity, Domain: "medical", Name: name, Key: name,
	}, nil)
	if err != nil {
		e.t.Fatal(err)
	}
	return fo
}

func (e *testEnv) uploadToOrg(auth, forFolder string, content []byte) *db.Document {
	e.t.Helper()
	body, ct := uploadForm(e.t, "scan.pdf", content, forFolder)
	rec := e.do(http.MethodPost, "/documents", auth, body, ct)
	if rec.Code != http.StatusCreated {
		e.t.Fatalf("upload = %d: %s", rec.Code, rec.Body)
	}
	return ptr(decodeJSON[db.Document](e.t, rec))
}

func ptr[T any](v T) *T { return &v }

// anotherPDF is a PDF with other bytes (so not a copy of pdfBytes).
func anotherPDF(n byte) []byte { return append(append([]byte{}, pdfBytes...), ' ', '%', n) }

func TestAnUploadToTheOrganisationIsProcessedWithItsHintAndAudited(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	folder := e.patientFolder("org-1", "asha rao")
	before := e.store.eventCount()

	doc := e.uploadToOrg(auth, folder.ID, pdfBytes)

	if doc.OrgID != nil || doc.PatientID != "" || doc.CaseID != nil || deref(doc.HintFolderID) != folder.ID {
		t.Errorf("document = %+v", doc)
	}
	calls := e.ai.received()
	if len(calls) != 1 || calls[0].Path != "/internal/generate-insights" || calls[0].Body["document_id"] != doc.ID {
		t.Errorf("AI calls = %+v", calls)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actDocumentUploaded || events[0].Details["hint"] != true ||
		events[0].Details["copy_of"] != nil {
		t.Errorf("audit = %+v", events)
	}

	// The same file again is a copy of the first, in the organisation.
	before = e.store.eventCount()
	again := e.uploadToOrg(auth, "", pdfBytes)
	if deref(again.DuplicateOf) != doc.ID {
		t.Errorf("duplicate_of = %v", again.DuplicateOf)
	}
	events = e.store.newEvents(before)
	if events[0].Details["hint"] != false || events[0].Details["copy_of"] != doc.ID {
		t.Errorf("audit = %+v", events[0].Details)
	}
}

func TestAnUploadForAnotherOrganisationsOrANonPatientFolderIsRefused(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	theirs := e.patientFolder("org-2", "asha rao")
	vendor, _ := e.store.CreateFolder(context.Background(), "org-1", "", db.NewFolder{
		Kind: db.FolderEntity, Domain: "finance", Name: "Acme", Key: "acme",
	}, nil)
	for name, folder := range map[string]string{"another organisation's": theirs.ID,
		"a vendor folder": vendor.ID, "not an id": "x"} {
		body, ct := uploadForm(t, "scan.pdf", pdfBytes, folder)
		if rec := e.do(http.MethodPost, "/documents", auth, body, ct); rec.Code != http.StatusUnprocessableEntity {
			t.Errorf("%s: status = %d", name, rec.Code)
		}
	}
	if len(e.ai.received()) != 0 {
		t.Error("a refused upload was processed")
	}
	// A role without document.upload may not upload.
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	body, ct := uploadForm(t, "scan.pdf", pdfBytes, "")
	if rec := e.do(http.MethodPost, "/documents", admin, body, ct); rec.Code != http.StatusForbidden {
		t.Errorf("admin upload = %d", rec.Code)
	}
}

// routedBy stands in for the AI service's run: its routing decision, the
// stored domain, a record and an ended status.
func (e *testEnv) routedBy(docID, by, outcome, status string) {
	e.store.mu.Lock()
	defer e.store.mu.Unlock()
	e.store.addDecision(docID, db.Decision{Kind: "route", Outcome: outcome, DecidedBy: by})
	d := e.store.documents[docID]
	if outcome != "undecided" && outcome != "mixed" {
		d.Domain = outcome
	}
	now := time.Now()
	e.store.insights[docID] = &db.Insight{DocumentID: docID, Status: status, UpdatedAt: &now}
	e.store.records[docID] = &db.DocumentRecord{DocumentID: docID, Record: json.RawMessage(`{"domain":"finance"}`),
		UpdatedAt: now}
}

func TestTheDocumentsListFiltersByWhatAPersonMustDo(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	byModel := e.uploadToOrg(auth, "", pdfBytes)
	undecided := e.uploadToOrg(auth, "", anotherPDF('a'))
	byRule := e.uploadToOrg(auth, "", anotherPDF('b'))
	e.routedBy(byModel.ID, "model", "finance", "needs_review")
	e.routedBy(undecided.ID, "rule", "undecided", "needs_review")
	e.routedBy(byRule.ID, "rule", "medical", "checks_passed")

	list := func(q string) documentsPage {
		t.Helper()
		rec := e.do(http.MethodGet, "/documents"+q, auth, nil, "")
		if rec.Code != http.StatusOK {
			t.Fatalf("%s: %d %s", q, rec.Code, rec.Body)
		}
		return decodeJSON[documentsPage](t, rec)
	}
	page := list("")
	if page.Needs != (db.NeedsCounts{Confirm: 1, Choose: 1, Review: 2}) {
		t.Errorf("needs = %+v", page.Needs)
	}
	ids := func(p documentsPage) []string {
		out := []string{}
		for _, d := range p.Documents {
			out = append(out, d.DocumentID)
		}
		return out
	}
	if got := ids(list("?needs=confirm")); len(got) != 1 || got[0] != byModel.ID {
		t.Errorf("confirm = %v", got)
	}
	if got := ids(list("?needs=choose")); len(got) != 1 || got[0] != undecided.ID {
		t.Errorf("choose = %v", got)
	}
	if got := ids(list("?domain=medical")); len(got) != 1 || got[0] != byRule.ID {
		t.Errorf("medical = %v", got)
	}
	for _, d := range list("?needs=confirm").Documents {
		if deref(d.RouteDecidedBy) != "model" || deref(d.RouteOutcome) != "finance" {
			t.Errorf("entry = %+v", d)
		}
	}
	if got := ids(list("?q=SCAN")); len(got) != 3 {
		t.Errorf("q = %v", got)
	}
	if got := ids(list("?q=letter")); len(got) != 0 {
		t.Errorf("q = %v", got)
	}
	for _, bad := range []string{"?needs=everything", "?folder=x", "?domain=recipes"} {
		if rec := e.do(http.MethodGet, "/documents"+bad, auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("%s: status = %d", bad, rec.Code)
		}
	}
	// The audit row says a search was made, never what for.
	events := e.store.newEvents(0)
	last := events[len(events)-1]
	if last.Details["searched"] != true {
		t.Errorf("details = %+v", last.Details)
	}
	for _, v := range last.Details {
		if v == "letter" {
			t.Error("the search text reached the audit log")
		}
	}
}

func TestTheDecisionTrailIsReadForTheOrganisationAndAudited(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	doc := e.uploadToOrg(auth, "", pdfBytes)
	e.routedBy(doc.ID, "rule", "finance", "checks_passed")
	before := e.store.eventCount()

	rec := e.do(http.MethodGet, "/documents/"+doc.ID+"/decisions", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("decisions = %d", rec.Code)
	}
	got := decodeJSON[map[string][]db.Decision](t, rec)["decisions"]
	if len(got) != 1 || got[0].DecidedBy != "rule" || got[0].Outcome != "finance" {
		t.Errorf("trail = %+v", got)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actDecisionsRead || deref(events[0].TargetID) != doc.ID {
		t.Errorf("audit = %+v", events)
	}
	e.store.addUserIn("org-2", "them@other.test", db.StatusActive)
	theirs := e.loginAs("them@other.test", testPassword)
	if rec := e.do(http.MethodGet, "/documents/"+doc.ID+"/decisions", theirs, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation = %d", rec.Code)
	}
}

func resolveReply(endState string) func(string, []byte) (int, []byte) {
	return func(path string, raw []byte) (int, []byte) {
		if path != "/internal/resolve" {
			return 0, nil
		}
		var in map[string]any
		_ = json.Unmarshal(raw, &in)
		if in["signal_id"] != "LC-30" {
			return http.StatusUnprocessableEntity, []byte(`{"detail":"the record carries no such signal"}`)
		}
		out, _ := json.Marshal(map[string]any{"record": map[string]any{"domain": "finance", "resolved": in["decision_id"]},
			"end_state": endState, "html": "<p>confirmed</p>"})
		return http.StatusOK, out
	}
}

func TestConfirmingTheModelsDomainResolvesItInOneWrite(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	doc := e.uploadToOrg(auth, "", pdfBytes)
	e.routedBy(doc.ID, "model", "finance", "needs_review")
	e.ai.respond = resolveReply("checks_passed")
	before := e.store.eventCount()

	rec := e.postJSON("/documents/"+doc.ID+"/domain", auth, map[string]any{"action": "confirm"})
	if rec.Code != http.StatusOK {
		t.Fatalf("confirm = %d: %s", rec.Code, rec.Body)
	}
	out := decodeJSON[map[string]any](t, rec)
	if out["status"] != "checks_passed" {
		t.Errorf("response = %+v", out)
	}
	e.store.mu.Lock()
	trail := e.store.ff().decisions[doc.ID]
	status, html := e.store.insights[doc.ID].Status, e.store.insights[doc.ID].HTMLInsights
	record := string(e.store.records[doc.ID].Record)
	e.store.mu.Unlock()
	last := trail[len(trail)-1]
	if len(trail) != 2 || last.DecidedBy != "user" || last.Outcome != "finance" ||
		deref(last.Supersedes) != trail[0].ID || last.ID != out["decision_id"] {
		t.Errorf("trail = %+v", trail)
	}
	// The AI service was given the id the decision was stored with.
	if !bytes.Contains([]byte(record), []byte(last.ID)) || status != "checks_passed" || html != "<p>confirmed</p>" {
		t.Errorf("stored = %s %s %s", record, status, html)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actDomainConfirmed || events[0].Details["decision_id"] != last.ID {
		t.Errorf("audit = %+v", events)
	}

	// Confirmed once: the latest decision is a person's now.
	if rec := e.postJSON("/documents/"+doc.ID+"/domain", auth, map[string]any{"action": "confirm"}); rec.Code != http.StatusConflict {
		t.Errorf("confirm again = %d", rec.Code)
	}
}

func TestOnlyAModelsDomainOfAProcessedDocumentOfNoCaseCanBeConfirmed(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = resolveReply("checks_passed")

	byRule := e.uploadToOrg(auth, "", pdfBytes)
	e.routedBy(byRule.ID, "rule", "finance", "checks_passed")
	processing := e.uploadToOrg(auth, "", anotherPDF('a'))
	e.routedBy(processing.ID, "model", "finance", "processing")
	patients := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), "", "/x")

	for name, id := range map[string]string{"by rule": byRule.ID, "processing": processing.ID, "a patient's": patients} {
		if rec := e.postJSON("/documents/"+id+"/domain", auth, map[string]any{"action": "confirm"}); rec.Code != http.StatusConflict {
			t.Errorf("%s: status = %d", name, rec.Code)
		}
	}
	for _, bad := range []map[string]any{{"action": "confirm", "domain": "finance"}, {"action": "choose", "domain": "recipes"},
		{"action": "move"}} {
		if rec := e.postJSON("/documents/"+byRule.ID+"/domain", auth, bad); rec.Code != http.StatusBadRequest {
			t.Errorf("%v: status = %d", bad, rec.Code)
		}
	}
	// Reading documents isn't enough: confirming is a review.
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	if rec := e.postJSON("/documents/"+byRule.ID+"/domain", admin, map[string]any{"action": "confirm"}); rec.Code != http.StatusForbidden {
		t.Errorf("admin = %d", rec.Code)
	}
}

func TestChoosingADomainClearsTheFolderAuditsAndRunsTheDocumentAgain(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	doc := e.uploadToOrg(auth, "", pdfBytes)
	e.routedBy(doc.ID, "rule", "undecided", "needs_review")
	folder := e.patientFolder("org-1", "asha rao")
	e.store.mu.Lock()
	e.store.documents[doc.ID].FolderID = &folder.ID
	e.store.mu.Unlock()
	before, calls := e.store.eventCount(), len(e.ai.received())

	rec := e.postJSON("/documents/"+doc.ID+"/domain", auth, map[string]any{"action": "choose", "domain": "finance"})
	if rec.Code != http.StatusOK {
		t.Fatalf("choose = %d: %s", rec.Code, rec.Body)
	}
	e.store.mu.Lock()
	d := *e.store.documents[doc.ID]
	trail := e.store.ff().decisions[doc.ID]
	e.store.mu.Unlock()
	if d.Domain != "finance" || d.FolderID != nil || d.Placed {
		t.Errorf("document = %+v", d)
	}
	if last := trail[len(trail)-1]; last.DecidedBy != "user" || last.Outcome != "finance" || deref(last.Supersedes) != trail[0].ID {
		t.Errorf("trail = %+v", trail)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actDomainChanged || events[0].Details["from"] != "undecided" ||
		events[0].Details["to"] != "finance" {
		t.Errorf("audit = %+v", events)
	}
	got := e.ai.received()[calls:]
	if len(got) != 1 || got[0].Path != "/internal/reprocess-document" || got[0].Body["document_id"] != doc.ID {
		t.Errorf("AI calls = %+v", got)
	}

	// Not while it runs again.
	e.store.mu.Lock()
	e.store.insights[doc.ID].Status = "processing"
	e.store.mu.Unlock()
	if rec := e.postJSON("/documents/"+doc.ID+"/domain", auth, map[string]any{"action": "choose", "domain": "other"}); rec.Code != http.StatusConflict {
		t.Errorf("while processing = %d", rec.Code)
	}
}
