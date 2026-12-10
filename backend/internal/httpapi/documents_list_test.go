package httpapi

import (
	"encoding/json"
	"net/http"
	"net/url"
	"strings"
	"testing"
	"time"

	"backend/internal/db"
)

func TestTheDocumentsCursorCarriesTheLastDocumentsId(t *testing.T) {
	re := newReviewEnv(t)
	for i := 0; i < db.MaxDocumentList+2; i++ {
		re.store.addDocument(re.patient, re.userID, "")
	}
	for _, d := range re.store.documents {
		d.UploadedAt = recordTime // one moment: only the id splits the pages
	}
	type page struct {
		Documents    []db.DocumentEntry `json:"documents"`
		NextBefore   *time.Time         `json:"next_before"`
		NextBeforeID *string            `json:"next_before_id"`
	}
	first := decodeJSON[page](t, re.do(http.MethodGet, "/documents", re.auth, nil, ""))
	if len(first.Documents) != db.MaxDocumentList || first.NextBefore == nil || first.NextBeforeID == nil ||
		*first.NextBeforeID != first.Documents[len(first.Documents)-1].DocumentID {
		t.Fatalf("first page: %d documents, cursor %v %v", len(first.Documents), first.NextBefore, first.NextBeforeID)
	}
	q := "/documents?before=" + url.QueryEscape(first.NextBefore.Format(time.RFC3339Nano)) + "&before_id=" + *first.NextBeforeID
	second := decodeJSON[page](t, re.do(http.MethodGet, q, re.auth, nil, ""))
	total := len(re.store.documents)
	if len(second.Documents) != total-db.MaxDocumentList || second.NextBefore != nil || second.NextBeforeID != nil {
		t.Errorf("second page: %d documents of %d, cursor %v %v", len(second.Documents), total-db.MaxDocumentList,
			second.NextBefore, second.NextBeforeID)
	}
	for _, d := range second.Documents {
		for _, f := range first.Documents {
			if d.DocumentID == f.DocumentID {
				t.Fatalf("%s is on both pages", d.DocumentID)
			}
		}
	}
	for _, bad := range []string{
		"/documents?before_id=" + *first.NextBeforeID,
		"/documents?before=2026-11-16T09:00:00Z",
		"/documents?before=2026-11-16T09:00:00Z&before_id=nope",
		"/documents?before=yesterday&before_id=" + *first.NextBeforeID,
	} {
		if rec := re.do(http.MethodGet, bad, re.auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("%s: %d", bad, rec.Code)
		}
	}
}

// The list filters by folder, and its audit row names the folders it
// showed by id, never by name.
func TestTheDocumentsListFiltersByFolderAndAuditsFolderIDs(t *testing.T) {
	re := newReviewEnv(t)
	other := re.store.addPatient("org-1", "SH-2")
	theirs := re.store.addDocument(other, re.userID, "b.pdf")
	list := func(query string) documentsPage {
		t.Helper()
		rec := re.do(http.MethodGet, "/documents"+query, re.auth, nil, "")
		if rec.Code != http.StatusOK {
			t.Fatalf("%s: status = %d", query, rec.Code)
		}
		return decodeJSON[documentsPage](t, rec)
	}
	if got := list("?folder=" + other.ID).Documents; len(got) != 1 || got[0].DocumentID != theirs {
		t.Errorf("by folder = %+v", got)
	}
	list("")
	ev := re.store.audit[len(re.store.audit)-1]
	ids, _ := ev.Details["folder_ids"].([]string)
	if ev.Action != actAllDocumentsListed || len(ids) != 2 {
		t.Errorf("audit = %+v", ev)
	}
	if raw, _ := json.Marshal(ev.Details); strings.Contains(string(raw), "SH-") {
		t.Errorf("audit details hold a name: %s", raw)
	}
	if rec := re.do(http.MethodGet, "/documents?folder=x", re.auth, nil, ""); rec.Code != http.StatusBadRequest {
		t.Errorf("a bad folder id: status = %d", rec.Code)
	}
}
