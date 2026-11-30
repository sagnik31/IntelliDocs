package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
)

// A clinician replays a replayable step of a document of their
// organisation: the API checks the step is the document's, audits the
// request and each read of the result (document content), and forwards
// to the AI service, which runs it in the worker's turn. See
// docs/adr/0006-durable-traceable-runs.md.
func TestAClinicianReplaysAStepAndEachResultReadIsAudited(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	doc := e.store.addDocument(e.store.addPatient("org-1", "SH-1"), me, "a.pdf")
	addTrace(e, doc)
	status := "queued"
	e.ai.respond = func(path string, raw []byte) (int, []byte) {
		switch path {
		case "/internal/replay":
			return http.StatusOK, []byte(`{"step_id":"` + step1 + `","status":"queued","ahead":0,"waiting_for_document":true}`)
		case "/internal/replay/" + step1:
			if status == "done" {
				return http.StatusOK, []byte(`{"step_id":"` + step1 + `","status":"done","result":{"same":false,"diff":["--- stored"]}}`)
			}
			return http.StatusOK, []byte(`{"step_id":"` + step1 + `","status":"queued","ahead":0,"waiting_for_document":true}`)
		}
		return 0, nil
	}
	path := "/documents/" + doc + "/trace/replay"

	rec := e.sendJSON(http.MethodPost, path, auth, map[string]any{"step_id": step1})
	if rec.Code != http.StatusAccepted || !strings.Contains(rec.Body.String(), `"waiting_for_document":true`) {
		t.Fatalf("start: %d %s", rec.Code, rec.Body)
	}
	calls := e.ai.received()
	if last := calls[len(calls)-1]; last.Path != "/internal/replay" || last.Body["step_id"] != step1 || last.Token != testInternalToken {
		t.Errorf("AI call = %+v", last)
	}
	ev := e.store.audit[len(e.store.audit)-1]
	if ev.Action != actReplayRequested || deref(ev.TargetID) != doc || ev.Details["step_id"] != step1 {
		t.Errorf("audit = %+v", ev)
	}

	// Polling while it waits writes no audit row: nothing is shown yet.
	n := len(e.store.audit)
	rec = e.do(http.MethodGet, path+"?step="+step1, auth, nil, "")
	if rec.Code != http.StatusOK || len(e.store.audit) != n {
		t.Fatalf("poll: %d %s, %d audit rows written", rec.Code, rec.Body, len(e.store.audit)-n)
	}
	status = "done"
	rec = e.do(http.MethodGet, path+"?step="+step1, auth, nil, "")
	var st replayState
	if err := json.Unmarshal(rec.Body.Bytes(), &st); err != nil || st.Status != "done" || len(st.Result) == 0 {
		t.Fatalf("done: %d %s", rec.Code, rec.Body)
	}
	if ev := e.store.audit[len(e.store.audit)-1]; ev.Action != actReplayViewed || ev.Details["step_id"] != step1 {
		t.Errorf("read audit = %+v", ev)
	}
}

func TestOnlyAReplayableStepOfTheDocumentIsReplayed(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	doc := e.store.addDocument(p, me, "a.pdf")
	other := e.store.addDocument(p, me, "b.pdf")
	addTrace(e, doc)
	before := len(e.ai.received())
	for name, c := range map[string]struct {
		doc  string
		body map[string]any
		want int
	}{
		"not a uuid":          {doc, map[string]any{"step_id": "x"}, http.StatusBadRequest},
		"another document's":  {other, map[string]any{"step_id": step1}, http.StatusNotFound},
		"a step not replayed": {doc, map[string]any{"step_id": step2}, http.StatusConflict},
		"no such step":        {doc, map[string]any{"step_id": run1}, http.StatusNotFound},
	} {
		rec := e.sendJSON(http.MethodPost, "/documents/"+c.doc+"/trace/replay", auth, c.body)
		if rec.Code != c.want {
			t.Errorf("%s: status = %d, want %d", name, rec.Code, c.want)
		}
	}
	if len(e.ai.received()) != before {
		t.Error("the AI service was asked to replay a step that isn't replayable here")
	}
	e.ai.respond = func(path string, _ []byte) (int, []byte) {
		return http.StatusNotFound, []byte(`{"detail":"no replay of this step"}`)
	}
	if rec := e.do(http.MethodGet, "/documents/"+doc+"/trace/replay?step="+step1, auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("no replay asked for: %d", rec.Code)
	}
}
