package desktop

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"testing"
	"time"
)

type fakeEvents struct {
	sinces  []time.Time
	answers [][]DocumentEvent
	nows    []time.Time
	err     error
	shown   []Toast
}

func (f *fakeEvents) fetch(_ context.Context, since time.Time) ([]DocumentEvent, time.Time, error) {
	f.sinces = append(f.sinces, since)
	if f.err != nil {
		return nil, time.Time{}, f.err
	}
	i := len(f.sinces) - 1
	return f.answers[i], f.nows[i], nil
}

func (f *fakeEvents) notifier() *Notifier {
	return &Notifier{Fetch: f.fetch, Show: func(t Toast) error { f.shown = append(f.shown, t); return nil }}
}

func TestTheNotifierAnnouncesEachEndedDocumentOnceAndNothingFromBeforeItStarted(t *testing.T) {
	t0 := time.Date(2026, 12, 1, 9, 0, 0, 0, time.UTC)
	ev := func(id, status string, at time.Duration) DocumentEvent {
		return DocumentEvent{DocumentID: id, Status: status, At: t0.Add(at)}
	}
	f := &fakeEvents{
		answers: [][]DocumentEvent{
			nil,
			{ev("old", "failed", -time.Second), ev("a", "checks_passed", time.Second)},
			// The overlap brings a back; b is new; a's status changed.
			{ev("a", "checks_passed", time.Second), ev("b", "needs_review", 6*time.Second)},
			{ev("a", "checks_passed", time.Second), ev("b", "needs_review", 6*time.Second)},
			{ev("b", "failed", 12*time.Second)},
		},
		nows: []time.Time{t0, t0.Add(5 * time.Second), t0.Add(10 * time.Second), t0.Add(15 * time.Second), t0.Add(20 * time.Second)},
	}
	n := f.notifier()
	for range f.answers {
		n.Poll(context.Background())
	}
	if !f.sinces[0].IsZero() || !f.sinces[1].Equal(t0.Add(-notifyOverlap)) || !f.sinces[2].Equal(t0.Add(5*time.Second-notifyOverlap)) {
		t.Fatalf("asked since %v", f.sinces)
	}
	if len(f.shown) != 3 {
		t.Fatalf("shown = %+v", f.shown)
	}
	if f.shown[0].Path != "/documents/a" || !strings.Contains(f.shown[0].Text, "passed every check, not read by a person") {
		t.Errorf("first = %+v", f.shown[0])
	}
	if f.shown[1].Path != "/documents/b" || !strings.Contains(f.shown[1].Text, "needs a review") {
		t.Errorf("second = %+v", f.shown[1])
	}
	if !strings.Contains(f.shown[2].Text, "couldn't be read") {
		t.Errorf("third = %+v", f.shown[2])
	}
}

// A document processed again that ends in the same status is announced
// again; the same ending, returned by overlapping asks, only once.
func TestAReprocessedDocumentIsAnnouncedAgainInTheSameStatus(t *testing.T) {
	t0 := time.Date(2026, 12, 1, 9, 0, 0, 0, time.UTC)
	ev := func(at time.Duration) DocumentEvent {
		return DocumentEvent{DocumentID: "a", Status: "needs_review", At: t0.Add(at)}
	}
	f := &fakeEvents{
		answers: [][]DocumentEvent{nil, {ev(time.Second)}, {ev(time.Second)}, {ev(7 * time.Second)}, {ev(7 * time.Second)}},
		nows:    []time.Time{t0, t0.Add(5 * time.Second), t0.Add(6 * time.Second), t0.Add(10 * time.Second), t0.Add(15 * time.Second)},
	}
	n := f.notifier()
	for range f.answers {
		n.Poll(context.Background())
	}
	if len(f.shown) != 2 {
		t.Fatalf("shown %d toasts, want one for each run: %+v", len(f.shown), f.shown)
	}
}

func TestTheNotifierKeepsQuietWhileTheAPIIsDown(t *testing.T) {
	var logged int
	f := &fakeEvents{err: errors.New("connection refused")}
	n := f.notifier()
	n.Log = func(string, ...any) { logged++ }
	n.Poll(context.Background())
	n.Poll(context.Background())
	if logged != 1 || len(f.shown) != 0 {
		t.Fatalf("logged %d, shown %v", logged, f.shown)
	}
}

