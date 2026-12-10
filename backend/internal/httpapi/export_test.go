package httpapi

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"testing"

	"backend/internal/db"
)

// unzip reads an export into name -> content.
func unzip(t *testing.T, body []byte) map[string]string {
	t.Helper()
	z, err := zip.NewReader(bytes.NewReader(body), int64(len(body)))
	if err != nil {
		t.Fatalf("not a zip: %v", err)
	}
	out := map[string]string{}
	for _, f := range z.File {
		rc, err := f.Open()
		if err != nil {
			t.Fatal(err)
		}
		b, err := io.ReadAll(rc)
		rc.Close()
		if err != nil {
			t.Fatal(err)
		}
		out[f.Name] = string(b)
	}
	return out
}

// filedDoc uploads a document to the organisation and files it in folder
// ("" for none), as a run would, with its record and status when status
// is not "".
func (e *testEnv) filedDoc(auth, folder string, n byte, status string) string {
	e.t.Helper()
	doc := e.uploadToOrg(auth, "", anotherPDF(n))
	e.store.mu.Lock()
	defer e.store.mu.Unlock()
	d := e.store.documents[doc.ID]
	d.Domain = "medical"
	if folder != "" {
		d.FolderID = &folder
	}
	if status != "" {
		e.store.records[doc.ID] = &db.DocumentRecord{DocumentID: doc.ID, SchemaVersion: 1,
			Record: []byte(`{"schema_version": 1, "document": {"corrections": [{"field": "x"}]}, "value": 1.50}`)}
		e.store.insights[doc.ID] = &db.Insight{DocumentID: doc.ID, Status: status}
	}
	return doc.ID
}

// exportAI answers the AI service's print and reviewed-view calls.
func exportAI(path string, raw []byte) (int, []byte) {
	switch path {
	case "/internal/print-view/document":
		return http.StatusOK, []byte(`{"html": "<p>page</p>"}`)
	case "/internal/print-view/summary":
		return http.StatusOK, []byte(`{"html": "<p>printed summary</p>"}`)
	case "/internal/reviewed-view":
		return http.StatusOK, []byte(`{"record": {"schema_version": 1, "value": 1.50, "reviewed": true}}`)
	}
	return 0, nil
}

func exportIndex(t *testing.T, files map[string]string) map[string]exportEntry {
	t.Helper()
	var index []exportEntry
	if err := json.Unmarshal([]byte(files["documents.json"]), &index); err != nil {
		t.Fatal(err)
	}
	byID := map[string]exportEntry{}
	for _, en := range index {
		byID[en.DocumentID] = en
	}
	if len(byID) != len(index) {
		t.Fatalf("index repeats a document: %+v", index)
	}
	return byID
}

func wantCounts(t *testing.T, ev db.AuditEvent, want map[string]any) {
	t.Helper()
	for k, v := range want {
		if ev.Details[k] != v {
			t.Errorf("details[%s] = %v, want %v", k, ev.Details[k], v)
		}
	}
	if len(ev.Details) != len(want) {
		t.Errorf("details = %v", ev.Details)
	}
}

