package desktop

import (
	"context"
	"log"
	"net/url"
	"strconv"
	"strings"
	"sync"
)

// Window is the app's own window. On Windows it is a WebView2 window
// (package desktop/webview); where WebView2 can't run, BrowserWindow opens
// the default browser instead, as the first release did. The launcher's
// tests use a fake. See docs/adr/0014-desktop-release.md: the app opens in
// a window of its own, and closing it leaves IntelliDocs running in the tray.
type Window interface {
	// Navigate shows url in the window and brings the window forward.
	Navigate(url string)
	// Raise brings the window forward as it is. It returns false when it
	// can't (a browser tab), so the caller opens the address again.
	Raise() bool
	// Close destroys the window, at Quit.
	Close()
}

// BrowserWindow opens every address in the default browser: the fallback
// when the WebView2 runtime is missing, and what --no-browser replaces with
// a log line.
type BrowserWindow struct {
	Open func(string) error
}

func (b BrowserWindow) Navigate(u string) {
	if b.Open != nil {
		_ = b.Open(u)
	}
}
func (BrowserWindow) Raise() bool { return false }
func (BrowserWindow) Close()      {}

// SignInMessage is what the app's page posts to the window
// (chrome.webview.postMessage) when its session has ended: the launcher
// signs the window in again and shows the path that follows it. A page
// can't mint a launch token itself, since that route takes the internal
// token.
const SignInMessage = "intellidocs:sign-in"

// StatusMessage is what the app's page posts to show the launcher's status
// page (backups, models, Quit), whose address and key only the launcher
// knows.
const StatusMessage = "intellidocs:status"

// UpdatesMessage is what Settings' Check for updates posts: the launcher
// checks for an update and shows the status page's Updates section
// (docs/adr/0016-updates-from-the-app.md).
const UpdatesMessage = "intellidocs:updates"

// Shell decides what the window shows: the app signed in, or the
// launcher's status page.
type Shell struct {
	Win Window
	// Mint returns the app's address for path with a fresh launch token.
	Mint func(ctx context.Context, path string) (string, error)
	// StatusURL is the status page's address, which also gives the window
	// the page's cookie.
	StatusURL func() string
	// CheckUpdates starts a check for updates (UpdatesMessage); nil shows
	// the Updates section without one.
	CheckUpdates func()
	Log          *log.Logger

	mu    sync.Mutex
	shown bool // the window has shown something, so Raise has a page to raise
}

func (s *Shell) logf(format string, args ...any) {
	if s.Log != nil {
		s.Log.Printf(format, args...)
	}
}

func (s *Shell) navigate(u string) {
	s.mu.Lock()
	s.shown = true
	s.mu.Unlock()
	s.Win.Navigate(u)
}

// OpenApp signs the window in and shows path (the start page when empty),
// or the status page when the app can't be reached.
func (s *Shell) OpenApp(ctx context.Context, path string) {
	u, err := s.Mint(ctx, AppPath(path))
	if err != nil {
		s.logf("launch token: %v; showing the status page", err)
		s.OpenStatus()
		return
	}
	s.navigate(u)
}

// OpenStatus shows the launcher's status page.
func (s *Shell) OpenStatus() { s.navigate(s.StatusURL()) }

// Bring answers a second start of IntelliDocs, or a notification's click:
// with a path it shows that page, signed in; without one it brings the
// window forward as it is, or opens the app when there is nothing to
// raise.
func (s *Shell) Bring(ctx context.Context, path string) {
	s.mu.Lock()
	shown := s.shown
	s.mu.Unlock()
	if path == "" && shown && s.Win.Raise() {
		return
	}
	s.OpenApp(ctx, path)
}

// OnMessage handles a message a page in the window posted. Only the app's
// own pages (appOrigin) may ask to be signed in again or for the status
// page; anything else is ignored.
func (s *Shell) OnMessage(ctx context.Context, source, appOrigin, msg string) {
	if !sameOrigin(source, appOrigin) {
		return
	}
	if msg == SignInMessage || strings.HasPrefix(msg, SignInMessage+" ") {
		s.logf("the app's session ended; signing the window in again")
		s.OpenApp(ctx, strings.TrimSpace(strings.TrimPrefix(msg, SignInMessage)))
	} else if msg == StatusMessage {
		s.OpenStatus()
	} else if msg == UpdatesMessage {
		if s.CheckUpdates != nil {
			s.CheckUpdates()
		}
		// The fragment outlives the status page's redirect from /start/.
		s.navigate(s.StatusURL() + "#updates")
	}
}

// AppPath is a path inside the app for a launch address: "/x", never
// "//host", "/\host" or a full address, at most 512 characters, without a
// fragment (the launch token goes there). Anything else is "/".
func AppPath(p string) string {
	if i := strings.IndexByte(p, '#'); i >= 0 {
		p = p[:i]
	}
	if p == "" || len(p) > 512 || !strings.HasPrefix(p, "/") || strings.HasPrefix(p, "//") ||
		strings.HasPrefix(p, `/\`) || strings.ContainsAny(p, "\r\n\t ") {
		return "/"
	}
	return p
}

// InWindow reports whether the window may show target itself: only the
// app's and the status page's own addresses (origins, as
// "http://127.0.0.1:port"). Every other address opens in the default
// browser (External) or not at all, so no other site ever runs in the
// window that holds the session.
func InWindow(target string, origins []string) bool {
	if target == "about:blank" {
		return true
	}
	// A download the page made itself (blob:http://127.0.0.1:port/id) is
	// the page's own origin's.
	if u, err := url.Parse(target); err == nil && strings.EqualFold(u.Scheme, "blob") {
		target = u.Opaque
	}
	for _, o := range origins {
		if sameOrigin(target, o) {
			return true
		}
	}
	return false
}

// External reports whether target, which the window won't show, may be
// handed to the default browser: web and mail links only, never a file or
// a program's own scheme.
func External(target string) bool {
	u, err := url.Parse(target)
	if err != nil {
		return false
	}
	switch strings.ToLower(u.Scheme) {
	case "http", "https":
		return u.Host != ""
	case "mailto":
		return true
	}
	return false
}

func sameOrigin(a, b string) bool {
	ua, err1 := url.Parse(a)
	ub, err2 := url.Parse(b)
	if err1 != nil || err2 != nil || ua.Host == "" {
		return false
	}
	return strings.EqualFold(ua.Scheme, ub.Scheme) && strings.EqualFold(ua.Host, ub.Host)
}

// Origins are the addresses the window may show for an API port and a
// status-page port: the loopback address and localhost for each.
func Origins(ports ...int) []string {
	var out []string
	for _, p := range ports {
		if p <= 0 {
			continue
		}
		out = append(out, "http://127.0.0.1:"+strconv.Itoa(p), "http://localhost:"+strconv.Itoa(p))
	}
	return out
}