func TestAToastCountsDocumentsAndNamesNone(t *testing.T) {
	if _, ok := ToastFor(nil); ok {
		t.Fatal("a toast for nothing")
	}
	many := []DocumentEvent{{DocumentID: "doc-0001", Status: "needs_review"}, {DocumentID: "doc-0002", Status: "needs_review"},
		{DocumentID: "doc-0003", Status: "failed"}}
	toast, _ := ToastFor(many)
	if toast.Title != "IntelliDocs: 3 documents done" || toast.Path != "/documents?attention=1" ||
		toast.Text != "2 documents need a review: some values were flagged. 1 document couldn't be read. Try again from the document." {
		t.Fatalf("toast = %+v", toast)
	}
	toast, _ = ToastFor(append(many, DocumentEvent{DocumentID: "doc-0004", Status: "checks_passed"}))
	if toast.Path != "/documents" || !strings.HasPrefix(toast.Text, "1 document passed every check") {
		t.Fatalf("toast = %+v", toast)
	}
	for _, id := range []string{"doc-0001", "doc-0002", "doc-0003", "doc-0004"} {
		if strings.Contains(toast.Text, id) || strings.Contains(toast.Title, id) {
			t.Fatalf("the text names a document: %+v", toast)
		}
	}
}

func TestAClickOpensOnlyAPageOfTheApp(t *testing.T) {
	for _, path := range []string{"/insights/a", "/documents?attention=1"} {
		got, ok := PathFromURI(ClickURI(path))
		if !ok || got != path {
			t.Errorf("%s: %q %v", path, got, ok)
		}
	}
	for arg, want := range map[string]string{
		"intellidocs:open?path=//evil.example": "/",
		"INTELLIDOCS:open?path=https://x":      "/",
		"intellidocs:open":                     "/",
	} {
		if got, ok := PathFromURI(arg); !ok || got != want {
			t.Errorf("%s: %q %v", arg, got, ok)
		}
	}
	for _, arg := range []string{"--open", "http://127.0.0.1/x", "intellidocs:replay?path=/x", "/insights/a"} {
		if _, ok := PathFromURI(arg); ok {
			t.Errorf("%s was taken for a click", arg)
		}
	}
}

func TestTheToastScriptQuotesItsText(t *testing.T) {
	s := ToastScript(AppID, Toast{Title: "it's <b>", Text: "a & b", Path: "/insights/a"})
	if !strings.Contains(s, "it&#39;s &lt;b&gt;") || strings.Count(s, "'") != 6 || !strings.Contains(s, "a &amp; b") ||
		!strings.Contains(s, `launch="intellidocs:open?path=%2Finsights%2Fa"`) ||
		!strings.Contains(s, "CreateToastNotifier('IntelliDocs.Desktop')") {
		t.Fatalf("script:\n%s", s)
	}
}

func TestFetchEventsAsksTheAPIWithTheInternalToken(t *testing.T) {
	since := time.Date(2026, 12, 1, 9, 0, 0, 0, time.UTC)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/internal/desktop/document-events" || r.Header.Get("X-Internal-Token") != "tok" {
			http.Error(w, "no", http.StatusUnauthorized)
			return
		}
		if got, _ := time.Parse(time.RFC3339Nano, r.URL.Query().Get("since")); !got.Equal(since) {
			http.Error(w, "since", http.StatusBadRequest)
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"events": []map[string]any{{"document_id": "a", "status": "failed", "at": since.Add(time.Second)}},
			"now":    since.Add(time.Minute),
		})
	}))
	defer srv.Close()
	u, _ := url.Parse(srv.URL)
	port, _ := strconv.Atoi(u.Port())
	events, now, err := FetchEvents(context.Background(), srv.Client(), port, "tok", since)
	if err != nil || len(events) != 1 || events[0].DocumentID != "a" || !now.Equal(since.Add(time.Minute)) {
		t.Fatalf("%v %v %v", events, now, err)
	}
	if _, _, err := FetchEvents(context.Background(), srv.Client(), port, "wrong", since); err == nil {
		t.Fatal("a refused ask is no error")
	}
}