// A patient's folder exports its filed documents: each one's original,
// page in print layout, reviewed record and decision trail, the folder's
// details and its summary in print layout, no deleted document, a missing
// original marked, and one audit row with counts only.
func TestAPatientsFolderIsExported(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	folder := e.patientFolder("org-1", "Asha Rao")
	read := e.filedDoc(auth, folder.ID, 1, "verified")
	unread := e.filedDoc(auth, folder.ID, 2, "")
	missing := e.filedDoc(auth, folder.ID, 3, "")
	deleted := e.filedDoc(auth, folder.ID, 4, "")
	elsewhere := e.filedDoc(auth, "", 5, "")
	if err := os.Remove(e.store.documents[missing].StoragePath); err != nil {
		t.Fatal(err)
	}
	if rec := e.do(http.MethodDelete, "/documents/"+deleted, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete: %d", rec.Code)
	}
	e.store.fileByPerson(read, folder.ID, "someone")
	summary := "<!DOCTYPE html><body>\n<p>summary</p>"
	e.store.ff().summaries[folder.ID] = &db.PatientSummary{HTML: &summary}
	e.ai.respond = exportAI
	before := e.store.eventCount()

	rec := e.do(http.MethodGet, "/folders/"+folder.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("export: %d %s", rec.Code, rec.Body)
	}
	if rec.Header().Get("Content-Type") != "application/zip" ||
		rec.Header().Get("Content-Disposition") != `attachment; filename="intellidocs-export-2026-11-08.zip"` ||
		rec.Header().Get(missingOriginalsHeader) != "1" {
		t.Errorf("headers = %v", rec.Header())
	}
	files := unzip(t, rec.Body.Bytes())
	byID := exportIndex(t, files)
	if len(byID) != 3 || byID[deleted].DocumentID != "" || byID[elsewhere].DocumentID != "" {
		t.Fatalf("index = %+v", byID)
	}
	r, u, m := byID[read], byID[unread], byID[missing]
	if files[r.Folder+"/original.pdf"] == "" || files[r.Folder+"/page.html"] != "<p>page</p>" ||
		!strings.Contains(files[r.Folder+"/record.json"], `"value": 1.50`) ||
		!strings.Contains(files[r.Folder+"/record.json"], `"reviewed": true`) || r.Status != "verified" || r.Domain != "medical" {
		t.Errorf("read document: %+v", r)
	}
	if !strings.Contains(files[r.Folder+"/decisions.json"], `"decided_by": "user"`) {
		t.Errorf("decisions = %s", files[r.Folder+"/decisions.json"])
	}
	if files[u.Folder+"/original.pdf"] == "" || u.Page != "" || u.Record != "" ||
		strings.TrimSpace(files[u.Folder+"/decisions.json"]) != "[]" {
		t.Errorf("unread document: %+v", u)
	}
	if m.Original != "" || !m.OriginalMissing || r.OriginalMissing || u.OriginalMissing {
		t.Errorf("missing document: %+v", m)
	}
	if _, ok := files[m.Folder+"/original.pdf"]; ok {
		t.Error("the missing document has an original")
	}
	if files["summary.html"] != "<p>printed summary</p>" || !strings.Contains(files["folder.json"], `"name": "Asha Rao"`) ||
		!strings.Contains(files["folder.json"], `"kind": "entity"`) ||
		!strings.Contains(files["README.txt"], "one folder's documents") || !strings.Contains(files["README.txt"], "decisions.json") {
		t.Errorf("files = %v", files)
	}

	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actFolderExported || deref(events[0].TargetID) != folder.ID {
		t.Fatalf("audit = %+v", events)
	}
	wantCounts(t, events[0], map[string]any{"documents": 3, "originals": 2, "pages": 1, "records": 1, "missing_files": 1, "summary": true})
	e.noNames(before, "Asha Rao")
}

// A custom folder exports the documents put in it, of any domain, and has
// no summary.
func TestACustomFolderExportsItsMembers(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = exportAI
	patient := e.patientFolder("org-1", "asha rao")
	lab := e.filedDoc(auth, patient.ID, 1, "checks_passed")
	invoice := e.filedDoc(auth, "", 2, "")
	e.store.documents[invoice].Domain = "finance"
	other := e.filedDoc(auth, patient.ID, 3, "")
	label := e.folderVia(auth, map[string]any{"name": "Tax 2026"})
	if rec := e.postJSON("/folders/"+label.ID+"/documents", auth, map[string]any{"document_ids": []string{lab, invoice}}); rec.Code >= 300 {
		t.Fatalf("label: %d %s", rec.Code, rec.Body)
	}
	rec := e.do(http.MethodGet, "/folders/"+label.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("export: %d %s", rec.Code, rec.Body)
	}
	files := unzip(t, rec.Body.Bytes())
	byID := exportIndex(t, files)
	if len(byID) != 2 || byID[other].DocumentID != "" || byID[invoice].Domain != "finance" {
		t.Fatalf("index = %+v", byID)
	}
	if _, ok := files["summary.html"]; ok || !strings.Contains(files["folder.json"], `"kind": "custom"`) {
		t.Errorf("files = %v", files)
	}
}

