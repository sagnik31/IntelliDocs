package httpapi

import (
	"fmt"
	"net/http"
	"testing"

	"backend/internal/db"
)

// ----- The documents picked in the list, together (bulk.go) -----

func TestDeletePickedDocumentsDeletesEachAndSaysWhichWereGone(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	a := e.store.addDocument(p, me, "a.pdf")
	b := e.store.addDocument(p, me, "b.pdf")
	gone := e.store.addDocument(p, me, "c.pdf")
	if rec := e.do(http.MethodDelete, "/documents/"+gone, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("setup delete = %d", rec.Code)
	}
	them := e.store.addUserIn("org-2", "them@other.test", db.StatusActive)
	theirs := e.store.addDocument(e.store.addPatient("org-2", "SH-1"), them.ID, "d.pdf")
	never := "00000000-0000-0000-0000-000000000009"
	before := e.store.eventCount()

	rec := e.postJSON("/documents/delete", auth, map[string]any{"document_ids": []string{a, gone, b, theirs, never}})

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	got := decodeJSON[bulkResponse](t, rec)
	want := map[string]string{a: bulkDeleted, b: bulkDeleted, gone: bulkNotFound, theirs: bulkNotFound, never: bulkNotFound}
	if fmt.Sprint(got.Results) != fmt.Sprint(want) {
		t.Errorf("results = %v, want %v", got.Results, want)
	}
	if got.Counts[bulkDeleted] != 2 || got.Counts[bulkNotFound] != 3 {
		t.Errorf("counts = %v", got.Counts)
	}
	if e.store.deleted[a] != me || e.store.deleted[b] != me {
		t.Errorf("deleted = %v", e.store.deleted)
	}
	if _, ok := e.store.deleted[theirs]; ok {
		t.Error("another organisation's document was deleted")
	}
	// One audit row for each document deleted, ids only.
	events := e.store.newEvents(before)
	if len(events) != 2 {
		t.Fatalf("events = %+v, want one per deleted document", events)
	}
	for i, id := range []string{a, b} {
		if events[i].Action != actDocumentDeleted || deref(events[i].TargetID) != id {
			t.Errorf("event %d = %+v", i, events[i])
		}
	}
	assertNoClinicalContent(t, events)
	// Each deleted one is re-checked, as a single delete is.
	if got := e.ai.rechecks(); len(got) != 3 || got[1] != a+" deleted" || got[2] != b+" deleted" {
		t.Errorf("re-checks = %v", got)
	}
}

// Each folder that held a deleted document has its summary rebuilt once,
// after all the deletes; a folder whose summary was never asked for is
// left alone.
func TestDeletePickedDocumentsRebuildsEachFoldersSummaryOnce(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	ravi := e.store.addPatient("org-1", "SH-1")
	meera := e.store.addPatient("org-1", "SH-2")
	arjun := e.store.addPatient("org-1", "SH-3")
	ids := []string{
		e.store.addDocument(ravi, me, "a.pdf"),
		e.store.addDocument(ravi, me, "b.pdf"),
		e.store.addDocument(meera, me, "c.pdf"),
		e.store.addDocument(arjun, me, "d.pdf"),
	}
	e.store.ff().summaries[ravi.ID] = &db.Summary{Status: strPtr("completed")}
	e.store.ff().summaries[meera.ID] = &db.Summary{Status: strPtr("completed")}

	if rec := e.postJSON("/documents/delete", auth, map[string]any{"document_ids": ids}); rec.Code != http.StatusOK {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}

	var owners []string
	for _, c := range e.ai.work() {
		if c.Path != "/internal/generate-summary" {
			t.Errorf("unexpected AI call %s", c.Path)
		}
		owners = append(owners, c.Body["owner_id"])
	}
	if fmt.Sprint(owners) != fmt.Sprint([]string{ravi.ID, meera.ID}) {
		t.Errorf("summaries rebuilt for %v, want Ravi's then Meera's, once each", owners)
	}
}

func TestPickedDocumentsAreOneToTwoHundredDistinctIDs(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	doc := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), me, "a.pdf")
	tooMany := make([]string, maxPickedDocuments+1)
	for i := range tooMany {
		tooMany[i] = fmt.Sprintf("00000000-0000-0000-0000-%012d", i)
	}
	for name, body := range map[string]any{
		"none":        map[string]any{"document_ids": []string{}},
		"missing":     map[string]any{},
		"too many":    map[string]any{"document_ids": tooMany},
		"not a uuid":  map[string]any{"document_ids": []string{doc, "nope"}},
		"repeated":    map[string]any{"document_ids": []string{doc, doc}},
		"unknown key": map[string]any{"document_ids": []string{doc}, "all": true},
		"not a list":  map[string]any{"document_ids": doc},
	} {
		t.Run(name, func(t *testing.T) {
			if rec := e.postJSON("/documents/delete", auth, body); rec.Code != http.StatusBadRequest {
				t.Errorf("status = %d, want 400", rec.Code)
			}
		})
	}
	if _, ok := e.store.deleted[doc]; ok {
		t.Error("a refused request deleted a document")
	}
	// Exactly the cap is fine.
	if rec := e.postJSON("/documents/delete", auth, map[string]any{"document_ids": tooMany[:maxPickedDocuments]}); rec.Code != http.StatusOK {
		t.Errorf("200 ids = %d, want 200", rec.Code)
	}
}

func TestDeletePickedDocumentsIsPostOnlyAndNeedsTheDeletePermission(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	doc := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), me, "a.pdf")

	if rec := e.do(http.MethodGet, "/documents/delete", auth, nil, ""); rec.Code != http.StatusMethodNotAllowed {
		t.Errorf("GET = %d, want 405 (not read as a document id)", rec.Code)
	}
	_, admin := e.loginWith("admin@hospital.test", "admin")
	if rec := e.postJSON("/documents/delete", admin, map[string]any{"document_ids": []string{doc}}); rec.Code != http.StatusForbidden {
		t.Errorf("an admin's delete = %d, want 403", rec.Code)
	}
	if rec := e.postJSON("/documents/delete", "", map[string]any{"document_ids": []string{doc}}); rec.Code != http.StatusUnauthorized {
		t.Errorf("signed out = %d, want 401", rec.Code)
	}
	if _, ok := e.store.deleted[doc]; ok {
		t.Error("a refused request deleted a document")
	}
}
