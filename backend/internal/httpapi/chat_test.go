package httpapi

import (
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"

	"backend/internal/db"
)

// The chat's routes (chat.go) against the fake store and the fake AI
// service: asking stores the question and hands its id to the AI service;
// polling returns the outcome once, with its chat_question audit row, and
// never without it; only the account that started a conversation reaches
// it; a deleted patient's routes answer 404.

func chatEnv(t *testing.T) (*testEnv, *db.Patient, string, string) {
	e := newTestEnv(t)
	userID, session := e.login("asker@hospital.test")
	p := e.store.addPatient("org-1", "SH-CHAT")
	return e, p, userID, session
}

func ask(t *testing.T, e *testEnv, p *db.Patient, session string, body map[string]any) chatAskResponse {
	t.Helper()
	rec := e.postJSON("/patients/"+p.ID+"/chat", session, body)
	if rec.Code != http.StatusAccepted {
		t.Fatalf("ask: %d %s", rec.Code, rec.Body.String())
	}
	return decodeJSON[chatAskResponse](t, rec)
}

func auditActions(e *testEnv) []string {
	e.store.mu.Lock()
	defer e.store.mu.Unlock()
	out := []string{}
	for _, ev := range e.store.audit {
		out = append(out, ev.Action)
	}
	return out
}

func countAction(e *testEnv, action string) int {
	n := 0
	for _, a := range auditActions(e) {
		if a == action {
			n++
		}
	}
	return n
}

func TestAskingStoresTheQuestionAndHandsItsIDToTheAIService(t *testing.T) {
	e, p, _, session := chatEnv(t)
	got := ask(t, e, p, session, map[string]any{"question": "What was the haemoglobin?"})
	calls := e.ai.received()
	if len(calls) != 1 || calls[0].Path != "/internal/chat" || calls[0].Body["turn_id"] != got.TurnID {
		t.Fatalf("AI calls = %+v", calls)
	}
	if calls[0].Token != testInternalToken {
		t.Error("the AI service was called without the internal token")
	}
	if strings.Contains(string(calls[0].Raw), "haemoglobin") {
		t.Error("the question went to the AI service in the request; it reads it from the database")
	}
	// Asking writes no audit row: the question's row comes with its outcome.
	if n := countAction(e, actChatQuestion); n != 0 {
		t.Errorf("chat_question rows at ask = %d", n)
	}
}

func TestAPollReturnsTheProgressThenTheOutcomeOnceWithItsAuditRow(t *testing.T) {
	e, p, _, session := chatEnv(t)
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	poll := "/chat/" + got.ConversationID + "/turns/" + got.TurnID

	rec := e.do(http.MethodGet, poll, session, nil, "")
	pending := decodeJSON[map[string]any](t, rec)
	if pending["status"] != "queued" || pending["answer"] != nil {
		t.Fatalf("pending poll = %v", pending)
	}
	if n := countAction(e, actChatQuestion); n != 0 {
		t.Errorf("a pending poll wrote %d chat_question rows", n)
	}

	answer := "Hb was 10.4 (document:x#p1:4)."
	e.store.answerChat(got.TurnID, "answered", &answer, []string{"doc-1"})
	rec = e.do(http.MethodGet, poll, session, nil, "")
	done := decodeJSON[map[string]any](t, rec)
	if done["status"] != "answered" || done["answer"] != answer {
		t.Fatalf("finished poll = %v", done)
	}
	if n := countAction(e, actChatQuestion); n != 1 {
		t.Fatalf("chat_question rows = %d, want 1", n)
	}
	ev := e.store.audit[len(e.store.audit)-1]
	if ev.PatientID == nil || *ev.PatientID != p.ID || ev.Details["outcome"] != "answered" {
		t.Errorf("chat_question = %+v", ev)
	}
	for k, v := range ev.Details {
		if s, ok := v.(string); ok && strings.Contains(s, "10.4") {
			t.Errorf("the audit row holds the answer in %s", k)
		}
	}

	// Reading it again is a read of the conversation, not a second question.
	e.do(http.MethodGet, poll, session, nil, "")
	if countAction(e, actChatQuestion) != 1 || countAction(e, actChatConversationRead) != 1 {
		t.Errorf("actions = %v", auditActions(e))
	}
}

func TestNoAnswerIsReturnedWhenItsAuditRowCannotBeWritten(t *testing.T) {
	e, p, _, session := chatEnv(t)
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	answer := "Hb was 10.4 (document:x#p1:4)."
	e.store.answerChat(got.TurnID, "answered", &answer, nil)
	e.store.failAudit = errors.New("audit down")
	rec := e.do(http.MethodGet, "/chat/"+got.ConversationID+"/turns/"+got.TurnID, session, nil, "")
	if rec.Code != http.StatusInternalServerError || strings.Contains(rec.Body.String(), "10.4") {
		t.Fatalf("poll with the audit failing = %d %s", rec.Code, rec.Body.String())
	}
	rec = e.do(http.MethodGet, "/chat/"+got.ConversationID, session, nil, "")
	if rec.Code != http.StatusInternalServerError || strings.Contains(rec.Body.String(), "10.4") {
		t.Fatalf("open with the audit failing = %d", rec.Code)
	}
}

