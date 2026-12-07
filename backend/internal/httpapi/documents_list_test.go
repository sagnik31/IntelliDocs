package httpapi

import (
	"context"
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

// A folder's documents are in the same list as patients' documents, with
// their case and domain and null patient fields; the list filters by case
// and by domain, and needs attention includes a flagged invoice. The audit
// row names the cases shown by id, never by name. See
// docs/adr/0018-domain-packs.md.
func TestTheDocumentsListHoldsCaseDocumentsBesidePatients(t *testing.T) {
	re := newReviewEnv(t)
	c, err := re.store.CreateCase(context.Background(), re.patient.OrgID, re.userID, "finance", "Sharma purchases", nil)
	if err != nil {
		t.Fatal(err)
	}
	inv, err := re.store.CreateDocument(context.Background(), re.patient.OrgID, db.NewDocument{CaseID: c.ID,
		UploadedBy: re.userID, OriginalName: "i07.pdf", ContentType: "application/pdf", StoragePath: "/x"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	re.store.insights[inv.ID] = &db.Insight{DocumentID: inv.ID, Status: "needs_review"}
	re.store.documents[re.doc].UploadedAt = recordTime
	re.store.documents[inv.ID].UploadedAt = recordTime.Add(time.Hour)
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

	got := list("?attention=1")
	if len(got) != 2 || got[0].DocumentID != inv.ID || got[1].DocumentID != re.doc {
		t.Fatalf("attention = %+v", got)
	}
	e := got[0]
	if e.Domain != "finance" || e.CaseID == nil || *e.CaseID != c.ID || e.CaseName == nil ||
		*e.CaseName != "Sharma purchases" || e.PatientID != nil || e.PatientName != nil {
		t.Errorf("invoice entry = %+v", e)
	}
	if p := got[1]; p.Domain != "medical" || p.PatientID == nil || *p.PatientID != re.patient.ID || p.CaseID != nil {
		t.Errorf("patient entry = %+v", p)
	}
	ev := re.store.audit[len(re.store.audit)-1]
	if ids, _ := ev.Details["case_ids"].([]string); len(ids) != 1 || ids[0] != c.ID {
		t.Errorf("case_ids = %v", ev.Details["case_ids"])
	}
	if ids, _ := ev.Details["patient_ids"].([]string); len(ids) != 1 || ids[0] != re.patient.ID {
		t.Errorf("patient_ids = %v", ev.Details["patient_ids"])
	}
	raw, _ := json.Marshal(ev.Details)
	if strings.Contains(string(raw), "Sharma") {
		t.Errorf("audit details hold the case's name: %s", raw)
	}

	if got = list("?case=" + c.ID); len(got) != 1 || got[0].DocumentID != inv.ID {
		t.Errorf("case = %+v", got)
	}
	if got = list("?domain=finance"); len(got) != 1 || got[0].DocumentID != inv.ID {
		t.Errorf("domain finance = %+v", got)
	}
	if got = list("?domain=medical"); len(got) != 1 || got[0].DocumentID != re.doc {
		t.Errorf("domain medical = %+v", got)
	}
	ev = re.store.audit[len(re.store.audit)-1]
	if ev.Details["domain"] != "medical" {
		t.Errorf("audit = %+v", ev.Details)
	}
	for _, bad := range []string{"?case=x", "?domain=legal", "?case=" + c.ID + "&patient=" + re.patient.ID} {
		if rec := re.do(http.MethodGet, "/documents"+bad, re.auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("%s: status = %d", bad, rec.Code)
		}
	}
	// A deleted folder's documents leave the list.
	if _, _, err := re.store.SoftDeleteCase(context.Background(), re.patient.OrgID, c.ID, re.userID, recordTime, nil); err != nil {
		t.Fatal(err)
	}
	if got = list("?domain=finance"); len(got) != 0 {
		t.Errorf("after the folder was deleted = %+v", got)
	}
}
