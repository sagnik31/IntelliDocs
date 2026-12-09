package desktop

import (
	"context"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"net/http"
	"net/url"
	"strings"
	"time"
)

// Notifications: the launcher asks the API every few seconds which
// documents finished, failed or need attention, and shows one Windows
// notification for each batch. A notification names no patient and no
// document, since Windows keeps them in a history of its own outside the
// data folder: it says what happened and to how many documents. Clicking
// it opens the document (or the documents list) in the window. See
// docs/adr/0014-desktop-release.md (a notification when a document is
// done).

// AppID is the AppUserModelID of IntelliDocs's Start menu shortcut
// (packaging/windows/intellidocs.iss). Windows shows a desktop program's
// notifications only under the id of one of its shortcuts.
const AppID = "IntelliDocs.Desktop"

// URIScheme is the address a notification's click opens
// (intellidocs:open?path=/documents/<id>); the installer registers it to start
// intellidocs.exe, which passes the path to the running launcher as a second
// start does.
const URIScheme = "intellidocs"

// NotifyEvery is how often the launcher asks for finished documents.
const NotifyEvery = 5 * time.Second

// notifyOverlap is how far back each ask reaches before the last answer's
// time, so a document whose transaction began before that time but ended
// after it is still seen; the ones already shown are skipped.
const notifyOverlap = 2 * time.Minute

// DocumentEvent is a document whose processing ended: an id, a status and
// when, as the API's /internal/desktop/document-events answers. The time is
// when that run ended, so a document and a time name one ending.
type DocumentEvent struct {
	DocumentID string    `json:"document_id"`
	Status     string    `json:"status"`
	At         time.Time `json:"at"`
}

// Toast is one notification: two lines of text and the page of the app a
// click shows.
type Toast struct {
	Title, Text, Path string
}

