package httpapi

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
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

// A clinician exports a patient: the originals, the pages and summary in
// print layout and the reviewed records, with no deleted document, and the
// export is audited with counts only.
func TestAClinicianExportsAPatientsRecords(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")

	// read: a record, a page and its original.
	readPath := filepath.Join(e.uploads, "read.pdf")
	if err := os.WriteFile(readPath, pdfBytes, 0o644); err != nil {
		t.Fatal(err)
	}
	read := e.store.addDocument(p, me, readPath)
	e.store.records[read] = &db.DocumentRecord{DocumentID: read, SchemaVersion: 1,
		Record: []byte(`{"schema_version": 1, "document": {"corrections": [{"field": "x"}]}, "value": 1.50}`)}
	e.store.insights[read] = &db.Insight{DocumentID: read, Status: "verified"}
	// unread: its original only. missing: nothing but its index line.
	unreadPath := filepath.Join(e.uploads, "unread.png")
	if err := os.WriteFile(unreadPath, pngBytes, 0o644); err != nil {
		t.Fatal(err)
	}
	unread := e.store.addDocument(p, me, unreadPath)
	missing := e.store.addDocument(p, me, filepath.Join(e.uploads, "gone.pdf"))
	// deleted: never in the export.
	gonePath := filepath.Join(e.uploads, "deleted.pdf")
	if err := os.WriteFile(gonePath, pdfBytes, 0o644); err != nil {
		t.Fatal(err)
	}
	deleted := e.store.addDocument(p, me, gonePath)
	if rec := e.do(http.MethodDelete, "/documents/"+deleted, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete: %d", rec.Code)
	}
	summary := "<!DOCTYPE html><body>\n<p>summary</p>"
	e.store.summaries[p.ID] = &db.PatientSummary{HTML: &summary}

	e.ai.respond = func(path string, raw []byte) (int, []byte) {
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
	rec := e.do(http.MethodGet, "/patients/"+p.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("export: %d %s", rec.Code, rec.Body)
	}
	if rec.Header().Get("Content-Type") != "application/zip" ||
		rec.Header().Get("Content-Disposition") != `attachment; filename="intellidocs-export-2026-11-08.zip"` {
		t.Errorf("headers = %v", rec.Header())
	}
	files := unzip(t, rec.Body.Bytes())

	var index []exportEntry
	if err := json.Unmarshal([]byte(files["documents.json"]), &index); err != nil {
		t.Fatal(err)
	}
	byID := map[string]exportEntry{}
	for _, en := range index {
		byID[en.DocumentID] = en
	}
	if len(index) != 3 || byID[deleted].DocumentID != "" {
		t.Fatalf("index = %+v", index)
	}
	r, u, m := byID[read], byID[unread], byID[missing]
	if files[r.Folder+"/original.pdf"] != string(pdfBytes) || files[r.Folder+"/page.html"] != "<p>page</p>" ||
		!strings.Contains(files[r.Folder+"/record.json"], `"value": 1.50`) ||
		!strings.Contains(files[r.Folder+"/record.json"], `"reviewed": true`) || r.Status != "verified" {
		t.Errorf("read document: %+v", r)
	}
	if files[u.Folder+"/original.png"] != string(pngBytes) || u.Page != "" || u.Record != "" {
		t.Errorf("unread document: %+v", u)
	}
	if m.Original != "" || m.Page != "" || !m.OriginalMissing || r.OriginalMissing || u.OriginalMissing {
		t.Errorf("missing document: %+v", m)
	}
	if !strings.Contains(files["documents.json"], `"original_missing": true`) ||
		!strings.Contains(files["README.txt"], "original_missing") {
		t.Errorf("the missing original isn't marked: %s / %s", files["documents.json"], files["README.txt"])
	}
	if got := rec.Header().Get(missingOriginalsHeader); got != "1" {
		t.Errorf("%s = %q, want 1", missingOriginalsHeader, got)
	}
	for name := range files {
		if strings.HasPrefix(name, m.Folder+"/") {
			t.Errorf("missing document has %s", name)
		}
	}
	if files["summary.html"] != "<p>printed summary</p>" || !strings.Contains(files["patient.json"], `"SH-1"`) ||
		!strings.Contains(files["README.txt"], "outside IntelliDocs") {
		t.Errorf("files = %v", files)
	}

	ev := e.store.audit[len(e.store.audit)-1]
	if ev.Action != actPatientExported || deref(ev.TargetID) != p.ID || deref(ev.PatientID) != p.ID {
		t.Fatalf("audit = %+v", ev)
	}
	want := map[string]any{"documents": 3, "originals": 2, "pages": 1, "records": 1, "missing_files": 1, "summary": true}
	for k, v := range want {
		if ev.Details[k] != v {
			t.Errorf("details[%s] = %v, want %v", k, ev.Details[k], v)
		}
	}
	if len(ev.Details) != len(want) {
		t.Errorf("details = %v", ev.Details)
	}
}

// A record saved again while the export is being made: the page and the
// record.json of one document come from the same revision, read once.
func TestAnExportUsesOneRevisionOfEachRecord(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	doc := e.store.addDocument(p, me, filepath.Join(e.uploads, "a.pdf"))
	e.store.records[doc] = &db.DocumentRecord{DocumentID: doc, SchemaVersion: 1, Record: []byte(`{"revision": 1}`)}
	e.store.insights[doc] = &db.Insight{DocumentID: doc, Status: "needs_review"}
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

	rec := e.do(http.MethodGet, "/patients/"+p.ID+"/export", auth, nil, "")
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
	if !strings.Contains(files["documents.json"], `"status": "needs_review"`) {
		t.Errorf("index = %s", files["documents.json"])
	}
	if reads != 1 {
		t.Errorf("the record was read %d times, want once", reads)
	}
}

// The AI service down: nothing is sent and nothing audited.
func TestAnExportThatCantBeMadeSendsAndRecordsNothing(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	doc := e.store.addDocument(p, me, "a.pdf")
	e.store.records[doc] = &db.DocumentRecord{DocumentID: doc, SchemaVersion: 1, Record: []byte(`{}`)}
	e.ai.status = http.StatusInternalServerError
	n := len(e.store.audit)
	rec := e.do(http.MethodGet, "/patients/"+p.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusServiceUnavailable || len(e.store.audit) != n || rec.Header().Get("Content-Type") == "application/zip" {
		t.Fatalf("export: %d, audit rows %d -> %d", rec.Code, n, len(e.store.audit))
	}
}

// A patient with no documents and no summary still exports: its details.
func TestAnotherOrganisationsPatientDoesNotExportAndAnEmptyOneDoes(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	theirs := e.store.addPatient("org-2", "OT-1")
	if rec := e.do(http.MethodGet, "/patients/"+theirs.ID+"/export", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Fatalf("theirs: %d", rec.Code)
	}
	mine := e.store.addPatient("org-1", "SH-2")
	rec := e.do(http.MethodGet, "/patients/"+mine.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("empty: %d %s", rec.Code, rec.Body)
	}
	files := unzip(t, rec.Body.Bytes())
	if _, ok := files["summary.html"]; ok || strings.TrimSpace(files["documents.json"]) != "[]" {
		t.Errorf("files = %v", files)
	}
	if len(e.ai.received()) != 0 {
		t.Error("the AI service was asked")
	}
}

// A folder exports by the patient export's rules: each live document's
// original, page and reviewed record, the folder's details, no deleted
// document, a missing original marked, and one audit row with counts.
func TestAFoldersDocumentsAreExported(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	c := decodeJSON[db.Case](t, e.postJSON("/cases", auth, map[string]any{"domain": "finance", "name": "Home"}))
	upload := func(name string) db.Document {
		t.Helper()
		body, contentType := multipartFile(t, "file", name, pdfBytes)
		rec := e.do(http.MethodPost, "/cases/"+c.ID+"/documents", auth, body, contentType)
		if rec.Code != http.StatusCreated {
			t.Fatalf("upload %s = %d: %s", name, rec.Code, rec.Body)
		}
		return decodeJSON[db.Document](t, rec)
	}
	read, missing, deleted := upload("bill.pdf"), upload("lost.pdf"), upload("gone.pdf")
	e.store.records[read.ID] = &db.DocumentRecord{DocumentID: read.ID, SchemaVersion: 1,
		Record: []byte(`{"schema_version": 1, "domain": "finance", "totals": {"corrections": [{"field": "total"}]}}`)}
	e.store.insights[read.ID] = &db.Insight{DocumentID: read.ID, Status: "needs_review"}
	if err := os.Remove(e.store.documents[missing.ID].StoragePath); err != nil {
		t.Fatal(err)
	}
	if rec := e.do(http.MethodDelete, "/documents/"+deleted.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete: %d", rec.Code)
	}
	e.ai.respond = func(path string, raw []byte) (int, []byte) {
		switch path {
		case "/internal/print-view/document":
			return http.StatusOK, []byte(`{"html": "<p>invoice page</p>"}`)
		case "/internal/reviewed-view":
			return http.StatusOK, []byte(`{"record": {"domain": "finance", "total": "10470.00", "reviewed": true}}`)
		}
		return 0, nil
	}
	before := e.store.eventCount()

	rec := e.do(http.MethodGet, "/cases/"+c.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("export: %d %s", rec.Code, rec.Body)
	}
	if rec.Header().Get("Content-Type") != "application/zip" ||
		rec.Header().Get("Content-Disposition") != `attachment; filename="intellidocs-export-2026-11-08.zip"` ||
		rec.Header().Get(missingOriginalsHeader) != "1" {
		t.Errorf("headers = %v", rec.Header())
	}
	files := unzip(t, rec.Body.Bytes())
	var index []exportEntry
	if err := json.Unmarshal([]byte(files["documents.json"]), &index); err != nil {
		t.Fatal(err)
	}
	byID := map[string]exportEntry{}
	for _, en := range index {
		byID[en.DocumentID] = en
	}
	if len(index) != 2 || byID[deleted.ID].DocumentID != "" {
		t.Fatalf("index = %+v", index)
	}
	r, m := byID[read.ID], byID[missing.ID]
	if files[r.Folder+"/original.pdf"] != string(pdfBytes) || files[r.Folder+"/page.html"] != "<p>invoice page</p>" ||
		!strings.Contains(files[r.Folder+"/record.json"], `"reviewed": true`) || r.Status != "needs_review" {
		t.Errorf("read invoice: %+v", r)
	}
	if !m.OriginalMissing || m.Original != "" || m.Page != "" {
		t.Errorf("missing invoice: %+v", m)
	}
	if !strings.Contains(files["folder.json"], `"name": "Home"`) || !strings.Contains(files["folder.json"], `"domain": "finance"`) ||
		!strings.Contains(files["README.txt"], "one folder's documents") || !strings.Contains(files["README.txt"], "reviewers' corrections") {
		t.Errorf("folder.json / README = %s / %s", files["folder.json"], files["README.txt"])
	}
	for _, name := range []string{"patient.json", "summary.html"} {
		if _, ok := files[name]; ok {
			t.Errorf("a folder export has %s", name)
		}
	}

	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actCaseExported || deref(events[0].TargetID) != c.ID || events[0].PatientID != nil {
		t.Fatalf("audit = %+v", events)
	}
	want := map[string]any{"documents": 2, "originals": 1, "pages": 1, "records": 1, "missing_files": 1, "summary": false}
	for k, v := range want {
		if events[0].Details[k] != v {
			t.Errorf("details[%s] = %v, want %v", k, events[0].Details[k], v)
		}
	}
	if len(events[0].Details) != len(want) {
		t.Errorf("details = %v", events[0].Details)
	}
}

// Another organisation's folder is not found, and a folder the AI service
// can't build a page for sends and records nothing.
func TestAFolderExportIsScopedAndAllOrNothing(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	other, _ := e.store.CreateCase(t.Context(), "org-2", "", "finance", "Theirs", nil)
	c := decodeJSON[db.Case](t, e.postJSON("/cases", auth, map[string]any{"domain": "finance", "name": "Home"}))
	if rec := e.do(http.MethodGet, "/cases/"+other.ID+"/export", auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation: %d", rec.Code)
	}
	body, contentType := multipartFile(t, "file", "bill.pdf", pdfBytes)
	doc := decodeJSON[db.Document](t, e.do(http.MethodPost, "/cases/"+c.ID+"/documents", auth, body, contentType))
	e.store.records[doc.ID] = &db.DocumentRecord{DocumentID: doc.ID, SchemaVersion: 1, Record: []byte(`{}`)}
	e.ai.status = http.StatusInternalServerError
	n := e.store.eventCount()
	rec := e.do(http.MethodGet, "/cases/"+c.ID+"/export", auth, nil, "")
	if rec.Code != http.StatusServiceUnavailable || e.store.eventCount() != n || rec.Header().Get("Content-Type") == "application/zip" {
		t.Fatalf("export: %d, audit rows %d -> %d", rec.Code, n, e.store.eventCount())
	}
}
