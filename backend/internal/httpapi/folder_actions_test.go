package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
	"testing"

	"backend/internal/db"
)

// A person's folder actions through the API. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.

// folderAI answers the AI service's match-key (lower case, "" for "Pvt
// Ltd") and resolve (LC-32 only) for these tests.
func folderAI(path string, raw []byte) (int, []byte) {
	var in map[string]any
	_ = json.Unmarshal(raw, &in)
	switch path {
	case "/internal/match-key":
		name, _ := in["name"].(string)
		var key any = strings.ToLower(name)
		if name == "Pvt Ltd" {
			key = nil
		}
		out, _ := json.Marshal(map[string]any{"key": key})
		return http.StatusOK, out
	case "/internal/resolve":
		if in["signal_id"] != "LC-32" {
			return http.StatusUnprocessableEntity, []byte(`{"detail":"no such signal"}`)
		}
		out, _ := json.Marshal(map[string]any{"record": map[string]any{"resolved": in["decision_id"]},
			"end_state": "checks_passed", "html": "<p>placed</p>"})
		return http.StatusOK, out
	}
	return 0, nil
}

func (e *testEnv) folderVia(auth string, body map[string]any) db.Folder {
	e.t.Helper()
	rec := e.postJSON("/folders", auth, body)
	if rec.Code != http.StatusCreated {
		e.t.Fatalf("create %v = %d: %s", body, rec.Code, rec.Body)
	}
	return decodeJSON[db.Folder](e.t, rec)
}

// noNames fails if an audit row written since before carries any of the
// names: audit details hold ids and counts only.
func (e *testEnv) noNames(before int, names ...string) {
	e.t.Helper()
	for _, ev := range e.store.newEvents(before) {
		raw, _ := json.Marshal(ev.Details)
		for _, n := range names {
			if strings.Contains(strings.ToLower(string(raw)), strings.ToLower(n)) {
				e.t.Errorf("%s's audit details carry a name: %s", ev.Action, raw)
			}
		}
	}
}

func lastAction(e *testEnv, before int) string {
	events := e.store.newEvents(before)
	if len(events) == 0 {
		return ""
	}
	return events[len(events)-1].Action
}

func TestFoldersAreCreatedWithTheirFilingNameAndAudited(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	before := e.store.eventCount()

	label := e.folderVia(auth, map[string]any{"name": "  Tax   2026 "})
	if label.Kind != db.FolderCustom || label.Name != "Tax 2026" || label.Domain != nil {
		t.Errorf("custom folder = %+v", label)
	}
	vendor := e.folderVia(auth, map[string]any{"domain": "finance", "name": "Lotus Print", "details": map[string]any{"gstin": "29abcde1234f1z5"}})
	if vendor.Kind != db.FolderEntity || deref(vendor.GSTIN) != "29ABCDE1234F1Z5" {
		t.Errorf("vendor folder = %+v", vendor)
	}
	rec := e.do(http.MethodGet, "/folders/"+vendor.ID, auth, nil, "")
	view := decodeJSON[folderView](t, rec)
	if rec.Code != http.StatusOK || len(view.Names) != 1 || view.Names[0].Key != "lotus print" {
		t.Errorf("view = %d %+v", rec.Code, view.Names)
	}
	e.noNames(before, "Tax 2026", "Lotus Print", "29ABCDE")
	actions := []string{}
	for _, ev := range e.store.newEvents(before) {
		actions = append(actions, ev.Action)
	}
	if strings.Join(actions, ",") != "folder_created,folder_created,folder_viewed" {
		t.Errorf("audit = %v", actions)
	}

	// The same filing name again: refused, naming the folder that has it.
	rec = e.postJSON("/folders", auth, map[string]any{"domain": "finance", "name": "LOTUS PRINT"})
	if rec.Code != http.StatusConflict || decodeJSON[map[string]any](t, rec)["folder_id"] != vendor.ID {
		t.Errorf("taken = %d %s", rec.Code, rec.Body)
	}
	for name, body := range map[string]map[string]any{
		"no name":          {"name": " "},
		"unknown domain":   {"domain": "recipes", "name": "x"},
		"custom details":   {"name": "x", "details": map[string]any{"mrn": "1"}},
		"gstin on patient": {"domain": "medical", "name": "Asha", "details": map[string]any{"gstin": "29ABCDE1234F1Z5"}},
		"age and birth":    {"domain": "medical", "name": "Asha", "details": map[string]any{"age_years": 3, "date_of_birth": "2020-01-01"}},
		"bad gstin":        {"domain": "finance", "name": "Acme", "details": map[string]any{"gstin": "12"}},
		"unknown field":    {"name": "x", "colour": "red"},
	} {
		if rec := e.postJSON("/folders", auth, body); rec.Code != http.StatusBadRequest {
			t.Errorf("%s = %d", name, rec.Code)
		}
	}
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	if rec := e.postJSON("/folders", admin, map[string]any{"name": "x"}); rec.Code != http.StatusForbidden {
		t.Errorf("admin = %d", rec.Code)
	}
	e.store.addUserIn("org-2", "them@other.test", db.StatusActive)
	theirs := e.loginAs("them@other.test", testPassword)
	if rec := e.do(http.MethodGet, "/folders/"+vendor.ID, theirs, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation's folder = %d", rec.Code)
	}
}