// FetchEvents asks the API for the documents whose processing ended after
// since (none when since is zero) and the time to ask from next.
func FetchEvents(ctx context.Context, client *http.Client, port int, internalToken string, since time.Time) ([]DocumentEvent, time.Time, error) {
	u := fmt.Sprintf("http://127.0.0.1:%d/api/internal/desktop/document-events", port)
	if !since.IsZero() {
		u += "?since=" + url.QueryEscape(since.UTC().Format(time.RFC3339Nano))
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, u, nil)
	if err != nil {
		return nil, time.Time{}, err
	}
	req.Header.Set("X-Internal-Token", internalToken)
	resp, err := client.Do(req)
	if err != nil {
		return nil, time.Time{}, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, time.Time{}, fmt.Errorf("document events: %s", resp.Status)
	}
	var out struct {
		Events []DocumentEvent `json:"events"`
		Now    time.Time       `json:"now"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return nil, time.Time{}, err
	}
	return out.Events, out.Now, nil
}

// Notifier turns the API's document events into notifications.
type Notifier struct {
	// Fetch is FetchEvents bound to the running API.
	Fetch func(ctx context.Context, since time.Time) ([]DocumentEvent, time.Time, error)
	// Show shows one notification.
	Show func(Toast) error
	Log  func(format string, args ...any)

	started bool
	start   time.Time // the first answer's time: nothing before it is shown
	next    time.Time
	shown   map[string]time.Time // document id -> when the ending last shown happened
	failing bool
}

func (n *Notifier) logf(format string, args ...any) {
	if n.Log != nil {
		n.Log(format, args...)
	}
}

// Poll asks once and shows a notification when documents ended since the
// last ask. The first ask only learns the time: documents that ended
// before IntelliDocs started are not announced.
func (n *Notifier) Poll(ctx context.Context) {
	since := time.Time{}
	if n.started {
		since = n.next.Add(-notifyOverlap)
	}
	events, now, err := n.Fetch(ctx, since)
	if err != nil {
		if !n.failing {
			n.logf("notifications: %v", err)
		}
		n.failing = true
		return
	}
	n.failing = false
	if !n.started {
		n.started, n.start, n.next = true, now, now
		n.shown = map[string]time.Time{}
		return
	}
	if now.After(n.next) {
		n.next = now
	}
	var fresh []DocumentEvent
	for _, e := range events {
		// Keyed by the ending's time, not its status: a document processed
		// again that ends as it did before is a new ending to announce.
		if !e.At.After(n.start) || n.shown[e.DocumentID].Equal(e.At) {
			continue
		}
		n.shown[e.DocumentID] = e.At
		fresh = append(fresh, e)
	}
	if len(n.shown) > 10000 {
		// Only the overlap needs remembering; start again from this answer.
		n.shown = map[string]time.Time{}
		n.start = now
	}
	t, ok := ToastFor(fresh)
	if !ok {
		return
	}
	if err := n.Show(t); err != nil {
		n.logf("notification: %v", err)
	}
}

// Run polls every interval until ctx ends.
func (n *Notifier) Run(ctx context.Context, every time.Duration) {
	tick := time.NewTicker(every)
	defer tick.Stop()
	for {
		n.Poll(ctx)
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
	}
}

func documents(n int) string {
	if n == 1 {
		return "1 document"
	}
	return fmt.Sprintf("%d documents", n)
}

// ToastFor is the notification for documents that ended: counts by what
// happened, never a name. A click opens the document when there is one,
// the needs-attention list when every one needs attention, and the
// documents list otherwise. ok is false when there is nothing to say.
func ToastFor(events []DocumentEvent) (Toast, bool) {
	if len(events) == 0 {
		return Toast{}, false
	}
	counts := map[string]int{}
	for _, e := range events {
		counts[e.Status]++
	}
	var lines []string
	if c := counts["checks_passed"]; c > 0 {
		lines = append(lines, documents(c)+" passed every check, not read by a person.")
	}
	if c := counts["needs_review"]; c > 0 {
		verb := "need"
		if c == 1 {
			verb = "needs"
		}
		lines = append(lines, fmt.Sprintf("%s %s a review: some values were flagged.", documents(c), verb))
	}
	if c := counts["failed"]; c > 0 {
		lines = append(lines, documents(c)+" couldn't be read. Try again from the document.")
	}
	t := Toast{Title: "IntelliDocs: " + documents(len(events)) + " done", Text: strings.Join(lines, " ")}
	switch {
	case len(events) == 1:
		t.Path = "/documents/" + url.PathEscape(events[0].DocumentID)
	case counts["checks_passed"] == 0:
		t.Path = "/documents?attention=1"
	default:
		t.Path = "/documents"
	}
	return t, true
}

// ClickURI is the address a notification's click opens.
func ClickURI(path string) string {
	return URIScheme + ":open?path=" + url.QueryEscape(path)
}

// PathFromURI reads a notification's click (intellidocs:open?path=...) as a
// page of the app, through AppPath. ok is false for anything that isn't
// one, so intellidocs.exe treats it as a bad argument.
func PathFromURI(arg string) (string, bool) {
	u, err := url.Parse(arg)
	if err != nil || !strings.EqualFold(u.Scheme, URIScheme) || u.Opaque != "open" {
		return "", false
	}
	return AppPath(u.Query().Get("path")), true
}

// ToastXML is the notification's Windows toast document: the two lines and
// a click that opens ClickURI(path) (protocol activation, so no COM server
// is needed).
func ToastXML(t Toast) string {
	esc := func(s string) string {
		var b strings.Builder
		_ = xml.EscapeText(&b, []byte(s))
		return b.String()
	}
	return `<toast activationType="protocol" launch="` + esc(ClickURI(t.Path)) + `">` +
		`<visual><binding template="ToastGeneric">` +
		`<text>` + esc(t.Title) + `</text><text>` + esc(t.Text) + `</text>` +
		`</binding></visual></toast>`
}

// ToastScript is the Windows PowerShell script that shows t under appID,
// through the WinRT notification API, read from standard input so nothing
// is on a command line. The document is passed as a single-quoted string,
// with its quotes doubled.
func ToastScript(appID string, t Toast) string {
	q := func(s string) string { return "'" + strings.ReplaceAll(s, "'", "''") + "'" }
	return strings.Join([]string{
		`$ErrorActionPreference = 'Stop'`,
		`[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]`,
		`[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]`,
		`$xml = New-Object Windows.Data.Xml.Dom.XmlDocument`,
		`$xml.LoadXml(` + q(ToastXML(t)) + `)`,
		`$toast = New-Object Windows.UI.Notifications.ToastNotification $xml`,
		`[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier(` + q(appID) + `).Show($toast)`,
		``,
	}, "\r\n")
}