func TestOpeningAConversationIsAuditedAndDeliversItsEndedQuestions(t *testing.T) {
	e, p, _, session := chatEnv(t)
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	e.store.answerChat(got.TurnID, "abstained", nil, nil)
	rec := e.do(http.MethodGet, "/chat/"+got.ConversationID, session, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("open: %d", rec.Code)
	}
	body := decodeJSON[map[string]any](t, rec)
	if turns := body["turns"].([]any); len(turns) != 1 {
		t.Fatalf("turns = %v", turns)
	}
	if countAction(e, actChatQuestion) != 1 || countAction(e, actChatConversationRead) != 1 {
		t.Errorf("actions = %v", auditActions(e))
	}
}

func TestAFollowUpContinuesTheConversationOnlyWhenTheLastQuestionEnded(t *testing.T) {
	e, p, _, session := chatEnv(t)
	first := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	body := map[string]any{"question": "And before?", "conversation_id": first.ConversationID}
	if rec := e.postJSON("/patients/"+p.ID+"/chat", session, body); rec.Code != http.StatusConflict {
		t.Fatalf("a second open question: %d", rec.Code)
	}
	e.store.answerChat(first.TurnID, "abstained", nil, nil)
	second := ask(t, e, p, session, body)
	if second.ConversationID != first.ConversationID || second.TurnID == first.TurnID {
		t.Errorf("follow-up = %+v", second)
	}
}

func TestAnotherAccountsConversationIsNotFound(t *testing.T) {
	e, p, _, session := chatEnv(t)
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	_, other := e.login("colleague@hospital.test")
	for _, r := range []struct{ method, path string }{
		{http.MethodGet, "/chat/" + got.ConversationID},
		{http.MethodGet, "/chat/" + got.ConversationID + "/turns/" + got.TurnID},
		{http.MethodPost, "/chat/" + got.ConversationID + "/turns/" + got.TurnID + "/cancel"},
		{http.MethodDelete, "/chat/" + got.ConversationID},
	} {
		if rec := e.do(r.method, r.path, other, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("%s %s by another account: %d", r.method, r.path, rec.Code)
		}
	}
	body := map[string]any{"question": "x", "conversation_id": got.ConversationID}
	if rec := e.postJSON("/patients/"+p.ID+"/chat", other, body); rec.Code != http.StatusNotFound {
		t.Errorf("continuing another account's conversation: %d", rec.Code)
	}
	list := decodeJSON[[]any](t, e.do(http.MethodGet, "/patients/"+p.ID+"/chat", other, nil, ""))
	if len(list) != 0 {
		t.Errorf("another account lists %d conversations", len(list))
	}
}

func TestAnotherOrganisationsOrADeletedPatientIsNotFound(t *testing.T) {
	e, p, userID, session := chatEnv(t)
	theirs := e.store.addPatient("org-2", "SH-THEIRS")
	if rec := e.postJSON("/patients/"+theirs.ID+"/chat", session, map[string]any{"question": "x"}); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation's patient: %d", rec.Code)
	}
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	e.store.deletedPatients[p.ID] = userID
	if rec := e.postJSON("/patients/"+p.ID+"/chat", session, map[string]any{"question": "x"}); rec.Code != http.StatusNotFound {
		t.Errorf("a deleted patient: %d", rec.Code)
	}
	if rec := e.do(http.MethodGet, "/chat/"+got.ConversationID, session, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("a deleted patient's conversation: %d", rec.Code)
	}
}

func TestADocumentOfAnotherPatientIsRefused(t *testing.T) {
	e, p, userID, session := chatEnv(t)
	other := e.store.addPatient("org-1", "SH-OTHER")
	doc := e.store.addDocument(other, userID, "/x/a.pdf")
	body := map[string]any{"question": "x", "document_id": doc}
	if rec := e.postJSON("/patients/"+p.ID+"/chat", session, body); rec.Code != http.StatusNotFound {
		t.Errorf("another patient's document: %d", rec.Code)
	}
	mine := e.store.addDocument(p, userID, "/x/b.pdf")
	got := ask(t, e, p, session, map[string]any{"question": "x", "document_id": mine})
	if got.TurnID == "" {
		t.Error("no question stored on the patient's own document page")
	}
}

func TestABadQuestionIsRefused(t *testing.T) {
	e, p, _, session := chatEnv(t)
	for _, q := range []string{"", "   ", strings.Repeat("x", maxChatQuestion+1)} {
		if rec := e.postJSON("/patients/"+p.ID+"/chat", session, map[string]any{"question": q}); rec.Code != http.StatusBadRequest {
			t.Errorf("question of %d chars: %d", len(q), rec.Code)
		}
	}
}