// Picked documents export with no folder file and no summary, audited as
// documents_exported with counts only.
func TestPickedDocumentsAreExported(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.ai.respond = exportAI
	a := e.filedDoc(auth, "", 1, "needs_review")
	b := e.filedDoc(auth, "", 2, "")
	left := e.filedDoc(auth, "", 3, "")
	before := e.store.eventCount()
	rec := e.postJSON("/export", auth, map[string]any{"document_ids": []string{a, b}})
	if rec.Code != http.StatusOK {
		t.Fatalf("export: %d %s", rec.Code, rec.Body)
	}
	files := unzip(t, rec.Body.Bytes())
	byID := exportIndex(t, files)
	if len(byID) != 2 || byID[left].DocumentID != "" || byID[a].Page != "page.html" {
		t.Fatalf("index = %+v", byID)
	}
	for _, name := range []string{"folder.json", "summary.html"} {
		if _, ok := files[name]; ok {
			t.Errorf("a selection has %s", name)
		}
	}
	if !strings.Contains(files["README.txt"], "documents picked") {
		t.Errorf("README = %s", files["README.txt"])
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actDocumentsExported {
		t.Fatalf("audit = %+v", events)
	}
	wantCounts(t, events[0], map[string]any{"documents": 2, "originals": 2, "pages": 1, "records": 1, "missing_files": 0})
}

// A selection is checked before anything is read: none, too many, an id
// twice or not an id is a bad request; another organisation's document is
// not found, and nothing is audited.
func TestASelectionExportIsCheckedAndScoped(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	mine := e.filedDoc(auth, "", 1, "")
	e.store.addUserIn("org-2", "them@other.test", db.StatusActive)
	theirAuth := e.loginAs("them@other.test", testPassword)
	theirs := e.uploadToOrg(theirAuth, "", anotherPDF(9)).ID
	many := make([]string, maxExportSelection+1)
	for i := range many {
		many[i] = fmt.Sprintf("00000000-0000-4000-8000-%012d", i)
	}
	before := e.store.eventCount()
	for name, c := range map[string]struct {
		ids  []string
		want int
	}{
		"none":      {[]string{}, http.StatusBadRequest},
		"too many":  {many, http.StatusBadRequest},
		"twice":     {[]string{mine, mine}, http.StatusBadRequest},
		"not an id": {[]string{"x"}, http.StatusBadRequest},
		"theirs":    {[]string{mine, theirs}, http.StatusNotFound},
	} {
		if rec := e.postJSON("/export", auth, map[string]any{"document_ids": c.ids}); rec.Code != c.want {
			t.Errorf("%s: %d, want %d", name, rec.Code, c.want)
		}
	}
	if e.store.eventCount() != before {
		t.Errorf("a refused export was audited: %+v", e.store.newEvents(before))
	}
}

// A record saved again while the export is being made: the page and the
// record.json of one document come from the same revision, read once.
func TestAnExportUsesOneRevisionOfEachRecord(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	doc := e.filedDoc(auth, "", 1, "needs_review")
	e.store.records[doc] = &db.DocumentRecord{DocumentID: doc, SchemaVersion: 1, Record: []byte(`{"revision": 1}`)}
	reads := 0
	e.store.afterRecordRead = func(id string) {
		reads++
		e.store.records[id] = &db.DocumentRecord{DocumentID: id, SchemaVersion: 1, Record: []byte(`{"revision": 2}`)}
		e.store.insights[id] = &db.Insight{DocumentID: id, Status: "verified"}
	}
	e.ai.respond = func(path string, raw []byte) (int, []byte) {
		var req struct {
			Record struct {
				Revision int `json:"revision"`
			} `json:"record"`
			Status string `json:"status"`
		}
		_ = json.Unmarshal(raw, &req)
		if path == "/internal/print-view/document" {
			page, _ := json.Marshal(map[string]string{"html": fmt.Sprintf("revision %d, %s", req.Record.Revision, req.Status)})
			return http.StatusOK, page
		}
		return 0, nil
	}

	rec := e.postJSON("/export", auth, map[string]any{"document_ids": []string{doc}})
	if rec.Code != http.StatusOK {
		t.Fatalf("export: %d %s", rec.Code, rec.Body)
	}
	files := unzip(t, rec.Body.Bytes())
	if got := files["documents/01/page.html"]; got != "revision 1, needs_review" {
		t.Errorf("page = %q, want revision 1 with the listed status", got)
	}
	if got := files["documents/01/record.json"]; !strings.Contains(got, `"revision": 1`) {
		t.Errorf("record.json = %s, want revision 1", got)
	}
	if reads != 1 {
		t.Errorf("the record was read %d times, want once", reads)
	}
}

// The AI service down: nothing is sent and nothing audited. Another
// organisation's folder is not found; an empty folder still exports; an
// account without folder.read is refused.
func TestAFolderExportIsScopedAndAllOrNothing(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	theirs := e.patientFolder("org-2", "their patient")
	if rec := e.do(http.MethodGet, "/folders/"+theirs.ID+"/export", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation: %d", rec.Code)
	}
	empty := e.patientFolder("org-1", "nobody yet")
	rec := e.do(http.MethodGet, "/folders/"+empty.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("empty: %d %s", rec.Code, rec.Body)
	}
	if files := unzip(t, rec.Body.Bytes()); strings.TrimSpace(files["documents.json"]) != "[]" {
		t.Errorf("empty = %v", files)
	}
	folder := e.patientFolder("org-1", "asha rao")
	e.filedDoc(auth, folder.ID, 1, "checks_passed")
	e.ai.status = http.StatusInternalServerError
	n := e.store.eventCount()
	rec = e.do(http.MethodGet, "/folders/"+folder.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusServiceUnavailable || e.store.eventCount() != n || rec.Header().Get("Content-Type") == "application/zip" {
		t.Fatalf("export: %d, audit rows %d -> %d", rec.Code, n, e.store.eventCount())
	}
}