func TestRenamingDetailsAndNamesFollowTheFoldersKind(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	patient := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Arjun"})
	label := e.folderVia(auth, map[string]any{"name": "Tax"})
	other := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Ravi"})
	sys, _ := e.store.CreateFolder(context.Background(), "org-1", "", db.NewFolder{Kind: db.FolderSystem, Key: db.SystemUnassigned, Name: "Unassigned"}, nil)
	before := e.store.eventCount()

	rec := e.sendJSON(http.MethodPatch, "/folders/"+patient.ID, auth, map[string]any{"name": "Arjun Menon"})
	if rec.Code != http.StatusOK || decodeJSON[db.Folder](t, rec).Name != "Arjun Menon" || lastAction(e, before) != actFolderRenamed {
		t.Errorf("rename = %d %s", rec.Code, rec.Body)
	}
	rec = e.sendJSON(http.MethodPatch, "/folders/"+patient.ID, auth, map[string]any{"details": map[string]any{"mrn": " KCL-1 ", "sex": "M", "age_years": 40}})
	got := decodeJSON[db.Folder](t, rec)
	if rec.Code != http.StatusOK || deref(got.MRN) != "KCL-1" || deref(got.Sex) != "M" || lastAction(e, before) != actFolderDetailsChanged {
		t.Errorf("details = %d %s", rec.Code, rec.Body)
	}
	for name, c := range map[string]struct {
		path string
		body map[string]any
		code int
	}{
		"system rename":  {sys.ID, map[string]any{"name": "Mine"}, http.StatusConflict},
		"custom details": {label.ID, map[string]any{"details": map[string]any{}}, http.StatusConflict},
		"both":           {patient.ID, map[string]any{"name": "a", "details": map[string]any{}}, http.StatusBadRequest},
		"neither":        {patient.ID, map[string]any{}, http.StatusBadRequest},
		"bad sex":        {patient.ID, map[string]any{"details": map[string]any{"sex": "X"}}, http.StatusBadRequest},
	} {
		if rec := e.sendJSON(http.MethodPatch, "/folders/"+c.path, auth, c.body); rec.Code != c.code {
			t.Errorf("%s = %d, want %d", name, rec.Code, c.code)
		}
	}

	// Names: added by the pack's key, refused when it can't file or files elsewhere.
	rec = e.postJSON("/folders/"+patient.ID+"/names", auth, map[string]any{"name": "Arjun Menon"})
	if rec.Code != http.StatusCreated || lastAction(e, before) != actFolderNameAdded {
		t.Errorf("add name = %d %s", rec.Code, rec.Body)
	}
	for name, c := range map[string]struct {
		folder, value string
		code          int
	}{
		"no words of a name": {patient.ID, "Pvt Ltd", http.StatusBadRequest},
		"already its own":    {patient.ID, "arjun menon", http.StatusConflict},
		"files elsewhere":    {patient.ID, "Ravi", http.StatusConflict},
		"a custom folder":    {label.ID, "Tax", http.StatusConflict},
	} {
		if rec := e.postJSON("/folders/"+c.folder+"/names", auth, map[string]any{"name": c.value}); rec.Code != c.code {
			t.Errorf("%s = %d, want %d: %s", name, rec.Code, c.code, rec.Body)
		}
	}
	rec = e.do(http.MethodDelete, "/folders/"+patient.ID+"/names/arjun%20menon", auth, nil, "")
	if rec.Code != http.StatusNoContent || lastAction(e, before) != actFolderNameRemoved {
		t.Errorf("remove name = %d %s", rec.Code, rec.Body)
	}
	if rec := e.do(http.MethodDelete, "/folders/"+patient.ID+"/names/nobody", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("remove a missing name = %d", rec.Code)
	}
	_ = other
	e.noNames(before, "Arjun", "KCL-1", "Ravi")
}

