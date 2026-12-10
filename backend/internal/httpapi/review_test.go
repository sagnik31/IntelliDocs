package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"backend/internal/db"
)

var errTest = errors.New("test failure")

// recordTime is the updated_at addRecord gives a record.
var recordTime = time.Date(2026, 11, 12, 10, 0, 0, 0, time.UTC)

// reviewEnv is a clinician with one document of a patient in needs_review,
// its record stored, and a fake AI service that applies reviews by
// answering what the test sets.
type reviewEnv struct {
	*testEnv
	auth    string
	userID  string
	doc     string
	patient *db.Folder
	applied map[string]any // what the fake review-apply answers
}

func newReviewEnv(t *testing.T) *reviewEnv {
	t.Helper()
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	doc := e.store.addDocument(p, me, "a.pdf")
	addRecord(e.store, doc, testRecord)
	queued := recordTime
	e.store.insights[doc] = &db.Insight{DocumentID: doc, Status: "needs_review", UpdatedAt: &queued}
	// The patient's folder has a summary, so a review that changes what it
	// shows rebuilds it.
	e.store.ff().summaries[p.ID] = &db.PatientSummary{HTML: strPtr("<p>s</p>"), Status: strPtr("completed")}
	re := &reviewEnv{testEnv: e, auth: auth, userID: me, doc: doc, patient: p,
		applied: map[string]any{
			"record":   json.RawMessage(`{"schema_version": 1, "reviewed": true}`),
			"html":     "<p>reviewed</p>",
			"findings": []any{},
			"signals":  []string{"LC-10"},
			"original": "4",
			"flagged":  1,
		}}
	e.ai.respond = func(path string, _ []byte) (int, []byte) {
		if path != "/internal/review-apply" {
			return 0, nil
		}
		out, _ := json.Marshal(re.applied)
		return http.StatusOK, out
	}
	return re
}

func (re *reviewEnv) review(body map[string]any) *httptest.ResponseRecorder {
	if _, ok := body["record_updated_at"]; !ok {
		body["record_updated_at"] = recordTime
	}
	return re.postJSON("/documents/"+re.doc+"/review", re.auth, body)
}

func correction(field, value string) map[string]any {
	return map[string]any{"action": "correct", "item_id": "obs-2", "field": field, "value": value}
}

// The date the AI service computed from the reviewed view is stored with the
// review, for the documents list; Go never computes it.
func TestAReviewedDocumentDateIsStoredWithTheReview(t *testing.T) {
	re := newReviewEnv(t)
	re.applied["document_date"] = "2025-03-04"
	re.applied["document_date_reviewed"] = true

	rec := re.review(map[string]any{"action": "correct", "item_id": "document", "field": "report_date",
		"value": "04/03/2025"})
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	rv := re.store.reviews[len(re.store.reviews)-1]
	if !rv.DocumentDateReviewed || rv.DocumentDate == nil || *rv.DocumentDate != "2025-03-04" {
		t.Errorf("stored date = %v %v", rv.DocumentDateReviewed, rv.DocumentDate)
	}
}

