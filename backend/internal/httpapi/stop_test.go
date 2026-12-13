package httpapi

import (
	"encoding/json"
	"net/http"
	"testing"

	"backend/internal/db"
)

// ----- Stopping a document's processing: POST /documents/{id}/stop -----

func TestStopAsksTheAIServiceAndAuditsIt(t *testing.T) {
	for _, outcome := range []string{stopStopped, stopStopping, stopNotRunning} {
		t.Run(outcome, func(t *testing.T) {
			e := newTestEnv(t)
			me, auth := e.login("me@hospital.test")
			doc := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), me, "a.pdf")
			e.ai.stopOutcome = map[string]string{doc: outcome}
			before := e.store.eventCount()

			rec := e.do(http.MethodPost, "/documents/"+doc+"/stop", auth, nil, "")

			if rec.Code != http.StatusAccepted {
				t.Fatalf("status = %d, want 202: %s", rec.Code, rec.Body)
			}
			got := decodeJSON[map[string]string](t, rec)
			if got["result"] != outcome || got["document_id"] != doc {
				t.Errorf("body = %+v", got)
			}
			calls := e.ai.received()
			if len(calls) != 1 || calls[0].Path != "/internal/stop-document" || calls[0].Token != testInternalToken {
				t.Fatalf("AI calls = %+v", calls)
			}
			var sent struct {
				IDs []string `json:"document_ids"`
			}
			if err := json.Unmarshal(calls[0].Raw, &sent); err != nil || len(sent.IDs) != 1 || sent.IDs[0] != doc {
				t.Errorf("sent = %s", calls[0].Raw)
			}
			events := e.store.newEvents(before)
			if len(events) != 1 || events[0].Action != actDocumentStopped || deref(events[0].TargetID) != doc ||
				events[0].Outcome != db.OutcomeSuccess {
				t.Errorf("events = %+v", events)
			}
			assertNoClinicalContent(t, events)
		})
	}
}

// A document deleted after the API loaded it: the AI service finds none.
func TestStopOfADocumentDeletedMeanwhileIsNotFound(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	doc := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), me, "a.pdf")
	e.ai.stopOutcome = map[string]string{doc: stopNoDocument}

	rec := e.do(http.MethodPost, "/documents/"+doc+"/stop", auth, nil, "")

	if rec.Code != http.StatusNotFound {
		t.Errorf("status = %d, want 404", rec.Code)
	}
}

func TestStopReportsAnUnavailableAIService(t *testing.T) {
	for name, breakAI := range map[string]func(*fakeAI){
		"error status": func(ai *fakeAI) { ai.status = http.StatusInternalServerError },
		"unreachable":  func(ai *fakeAI) { ai.srv.Close() },
	} {
		t.Run(name, func(t *testing.T) {
			e := newTestEnv(t)
			me, auth := e.login("me@hospital.test")
			doc := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), me, "a.pdf")
			breakAI(e.ai)

			rec := e.do(http.MethodPost, "/documents/"+doc+"/stop", auth, nil, "")

			if rec.Code != http.StatusBadGateway {
				t.Errorf("status = %d, want 502", rec.Code)
			}
		})
	}
}

func TestStopIsPostOnlyAndNeedsTheReprocessPermission(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	doc := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), me, "a.pdf")

	if rec := e.do(http.MethodGet, "/documents/"+doc+"/stop", auth, nil, ""); rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("GET = %d, want 405", rec.Code)
	}
	_, admin := e.loginWith("admin@hospital.test", "admin")
	if rec := e.do(http.MethodPost, "/documents/"+doc+"/stop", admin, nil, ""); rec.Code != http.StatusForbidden {
		t.Errorf("an admin's stop = %d, want 403", rec.Code)
	}
	if len(e.ai.received()) != 0 {
		t.Error("a refused stop reached the AI service")
	}
}

// Another organisation's document is not found, and nothing reaches the AI
// service.
func TestStopOfAnotherOrganisationsDocumentIsNotFound(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	them := e.store.addUserIn("org-2", "them@other.test", db.StatusActive)
	theirs := e.store.addDocument(e.store.addPatient("org-2", "SH-1"), them.ID, "b.pdf")

	rec := e.do(http.MethodPost, "/documents/"+theirs+"/stop", auth, nil, "")

	if rec.Code != http.StatusNotFound {
		t.Errorf("status = %d, want 404", rec.Code)
	}
	if len(e.ai.received()) != 0 {
		t.Error("a stop was sent for another organisation's document")
	}
}

// A stopped document is a status of its own: the list filters by it, and
// it never needs attention.
func TestTheListFiltersByStopped(t *testing.T) {
	if !documentStatuses["stopped"] {
		t.Error("the documents list doesn't filter by stopped")
	}
}
