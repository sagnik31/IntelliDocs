package httpapi

import (
	"net/http"
	"testing"

	"backend/internal/db"
)

// Questions over a folder (/folders/{id}/chats) and over picked documents
// (/chats): scoped to the caller's organisation, the picked documents all
// its own, audited against the folder or the conversation with ids and
// counts only, and continued through the /chat/{id} routes as any other.

func TestAQuestionAboutAFolderIsScopedAndAuditedAgainstTheFolder(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("asker@hospital.test")
	folder := e.patientFolder("org-1", "asha rao")
	path := "/folders/" + folder.ID + "/chats"
	doc := e.uploadToOrg(auth, "", pdfBytes)

	rec := e.postJSON(path, auth, map[string]any{"question": "What was the Hb?", "document_id": doc.ID})
	if rec.Code != http.StatusAccepted {
		t.Fatalf("ask: %d %s", rec.Code, rec.Body.String())
	}
	got := decodeJSON[chatAskResponse](t, rec)
	list := decodeJSON[[]map[string]any](t, e.do(http.MethodGet, path, auth, nil, ""))
	if len(list) != 1 || list[0]["folder_id"] != folder.ID || list[0]["patient_id"] != nil {
		t.Fatalf("list = %v", list)
	}
	follow := e.postJSON(path, auth, map[string]any{"question": "x", "conversation_id": got.ConversationID})
	if follow.Code != http.StatusConflict { // the first is still open
		t.Errorf("follow-up while open: %d", follow.Code)
	}

	answer := "Asha Rao's Hb was 10.4 (document:x#p1:4)."
	e.store.answerChat(got.TurnID, "answered", &answer, []string{doc.ID})
	before := e.store.eventCount()
	done := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/chat/"+got.ConversationID+"/turns/"+got.TurnID, auth, nil, ""))
	if done["answer"] != answer {
		t.Fatalf("poll = %v", done)
	}
	ev := e.store.newEvents(before)[0]
	if ev.Action != actChatQuestion || ev.TargetType == nil || *ev.TargetType != targetFolder ||
		*ev.TargetID != folder.ID || ev.FolderID == nil || *ev.FolderID != folder.ID {
		t.Errorf("chat_question = %+v", ev)
	}
	e.noNames(before, "asha", "Hb")

	theirs := e.patientFolder("org-2", "kabir sethi")
	if rec := e.postJSON("/folders/"+theirs.ID+"/chats", auth, map[string]any{"question": "x"}); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation's folder: %d", rec.Code)
	}
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	if rec := e.postJSON(path, admin, map[string]any{"question": "x"}); rec.Code != http.StatusForbidden {
		t.Errorf("without document.read: %d", rec.Code)
	}
	if rec := e.postJSON(path, auth, map[string]any{"question": "x", "document_ids": []string{doc.ID}}); rec.Code != http.StatusBadRequest {
		t.Errorf("a folder's question with picked documents: %d", rec.Code)
	}
}

func TestAQuestionAboutPickedDocumentsStartsASelection(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("asker@hospital.test")
	a := e.uploadToOrg(auth, "", pdfBytes)
	b := e.uploadToOrg(auth, "", anotherPDF(1))

	rec := e.postJSON("/chats", auth, map[string]any{"question": "Compare them", "document_ids": []string{a.ID, b.ID}})
	if rec.Code != http.StatusAccepted {
		t.Fatalf("ask: %d %s", rec.Code, rec.Body.String())
	}
	got := decodeJSON[chatAskResponse](t, rec)
	if calls := e.ai.received(); len(calls) != 3 || calls[2].Body["turn_id"] != got.TurnID {
		t.Fatalf("AI calls = %+v", calls)
	}
	conv := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/chat/"+got.ConversationID, auth, nil, ""))
	if ids, _ := conv["document_ids"].([]any); len(ids) != 2 {
		t.Fatalf("conversation = %v", conv)
	}
	ev := e.store.audit[len(e.store.audit)-1]
	if ev.Action != actChatConversationRead || *ev.TargetType != targetChat || ev.Details["documents"] != 2 {
		t.Errorf("chat_conversation_read = %+v", ev)
	}
	// The next question continues it, with no documents picked again.
	e.store.answerChat(got.TurnID, "abstained", nil, nil)
	next := e.postJSON("/chats", auth, map[string]any{"question": "And the dates?", "conversation_id": got.ConversationID})
	if next.Code != http.StatusAccepted {
		t.Errorf("follow-up: %d %s", next.Code, next.Body)
	}
	_, other := e.login("colleague@hospital.test")
	if rec := e.postJSON("/chats", other, map[string]any{"question": "x", "conversation_id": got.ConversationID}); rec.Code != http.StatusNotFound {
		t.Errorf("another account's selection: %d", rec.Code)
	}
}

func TestASelectionPicksOneToManyOfTheOrganisationsDocuments(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("asker@hospital.test")
	a := e.uploadToOrg(auth, "", pdfBytes)
	e.store.addUserIn("org-2", "them@elsewhere.test", db.StatusActive)
	theirs := e.loginAs("them@elsewhere.test", testPassword)
	b := e.uploadToOrg(theirs, "", anotherPDF(2))
	for _, c := range []struct {
		name string
		body map[string]any
		code int
	}{
		{"none", map[string]any{"question": "x", "document_ids": []string{}}, http.StatusBadRequest},
		{"twice", map[string]any{"question": "x", "document_ids": []string{a.ID, a.ID}}, http.StatusBadRequest},
		{"not an id", map[string]any{"question": "x", "document_ids": []string{"nope"}}, http.StatusBadRequest},
		{"another organisation's", map[string]any{"question": "x", "document_ids": []string{a.ID, b.ID}}, http.StatusNotFound},
		{"on a page", map[string]any{"question": "x", "document_ids": []string{a.ID}, "document_id": a.ID}, http.StatusBadRequest},
	} {
		if rec := e.postJSON("/chats", auth, c.body); rec.Code != c.code {
			t.Errorf("%s: %d, want %d", c.name, rec.Code, c.code)
		}
	}
}

// A document's page names the folder it is filed in and its custom labels.
func TestADocumentNamesItsFolderAndLabels(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("asker@hospital.test")
	e.ai.respond = folderAI
	folder := e.patientFolder("org-1", "asha rao")
	doc := e.uploadToOrg(auth, folder.ID, pdfBytes)
	label := e.folderVia(auth, map[string]any{"name": "Tax 2026"})
	if rec := e.postJSON("/folders/"+label.ID+"/documents", auth, map[string]any{"document_ids": []string{doc.ID}}); rec.Code >= 300 {
		t.Fatalf("label: %d %s", rec.Code, rec.Body)
	}
	got := decodeJSON[map[string]any](t, e.do(http.MethodGet, "/documents/"+doc.ID, auth, nil, ""))
	labels, _ := got["labels"].([]any)
	if len(labels) != 1 || labels[0].(map[string]any)["name"] != "Tax 2026" {
		t.Errorf("labels = %v", got["labels"])
	}
	if got["original_name"] == nil {
		t.Errorf("the document's own fields are gone: %v", got)
	}
}