func TestACorrectionIsAppliedByTheAIServiceAndStoredWithItsAuditRow(t *testing.T) {
	re := newReviewEnv(t)

	rec := re.review(correction("value_text", "5.2"))
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	resp := decodeJSON[reviewResponse](t, rec)
	if resp.Status != "needs_review" || resp.Flagged != 1 || !resp.RecordUpdatedAt.Equal(re.now()) {
		t.Errorf("response = %+v", resp)
	}

	// The AI service got the stored record and the clinician's name.
	var sent struct {
		Record json.RawMessage `json:"record"`
		Review map[string]any  `json:"review"`
	}
	calls := re.ai.work()
	if err := json.Unmarshal(calls[len(calls)-1].Raw, &sent); err != nil {
		t.Fatal(err)
	}
	// The correction may change a check across documents: re-checked.
	if got := re.ai.rechecks(); len(got) != 1 || got[0] != re.doc+" corrected" {
		t.Errorf("re-checks = %v", got)
	}
	if !strings.Contains(string(sent.Record), `"obs-2"`) || sent.Review["field"] != "value_text" ||
		sent.Review["value"] != "5.2" || sent.Review["reviewer"] == "" {
		t.Errorf("sent = %s / %v", sent.Record, sent.Review)
	}

	// Stored: the new record, the page, the trail row.
	if got := string(re.store.records[re.doc].Record); !strings.Contains(got, `"reviewed":true`) {
		t.Errorf("record = %s", got)
	}
	if re.store.insights[re.doc].HTMLInsights != "<p>reviewed</p>" {
		t.Error("the page was not stored")
	}
	if n := len(re.store.reviews); n != 1 {
		t.Fatalf("reviews = %d", n)
	}
	rv := re.store.reviews[0]
	if rv.ItemID != "obs-2" || *rv.Field != "value_text" || *rv.Corrected != "5.2" || *rv.Original != "4" ||
		rv.ReviewerID != re.userID || rv.Action != "correct" || len(rv.Signals) != 1 {
		t.Errorf("review row = %+v", rv)
	}
	if rv.DocumentDateReviewed || rv.DocumentDate != nil {
		t.Errorf("a value's review stored a reviewed date: %v %v", rv.DocumentDateReviewed, rv.DocumentDate)
	}

	// One audit row, with ids and names, never the values.
	ev := re.store.audit[len(re.store.audit)-1]
	if ev.Action != actFieldCorrected || deref(ev.FolderID) != re.patient.ID ||
		ev.Details["item_id"] != "obs-2" || ev.Details["field"] != "value_text" {
		t.Errorf("audit = %+v", ev)
	}
	raw, _ := json.Marshal(ev.Details)
	if strings.Contains(string(raw), "5.2") || strings.Contains(string(raw), `"4"`) {
		t.Errorf("audit details hold a value: %s", raw)
	}
}

func TestAConfirmationThatLeavesNothingFlaggedRebuildsTheSummaryAndAwaitsTheSignOff(t *testing.T) {
	re := newReviewEnv(t)
	re.applied["flagged"] = 0
	re.applied["original"] = nil

	rec := re.review(map[string]any{"action": "confirm", "item_id": "obs-2"})
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	if resp := decodeJSON[reviewResponse](t, rec); resp.Status != "needs_review" || resp.Flagged != 0 {
		t.Errorf("response = %+v", resp)
	}
	if re.store.insights[re.doc].Status != "needs_review" {
		t.Error("the review verified a document nobody signed off")
	}
	var rebuilt bool
	for _, c := range re.ai.received() {
		if c.Path == "/internal/generate-summary" && c.Body["owner_id"] == re.patient.ID {
			rebuilt = true
		}
	}
	if !rebuilt {
		t.Error("the folder summary was not rebuilt")
	}
	if got := re.ai.rechecks(); len(got) != 0 {
		t.Errorf("a confirmation asked for a re-check: %v", got)
	}
	if ev := re.store.audit[len(re.store.audit)-1]; ev.Action != actFieldConfirmed || ev.Details["flagged_left"] != 0 {
		t.Errorf("audit = %+v", ev)
	}
}

// A value the summary shows unmarked: the summary follows its correction.
func TestACorrectionOfADocumentPastReviewRebuildsTheSummary(t *testing.T) {
	for status, want := range map[string]bool{"verified": true, "checks_passed": true, "needs_review": false} {
		re := newReviewEnv(t)
		re.store.insights[re.doc].Status = status
		if rec := re.review(correction("value_text", "5.2")); rec.Code != http.StatusOK {
			t.Fatalf("%s: status = %d: %s", status, rec.Code, rec.Body)
		}
		rebuilt := false
		for _, c := range re.ai.received() {
			rebuilt = rebuilt || (c.Path == "/internal/generate-summary" && c.Body["owner_id"] == re.patient.ID)
		}
		if rebuilt != want {
			t.Errorf("%s: rebuilt = %v, want %v", status, rebuilt, want)
		}
	}
}