func TestAMoveOutOfUnassignedResolvesWhatSentItThere(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	patient := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Arjun"})
	vendor := e.folderVia(auth, map[string]any{"domain": "finance", "name": "Acme"})
	sys, _ := e.store.CreateFolder(context.Background(), "org-1", "", db.NewFolder{Kind: db.FolderSystem, Key: db.SystemUnassigned, Name: "Unassigned"}, nil)
	doc := e.uploadToOrg(auth, "", pdfBytes)
	e.routedBy(doc.ID, "rule", "medical", "needs_review")
	e.store.mu.Lock()
	e.store.documents[doc.ID].FolderID = &sys.ID
	e.store.mu.Unlock()
	before := e.store.eventCount()

	if rec := e.postJSON("/documents/"+doc.ID+"/move", auth, map[string]any{"folder_id": vendor.ID}); rec.Code != http.StatusConflict {
		t.Errorf("into another domain's folder = %d", rec.Code)
	}
	rec := e.postJSON("/documents/"+doc.ID+"/move", auth, map[string]any{"folder_id": patient.ID})
	if rec.Code != http.StatusOK {
		t.Fatalf("move = %d %s", rec.Code, rec.Body)
	}
	out := decodeJSON[map[string]any](t, rec)
	e.store.mu.Lock()
	d := e.store.documents[doc.ID]
	folder, placed, status := deref(d.FolderID), d.Placed, e.store.insights[doc.ID].Status
	record := string(e.store.records[doc.ID].Record)
	trail := e.store.ff().decisions[doc.ID]
	e.store.mu.Unlock()
	last := trail[len(trail)-1]
	if folder != patient.ID || !placed || status != "checks_passed" || out["status"] != "checks_passed" {
		t.Errorf("after the move: %s %v %s", folder, placed, status)
	}
	if last.Kind != "file" || last.DecidedBy != "user" || deref(last.TargetID) != patient.ID || last.ID != out["decision_id"] ||
		!strings.Contains(record, last.ID) {
		t.Errorf("decision = %+v, record %s", last, record)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actDocumentMoved || events[0].Details["from_folder"] != sys.ID {
		t.Errorf("audit = %+v", events)
	}
	// Between entity folders nothing is resolved.
	other := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Ravi"})
	calls := len(e.ai.work())
	if rec := e.postJSON("/documents/"+doc.ID+"/move", auth, map[string]any{"folder_id": other.ID}); rec.Code != http.StatusOK {
		t.Errorf("second move = %d", rec.Code)
	}
	if len(e.ai.work()) != calls {
		t.Error("a move between entity folders asked to resolve a signal")
	}
	// Each move re-checks the document against its new folder.
	if got := e.ai.rechecks(); len(got) != 2 || got[1] != doc.ID+" filed" {
		t.Errorf("re-checks = %v", got)
	}
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	if rec := e.postJSON("/documents/"+doc.ID+"/move", admin, map[string]any{"folder_id": patient.ID}); rec.Code != http.StatusForbidden {
		t.Errorf("admin = %d", rec.Code)
	}
}

func TestLabelsMergeSplitAndDeleteKeepTheirRules(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	label := e.folderVia(auth, map[string]any{"name": "Tax"})
	label2 := e.folderVia(auth, map[string]any{"name": "Tax again"})
	a := e.folderVia(auth, map[string]any{"domain": "finance", "name": "Lotus Print House"})
	b := e.folderVia(auth, map[string]any{"domain": "finance", "name": "Lotus Print House Traders"})
	patient := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Arjun"})
	invoice := e.uploadToOrg(auth, "", pdfBytes)
	scan := e.uploadToOrg(auth, "", anotherPDF('a'))
	e.routedBy(invoice.ID, "rule", "finance", "checks_passed")
	e.routedBy(scan.ID, "rule", "medical", "checks_passed")
	for _, m := range []struct{ doc, folder string }{{invoice.ID, b.ID}, {scan.ID, patient.ID}} {
		if rec := e.postJSON("/documents/"+m.doc+"/move", auth, map[string]any{"folder_id": m.folder}); rec.Code != http.StatusOK {
			t.Fatalf("move = %d %s", rec.Code, rec.Body)
		}
	}
	before := e.store.eventCount()

	// Labels: documents of two domains in one custom folder.
	rec := e.postJSON("/folders/"+label.ID+"/documents", auth, map[string]any{"document_ids": []string{invoice.ID, scan.ID}})
	if rec.Code != http.StatusOK || decodeJSON[map[string]any](t, rec)["added"] != float64(2) {
		t.Errorf("label = %d %s", rec.Code, rec.Body)
	}
	if rec := e.postJSON("/folders/"+a.ID+"/documents", auth, map[string]any{"document_ids": []string{scan.ID}}); rec.Code != http.StatusConflict {
		t.Errorf("label with an entity folder = %d", rec.Code)
	}
	if rec := e.do(http.MethodDelete, "/folders/"+label.ID+"/documents/"+scan.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Errorf("unlabel = %d", rec.Code)
	}

	// Merge: refused across kinds and domains, else everything moves.
	for name, c := range map[string][2]string{"another domain": {b.ID, patient.ID}, "another kind": {b.ID, label.ID}, "itself": {b.ID, b.ID}} {
		rec := e.postJSON("/folders/"+c[0]+"/merge", auth, map[string]any{"into": c[1]})
		if rec.Code != http.StatusConflict || strings.TrimSpace(rec.Body.String()) == "" {
			t.Errorf("merge %s = %d", name, rec.Code)
		}
	}
	rec = e.postJSON("/folders/"+b.ID+"/merge", auth, map[string]any{"into": a.ID})
	effect := decodeJSON[db.FolderEffect](t, rec)
	if rec.Code != http.StatusOK || effect.Documents != 1 || effect.Names != 1 {
		t.Errorf("merge = %d %+v", rec.Code, effect)
	}
	if rec := e.do(http.MethodGet, "/folders/"+b.ID, auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("merged folder = %d", rec.Code)
	}
	rec = e.postJSON("/folders/"+label2.ID+"/merge", auth, map[string]any{"into": label.ID})
	if rec.Code != http.StatusOK {
		t.Errorf("custom merge = %d %s", rec.Code, rec.Body)
	}

	// Split: a new folder of the domain with the chosen document and name.
	rec = e.postJSON("/folders/"+a.ID+"/split", auth, map[string]any{"name": "Lotus Traders", "document_ids": []string{invoice.ID},
		"keys": []string{"lotus print house traders"}})
	if rec.Code != http.StatusCreated {
		t.Fatalf("split = %d %s", rec.Code, rec.Body)
	}
	split := decodeJSON[struct {
		Folder db.Folder       `json:"folder"`
		Moved  db.FolderEffect `json:"moved"`
	}](t, rec)
	if deref(split.Folder.Domain) != "finance" || split.Moved.Documents != 1 || split.Moved.Names != 1 {
		t.Errorf("split = %+v", split)
	}
	if rec := e.postJSON("/folders/"+label.ID+"/split", auth, map[string]any{"name": "x", "document_ids": []string{invoice.ID}}); rec.Code != http.StatusConflict {
		t.Errorf("split a custom folder = %d", rec.Code)
	}

	// Delete: an entity folder only when empty, a custom one always.
	if rec := e.do(http.MethodDelete, "/folders/"+split.Folder.ID, auth, nil, ""); rec.Code != http.StatusConflict {
		t.Errorf("delete a folder with documents = %d", rec.Code)
	}
	if rec := e.do(http.MethodDelete, "/folders/"+a.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Errorf("delete an empty folder = %d", rec.Code)
	}
	if rec := e.do(http.MethodDelete, "/folders/"+label.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Errorf("delete a custom folder = %d", rec.Code)
	}
	want := []string{actDocumentLabelled, actDocumentUnlabelled, actFolderMerged, actFolderMerged, actFolderSplit,
		actFolderDeleted, actFolderDeleted}
	got := []string{}
	for _, ev := range e.store.newEvents(before) {
		got = append(got, ev.Action)
	}
	if strings.Join(got, ",") != strings.Join(want, ",") {
		t.Errorf("audit = %v", got)
	}
	e.noNames(before, "Lotus", "Tax", "Arjun")
}

func TestAFailedAuditWriteLeavesTheFolderAsItWas(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	a := e.folderVia(auth, map[string]any{"domain": "finance", "name": "A"})
	b := e.folderVia(auth, map[string]any{"domain": "finance", "name": "B"})
	e.store.mu.Lock()
	e.store.failAudit = errors.New("audit down")
	e.store.mu.Unlock()
	if rec := e.postJSON("/folders/"+b.ID+"/merge", auth, map[string]any{"into": a.ID}); rec.Code != http.StatusInternalServerError {
		t.Errorf("merge = %d", rec.Code)
	}
	e.store.mu.Lock()
	e.store.failAudit = nil
	e.store.mu.Unlock()
	if rec := e.do(http.MethodGet, "/folders/"+b.ID, auth, nil, ""); rec.Code != http.StatusOK {
		t.Errorf("the folder went though its audit row failed: %d", rec.Code)
	}
}

// What a document's checks across documents depend on changing queues a
// re-check of it: a move, a merge or split moving it, a change of the
// details of the folder a person placed it in. A rename or a label does not.
func TestFolderChangesReCheckTheDocumentsTheyMove(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = folderAI
	arjun := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Arjun"})
	ravi := e.folderVia(auth, map[string]any{"domain": "medical", "name": "Ravi"})
	label := e.folderVia(auth, map[string]any{"name": "Tax"})
	a := e.uploadToOrg(auth, "", pdfBytes)
	b := e.uploadToOrg(auth, "", pdfBytes)
	for _, d := range []string{a.ID, b.ID} {
		e.routedBy(d, "rule", "medical", "checks_passed")
		e.store.mu.Lock()
		e.store.documents[d].FolderID = &arjun.ID
		e.store.mu.Unlock()
	}

	if rec := e.postJSON("/documents/"+a.ID+"/move", auth, map[string]any{"folder_id": ravi.ID}); rec.Code != http.StatusOK {
		t.Fatalf("move = %d %s", rec.Code, rec.Body)
	}
	if got := e.ai.rechecks(); len(got) != 1 || got[0] != a.ID+" filed" {
		t.Errorf("after the move: %v", got)
	}
	// Ravi's details change: a, placed there by the move, is checked again.
	if rec := e.sendJSON(http.MethodPatch, "/folders/"+ravi.ID, auth, map[string]any{"details": map[string]any{"mrn": "R-1"}}); rec.Code != http.StatusOK {
		t.Fatalf("details = %d %s", rec.Code, rec.Body)
	}
	if got := e.ai.rechecks(); len(got) != 2 || got[1] != a.ID+" details" {
		t.Errorf("after the details: %v", got)
	}
	n := len(e.ai.rechecks())
	if rec := e.sendJSON(http.MethodPatch, "/folders/"+ravi.ID, auth, map[string]any{"name": "Ravi K"}); rec.Code != http.StatusOK {
		t.Fatalf("rename = %d", rec.Code)
	}
	if rec := e.postJSON("/folders/"+label.ID+"/documents", auth, map[string]any{"document_ids": []string{b.ID}}); rec.Code != http.StatusOK {
		t.Fatalf("label = %d %s", rec.Code, rec.Body)
	}
	if got := e.ai.rechecks(); len(got) != n {
		t.Errorf("a rename or a label asked for a re-check: %v", got[n:])
	}
	// Merging Arjun into Ravi moves b; splitting Ravi moves a out again.
	if rec := e.postJSON("/folders/"+arjun.ID+"/merge", auth, map[string]any{"into": ravi.ID}); rec.Code != http.StatusOK {
		t.Fatalf("merge = %d %s", rec.Code, rec.Body)
	}
	if got := e.ai.rechecks(); len(got) != n+1 || got[n] != b.ID+" filed" {
		t.Errorf("after the merge: %v", got)
	}
	split := map[string]any{"name": "Ravi two", "document_ids": []string{a.ID}}
	if rec := e.postJSON("/folders/"+ravi.ID+"/split", auth, split); rec.Code != http.StatusCreated {
		t.Fatalf("split = %d %s", rec.Code, rec.Body)
	}
	if got := e.ai.rechecks(); len(got) != n+2 || got[n+1] != a.ID+" filed" {
		t.Errorf("after the split: %v", got)
	}
}