func TestAnUnreachableAIServiceEndsTheQuestionUnavailable(t *testing.T) {
	e, p, _, session := chatEnv(t)
	e.ai.srv.Close()
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	turn := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/chat/"+got.ConversationID+"/turns/"+got.TurnID, session, nil, ""))
	if turn["status"] != "unavailable" {
		t.Errorf("status = %v", turn["status"])
	}
}

func TestAStalledQuestionIsTimedOut(t *testing.T) {
	e, p, _, session := chatEnv(t)
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	e.advance(chatStalledAfter + time.Minute)
	turn := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/chat/"+got.ConversationID+"/turns/"+got.TurnID, session, nil, ""))
	if turn["status"] != "timed_out" {
		t.Errorf("status = %v", turn["status"])
	}
}

func TestCancelAndDelete(t *testing.T) {
	e, p, _, session := chatEnv(t)
	got := ask(t, e, p, session, map[string]any{"question": "Hb?"})
	rec := e.do(http.MethodPost, "/chat/"+got.ConversationID+"/turns/"+got.TurnID+"/cancel", session, nil, "")
	if decodeJSON[map[string]bool](t, rec)["cancelled"] != true {
		t.Fatalf("cancel: %s", rec.Body.String())
	}
	if rec := e.do(http.MethodDelete, "/chat/"+got.ConversationID, session, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete: %d", rec.Code)
	}
	if countAction(e, actChatDeleted) != 1 {
		t.Errorf("actions = %v", auditActions(e))
	}
	if rec := e.do(http.MethodGet, "/chat/"+got.ConversationID, session, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("a deleted conversation: %d", rec.Code)
	}
}

// A folder of invoices (a case of another domain pack) is asked about the
// same way, under /cases/{id}/chat: scoped to its organisation, its own
// documents only, and audited against the case with ids and counts, never
// a patient. See docs/adr/0018-domain-packs.md.
func TestAQuestionAboutACaseIsScopedAndAuditedAgainstTheCase(t *testing.T) {
	e := newTestEnv(t)
	userID, session := e.login("asker@hospital.test")
	rec := e.postJSON("/cases", session, map[string]any{"domain": "invoices", "name": "Office"})
	c := decodeJSON[db.Case](t, rec)
	path := "/cases/" + c.ID + "/chat"

	// A patient's document is not the case's.
	p := e.store.addPatient("org-1", "SH-NOT-THE-CASE")
	theirs := e.store.addDocument(p, userID, "/x/a.pdf")
	if rec := e.postJSON(path, session, map[string]any{"question": "x", "document_id": theirs}); rec.Code != http.StatusNotFound {
		t.Errorf("a patient's document on the case's chat: %d", rec.Code)
	}
	doc, _ := e.store.CreateDocument(t.Context(), "org-1", db.NewDocument{CaseID: c.ID, UploadedBy: userID,
		OriginalName: "inv.pdf", ContentType: "application/pdf", StoragePath: "/x/inv.pdf"}, nil)

	rec = e.postJSON(path, session, map[string]any{"question": "What do they total?", "document_id": doc.ID})
	if rec.Code != http.StatusAccepted {
		t.Fatalf("ask: %d %s", rec.Code, rec.Body.String())
	}
	got := decodeJSON[chatAskResponse](t, rec)
	if calls := e.ai.received(); len(calls) != 1 || calls[0].Body["turn_id"] != got.TurnID {
		t.Fatalf("AI calls = %+v", calls)
	}
	list := decodeJSON[[]map[string]any](t, e.do(http.MethodGet, path, session, nil, ""))
	if len(list) != 1 || list[0]["case_id"] != c.ID || list[0]["patient_id"] != nil {
		t.Fatalf("list = %v", list)
	}
	// The patient's chat doesn't list the case's conversation.
	if mine := decodeJSON[[]any](t, e.do(http.MethodGet, "/patients/"+p.ID+"/chat", session, nil, "")); len(mine) != 0 {
		t.Errorf("the patient lists %d conversations", len(mine))
	}

	answer := "They total 1180.00 (document:x#p1:9)."
	e.store.answerChat(got.TurnID, "answered", &answer, []string{doc.ID})
	done := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/chat/"+got.ConversationID+"/turns/"+got.TurnID, session, nil, ""))
	if done["answer"] != answer {
		t.Fatalf("poll = %v", done)
	}
	ev := e.store.audit[len(e.store.audit)-1]
	if ev.Action != actChatQuestion || ev.PatientID != nil || ev.TargetType == nil || *ev.TargetType != targetCase ||
		ev.TargetID == nil || *ev.TargetID != c.ID {
		t.Errorf("chat_question = %+v", ev)
	}

	// Another organisation's case, and a deleted case, are not found.
	elsewhere, _ := e.store.CreateCase(t.Context(), "org-2", "", "invoices", "Theirs", nil)
	if rec := e.postJSON("/cases/"+elsewhere.ID+"/chat", session, map[string]any{"question": "x"}); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation's case: %d", rec.Code)
	}
	e.store.deletedCases = map[string]string{c.ID: userID}
	if rec := e.do(http.MethodGet, "/chat/"+got.ConversationID, session, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("a deleted case's conversation: %d", rec.Code)
	}
}
