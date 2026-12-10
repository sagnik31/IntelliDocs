package trace

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
)

type fakeSpanStore struct {
	spans []StoredSpan
	err   error
}

func (f *fakeSpanStore) InsertSpans(_ context.Context, spans []StoredSpan) error {
	f.spans = append(f.spans, spans...)
	return f.err
}

// serve answers one request as the server does, for an organisation, and
// returns the spans it ended.
func serve(method, pattern, path string, status int) []*Span {
	rec := &recorder{}
	tr := New(rec)
	mux := http.NewServeMux()
	mux.HandleFunc(pattern, func(w http.ResponseWriter, r *http.Request) {
		SetOrg(r.Context(), "org-1")
		_, call := tr.Start(r.Context(), "POST /internal/x/6f55a263-4d69-45e2-a802-7c5456864d46", KindClient)
		call.Set("http.route", "/internal/x/6f55a263-4d69-45e2-a802-7c5456864d46")
		call.Set("question", "never kept")
		tr.End(call)
		w.WriteHeader(status)
	})
	Middleware(tr, Route(mux)).ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(method, path, nil))
	return rec.spans
}

func TestARequestAndItsCallAreStoredWithoutIDsInTheirRoutes(t *testing.T) {
	f := &fakeSpanStore{}
	if err := (&DatabaseSink{Store: f}).Write(serve("POST", "/documents/", "/documents/x", 202)); err != nil {
		t.Fatal(err)
	}
	if len(f.spans) != 2 || f.spans[0].OrgID != "org-1" || f.spans[0].Name != "POST /internal/x/{id}" ||
		f.spans[0].Attributes["http.route"] != "/internal/x/{id}" || f.spans[1].Name != "POST /documents/" {
		t.Errorf("stored = %+v", f.spans)
	}
	for _, s := range f.spans {
		for k := range s.Attributes {
			if !AllowedAttributes[k] {
				t.Errorf("attribute %q stored", k)
			}
		}
	}
}

func TestAPolledReadIsStoredOnlyWhenItFails(t *testing.T) {
	f := &fakeSpanStore{}
	sink := &DatabaseSink{Store: f}
	_ = sink.Write(serve("GET", "/documents/", "/documents/x", 200))
	if len(f.spans) != 0 {
		t.Errorf("a polled read stored %+v", f.spans)
	}
	_ = sink.Write(serve("GET", "/documents/", "/documents/x", 500))
	if len(f.spans) != 1 || !f.spans[0].Failed || f.spans[0].Kind != "server" {
		t.Errorf("a failed read stored %+v", f.spans)
	}
}

func TestASpanWithNoOrganisationIsNotStored(t *testing.T) {
	f := &fakeSpanStore{}
	tr := New(nil)
	_, s := tr.Start(context.Background(), "GET /x", KindServer)
	if err := (&DatabaseSink{Store: f}).Write([]*Span{s}); err != nil || f.spans != nil {
		t.Errorf("stored %+v, %v", f.spans, err)
	}
}

func TestAFailingDatabaseIsCountedAndFailsNoRequest(t *testing.T) {
	q := NewQueue(10, &DatabaseSink{Store: &fakeSpanStore{err: errors.New("down")}})
	for _, s := range serve("POST", "/x", "/x", 200) {
		q.Export(s)
	}
	q.Close()
	if q.Failed() == 0 {
		t.Error("the failed write was not counted")
	}
}