func TestACorrectionThatFailsACheckIsSavedOnlyOnceAcknowledged(t *testing.T) {
	re := newReviewEnv(t)
	re.applied["findings"] = []map[string]any{{"validator": "flag_agreement", "severity": "flag",
		"field": "flag_printed", "message": "flag 'H' is printed, but the value is normal"}}

	rec := re.review(correction("value_text", "3"))
	if rec.Code != http.StatusUnprocessableEntity || !strings.Contains(rec.Body.String(), "flag_agreement") {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	if len(re.store.reviews) != 0 || strings.Contains(string(re.store.records[re.doc].Record), "reviewed") {
		t.Fatal("saved before it was acknowledged")
	}

	body := correction("value_text", "3")
	body["accept_findings"] = true
	rec = re.review(body)
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	if rv := re.store.reviews[0]; len(rv.Findings) != 1 || rv.Findings[0] != "flag_agreement" {
		t.Errorf("findings = %v", rv.Findings)
	}
}

func TestAReviewWaitsLongerThanTheQueueCalls(t *testing.T) {
	re := newReviewEnv(t)
	// Scaled down: queue calls give up at 20 ms, a review at 2 s, and the
	// AI service takes 200 ms to apply the review.
	re.server.httpClient.Timeout = 20 * time.Millisecond
	re.server.reviewClient.Timeout = 2 * time.Second
	respond := re.ai.respond
	re.ai.respond = func(path string, body []byte) (int, []byte) {
		time.Sleep(200 * time.Millisecond)
		return respond(path, body)
	}
	if rec := re.review(correction("value_text", "5.2")); rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	if got := NewServer(re.store, Config{}).reviewClient.Timeout; got != DefaultReviewApplyTimeout {
		t.Errorf("default timeout = %v", got)
	}
}

func TestAReviewTheAIServiceCantApplyIsRefusedWithItsReason(t *testing.T) {
	re := newReviewEnv(t)
	re.ai.respond = func(string, []byte) (int, []byte) {
		return http.StatusUnprocessableEntity, []byte(`{"detail": "'citation' can't be corrected"}`)
	}
	rec := re.review(correction("citation", "x"))
	if rec.Code != http.StatusUnprocessableEntity || !strings.Contains(rec.Body.String(), "citation") {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	if len(re.store.reviews) != 0 {
		t.Error("saved")
	}
}

func TestAReviewOfAChangedRecordIsAConflict(t *testing.T) {
	re := newReviewEnv(t)
	body := correction("value_text", "5")
	body["record_updated_at"] = recordTime.Add(-time.Minute)
	if rec := re.review(body); rec.Code != http.StatusConflict {
		t.Fatalf("status = %d", rec.Code)
	}
	if n := len(re.ai.received()); n != 0 {
		t.Errorf("the AI service was asked %d times", n)
	}
}

func TestADocumentBeingProcessedCantBeReviewed(t *testing.T) {
	re := newReviewEnv(t)
	re.store.insights[re.doc].Status = "processing"
	if rec := re.review(correction("value_text", "5")); rec.Code != http.StatusConflict {
		t.Fatalf("status = %d", rec.Code)
	}
}

func TestAnotherOrganisationsDocumentCantBeReviewed(t *testing.T) {
	re := newReviewEnv(t)
	theirs := re.store.addDocument(re.store.addPatient("org-2", "OT-1"), re.userID, "b.pdf")
	addRecord(re.store, theirs, testRecord)
	re.store.insights[theirs] = &db.Insight{DocumentID: theirs, Status: "needs_review"}
	body := correction("value_text", "5")
	body["record_updated_at"] = recordTime
	if rec := re.postJSON("/documents/"+theirs+"/review", re.auth, body); rec.Code != http.StatusNotFound {
		t.Fatalf("status = %d", rec.Code)
	}
	if len(re.ai.received()) != 0 || len(re.store.reviews) != 0 {
		t.Error("reviewed another organisation's document")
	}
}

func TestAnAdminCantReview(t *testing.T) {
	re := newReviewEnv(t)
	_, admin := re.loginWith("admin@hospital.test", "admin")
	body := correction("value_text", "5")
	body["record_updated_at"] = recordTime
	if rec := re.postJSON("/documents/"+re.doc+"/review", admin, body); rec.Code != http.StatusForbidden {
		t.Fatalf("status = %d", rec.Code)
	}
	if rec := re.do(http.MethodGet, "/documents?attention=1", admin, nil, ""); rec.Code != http.StatusForbidden {
		t.Fatalf("queue status = %d", rec.Code)
	}
}

func TestAcknowledgedSignalsGoToTheAIServiceAndTheAuditRow(t *testing.T) {
	re := newReviewEnv(t)
	re.applied["signals"] = []string{"LC-13"}

	rec := re.review(map[string]any{"action": "confirm", "item_id": "document", "acknowledge": []string{"LC-13"}})
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	var sent struct {
		Review map[string]any `json:"review"`
	}
	calls := re.ai.received()
	if err := json.Unmarshal(calls[len(calls)-1].Raw, &sent); err != nil {
		t.Fatal(err)
	}
	if got, _ := json.Marshal(sent.Review["acknowledge"]); string(got) != `["LC-13"]` {
		t.Errorf("acknowledge sent = %s", got)
	}
	ev := re.store.audit[len(re.store.audit)-1]
	if got, _ := json.Marshal(ev.Details["acknowledged"]); string(got) != `["LC-13"]` {
		t.Errorf("audit details = %+v", ev.Details)
	}

	// Without any, the AI service is sent an empty list, never null.
	re = newReviewEnv(t)
	if rec := re.review(map[string]any{"action": "confirm", "item_id": "obs-2"}); rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	calls = re.ai.received()
	sent.Review = nil
	if err := json.Unmarshal(calls[len(calls)-1].Raw, &sent); err != nil {
		t.Fatal(err)
	}
	if got, _ := json.Marshal(sent.Review["acknowledge"]); string(got) != `[]` {
		t.Errorf("acknowledge sent = %s", got)
	}
}

func TestMalformedReviewsAreRefusedBeforeAnythingIsRead(t *testing.T) {
	cases := map[string]map[string]any{
		"unknown action":        {"action": "approve", "item_id": "obs-2"},
		"confirm with a value":  {"action": "confirm", "item_id": "obs-2", "value": "1"},
		"correct without field": {"action": "correct", "item_id": "obs-2", "value": "1"},
		"blank value":           correction("value_text", "  "),
		"bad item id":           {"action": "confirm", "item_id": "../x"},
		"long value":            correction("value_text", strings.Repeat("9", 501)),
		"bad signal id":         {"action": "confirm", "item_id": "document", "acknowledge": []string{"LC-1x"}},
		"too many signals": {"action": "confirm", "item_id": "document",
			"acknowledge": []string{"LC-01", "LC-02", "LC-03", "LC-04", "LC-05", "LC-06", "LC-07", "LC-08", "LC-09"}},
	}
	for name, body := range cases {
		t.Run(name, func(t *testing.T) {
			re := newReviewEnv(t)
			if rec := re.review(body); rec.Code != http.StatusBadRequest {
				t.Fatalf("status = %d: %s", rec.Code, rec.Body)
			}
			if len(re.ai.received()) != 0 {
				t.Error("the AI service was asked")
			}
		})
	}
}

func TestAnAuditFailureStoresNoReview(t *testing.T) {
	re := newReviewEnv(t)
	re.store.failAudit = errTest
	if rec := re.review(correction("value_text", "5")); rec.Code != http.StatusInternalServerError {
		t.Fatalf("status = %d", rec.Code)
	}
	if len(re.store.reviews) != 0 {
		t.Error("stored without its audit row")
	}
}

func TestTheDocumentsListFiltersWhatNeedsAttentionNewestFirst(t *testing.T) {
	re := newReviewEnv(t)
	older := re.store.addDocument(re.patient, re.userID, "older.pdf")
	at := recordTime.Add(-time.Hour)
	re.store.insights[older] = &db.Insight{DocumentID: older, Status: "needs_review", UpdatedAt: &at}
	re.store.flagged[older] = 3
	done := re.store.addDocument(re.patient, re.userID, "done.pdf")
	re.store.insights[done] = &db.Insight{DocumentID: done, Status: "verified"}
	theirs := re.store.addDocument(re.store.addPatient("org-2", "OT-1"), re.userID, "theirs.pdf")
	re.store.insights[theirs] = &db.Insight{DocumentID: theirs, Status: "needs_review"}
	passed := re.store.addDocument(re.patient, re.userID, "passed.pdf")
	re.store.insights[passed] = &db.Insight{DocumentID: passed, Status: "checks_passed"}
	failed := re.store.addDocument(re.patient, re.userID, "failed.pdf")
	later := recordTime.Add(time.Hour)
	re.store.insights[failed] = &db.Insight{DocumentID: failed, Status: "failed", UpdatedAt: &later}
	for i, id := range []string{older, re.doc, done, theirs, passed, failed} {
		re.store.documents[id].UploadedAt = recordTime.Add(time.Duration(i) * time.Minute)
	}
	list := func(query string) []db.DocumentEntry {
		t.Helper()
		rec := re.do(http.MethodGet, "/documents"+query, re.auth, nil, "")
		if rec.Code != http.StatusOK {
			t.Fatalf("%s: status = %d", query, rec.Code)
		}
		return decodeJSON[struct {
			Documents []db.DocumentEntry `json:"documents"`
		}](t, rec).Documents
	}

	// Needs attention: flagged and failed, never one that passed every check.
	got := list("?attention=1")
	if len(got) != 3 || got[0].DocumentID != failed || got[0].Status != "failed" ||
		got[1].DocumentID != re.doc || got[2].DocumentID != older || got[2].Flagged != 3 {
		t.Fatalf("attention = %+v", got)
	}
	ev := re.store.audit[len(re.store.audit)-1]
	if ev.Action != actAllDocumentsListed || ev.Details["documents"] != 3 || ev.Details["attention"] != true {
		t.Errorf("audit = %+v", ev)
	}
	// The documents are one patient's: their folder listed once, by id,
	// never by name.
	if ids, _ := ev.Details["folder_ids"].([]string); len(ids) != 1 || ids[0] != re.patient.ID {
		t.Errorf("folder_ids = %v", ev.Details["folder_ids"])
	}
	raw, _ := json.Marshal(ev.Details)
	if strings.Contains(string(raw), "SH-1") {
		t.Errorf("audit details hold the MRN: %s", raw)
	}

	// Every document of the organisation, and the other filters.
	if got = list(""); len(got) != 5 || got[0].DocumentID != failed || got[4].DocumentID != older {
		t.Fatalf("all = %+v", got)
	}
	if got = list("?status=checks_passed"); len(got) != 1 || got[0].DocumentID != passed {
		t.Errorf("status = %+v", got)
	}
	if got = list("?folder=" + re.patient.ID + "&status=verified"); len(got) != 1 || got[0].DocumentID != done {
		t.Errorf("folder and status = %+v", got)
	}
	for _, bad := range []string{"?status=done", "?folder=x", "?attention=yes", "?attention=1&audit=1"} {
		if rec := re.do(http.MethodGet, "/documents"+bad, re.auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("%s: status = %d", bad, rec.Code)
		}
	}
	// POST uploads to the organisation (domain_test.go).
	if rec := re.do(http.MethodPut, "/documents", re.auth, nil, ""); rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("PUT: status = %d", rec.Code)
	}
}

func TestTheDocumentsListFailsClosedWhenItCantBeAudited(t *testing.T) {
	re := newReviewEnv(t)
	re.store.failAudit = errTest
	if rec := re.do(http.MethodGet, "/documents?attention=1", re.auth, nil, ""); rec.Code != http.StatusInternalServerError {
		t.Fatalf("status = %d", rec.Code)
	}
}

// An invoice is reviewed through the same route: the AI service applies
// it with the record's pack, the audit row names its vendor's folder, and
// no patient summary is asked for. See docs/adr/0018-domain-packs.md.
func TestAnInvoiceIsReviewedThroughTheSameRoute(t *testing.T) {
	re := newReviewEnv(t)
	c, err := re.store.CreateFolder(context.Background(), re.patient.OrgID, "", db.NewFolder{
		Kind: db.FolderEntity, Domain: "finance", Name: "Sharma Traders", Key: "sharma traders"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	inv := &db.Document{ID: re.store.addDocument(c, re.userID, "/x")}
	re.store.documents[inv.ID].Domain = "finance"
	addRecord(re.store, inv.ID, `{"schema_version": 1, "domain": "finance"}`)
	queued := recordTime
	re.store.insights[inv.ID] = &db.Insight{DocumentID: inv.ID, Status: "needs_review", UpdatedAt: &queued}
	re.applied["flagged"] = 0
	re.applied["signals"] = []string{"LC-42"}
	re.doc = inv.ID

	rec := re.review(map[string]any{"action": "correct", "item_id": "totals", "field": "total", "value": "Rs. 10,470.00"})
	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	calls := re.ai.received()
	if !strings.Contains(string(calls[0].Raw), `"domain":"finance"`) {
		t.Errorf("the AI service didn't get the invoice's record: %s", calls[0].Raw)
	}
	for _, c := range calls {
		if c.Path == "/internal/generate-summary" && c.Body["domain"] == "medical" {
			t.Error("a patient summary was asked for after an invoice's review")
		}
	}
	ev := re.store.audit[len(re.store.audit)-1]
	if ev.Action != actFieldCorrected || deref(ev.FolderID) != c.ID ||
		ev.Details["item_id"] != "totals" {
		t.Errorf("audit = %+v", ev)
	}
	raw, _ := json.Marshal(ev.Details)
	if strings.Contains(string(raw), "10,470") {
		t.Errorf("audit details hold a value: %s", raw)
	}
}
