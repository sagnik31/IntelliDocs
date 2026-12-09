package desktop

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeWindow records what the shell shows in it.
type fakeWindow struct {
	mu        sync.Mutex
	shown     []string
	raised    int
	canRaise  bool
	closedYet bool
}

func (w *fakeWindow) Navigate(u string) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.shown = append(w.shown, u)
}
func (w *fakeWindow) Raise() bool {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.canRaise {
		w.raised++
	}
	return w.canRaise
}
func (w *fakeWindow) Close() { w.closedYet = true }

func (w *fakeWindow) last() string {
	w.mu.Lock()
	defer w.mu.Unlock()
	if len(w.shown) == 0 {
		return ""
	}
	return w.shown[len(w.shown)-1]
}

func testShell(win *fakeWindow, mintErr error) (*Shell, *[]string) {
	var minted []string
	s := &Shell{Win: win, StatusURL: func() string { return "http://127.0.0.1:9/start/key" },
		Mint: func(_ context.Context, path string) (string, error) {
			minted = append(minted, path)
			if mintErr != nil {
				return "", mintErr
			}
			return "http://127.0.0.1:8" + path + "#launch=tok", nil
		}}
	return s, &minted
}

func TestShellOpensTheAppSignedInOrTheStatusPage(t *testing.T) {
	win := &fakeWindow{}
	s, minted := testShell(win, nil)
	s.OpenApp(context.Background(), "")
	if win.last() != "http://127.0.0.1:8/#launch=tok" {
		t.Fatalf("showed %q", win.last())
	}
	s.OpenApp(context.Background(), "/documents?attention=1")
	if win.last() != "http://127.0.0.1:8/documents?attention=1#launch=tok" {
		t.Fatalf("showed %q", win.last())
	}
	if strings.Join(*minted, ",") != "/,/documents?attention=1" {
		t.Fatalf("minted for %v", *minted)
	}

	down := &fakeWindow{}
	s, _ = testShell(down, errors.New("api down"))
	s.OpenApp(context.Background(), "/patients")
	if down.last() != "http://127.0.0.1:9/start/key" {
		t.Fatalf("with the API down showed %q, not the status page", down.last())
	}
}

func TestShellBringRaisesTheWindowOrOpensTheApp(t *testing.T) {
	// Nothing shown yet: a second start opens the app.
	win := &fakeWindow{canRaise: true}
	s, _ := testShell(win, nil)
	s.Bring(context.Background(), "")
	if win.raised != 0 || win.last() != "http://127.0.0.1:8/#launch=tok" {
		t.Fatalf("raised %d, showed %q", win.raised, win.last())
	}
	// Then it only raises what is there, with no new token.
	s.Bring(context.Background(), "")
	if win.raised != 1 || len(win.shown) != 1 {
		t.Fatalf("raised %d, showed %v", win.raised, win.shown)
	}
	// A page to show (a notification's click) opens it, signed in.
	s.Bring(context.Background(), "/insights/d1")
	if win.last() != "http://127.0.0.1:8/insights/d1#launch=tok" {
		t.Fatalf("showed %q", win.last())
	}
	// A browser tab can't be raised: the app is opened again.
	tab := &fakeWindow{}
	s, _ = testShell(tab, nil)
	s.OpenStatus()
	s.Bring(context.Background(), "")
	if len(tab.shown) != 2 || tab.last() != "http://127.0.0.1:8/#launch=tok" {
		t.Fatalf("showed %v", tab.shown)
	}
}

func TestShellSignsInAgainOnlyForTheAppsOwnPage(t *testing.T) {
	win := &fakeWindow{}
	s, minted := testShell(win, nil)
	app := "http://127.0.0.1:8"
	s.OnMessage(context.Background(), "https://example.com/x", app, SignInMessage+" /patients")
	s.OnMessage(context.Background(), "http://127.0.0.1:9/", app, SignInMessage)
	s.OnMessage(context.Background(), app+"/patients", app, "something else")
	if len(win.shown) != 0 {
		t.Fatalf("showed %v for a message it should ignore", win.shown)
	}
	s.OnMessage(context.Background(), app+"/patients/p1", app, SignInMessage+" /patients/p1")
	if win.last() != app+"/patients/p1#launch=tok" {
		t.Fatalf("showed %q", win.last())
	}
	s.OnMessage(context.Background(), app+"/x", app, SignInMessage+" //evil.example")
	if (*minted)[len(*minted)-1] != "/" {
		t.Fatalf("minted for %v", *minted)
	}
}

func TestTheAppsPageMayAskForTheStatusPage(t *testing.T) {
	win := &fakeWindow{}
	s, _ := testShell(win, nil)
	app := "http://127.0.0.1:8"
	s.OnMessage(context.Background(), "https://example.com/x", app, StatusMessage)
	if len(win.shown) != 0 {
		t.Fatalf("another site opened %v", win.shown)
	}
	s.OnMessage(context.Background(), app+"/settings", app, StatusMessage)
	if win.last() != s.StatusURL() {
		t.Fatalf("showed %q", win.last())
	}
}

func TestAppPath(t *testing.T) {
	for in, want := range map[string]string{
		"": "/", "/": "/", "/patients/p1": "/patients/p1", "/documents?status=failed": "/documents?status=failed",
		"/x#launch=old": "/x", "//evil.example": "/", `/\evil`: "/", "https://evil.example/": "/",
		"patients": "/", "/a b": "/", "/a\nb": "/", "/" + strings.Repeat("a", 600): "/",
	} {
		if got := AppPath(in); got != want {
			t.Errorf("AppPath(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestInWindowKeepsOnlyTheAppAndTheStatusPage(t *testing.T) {
	origins := Origins(58080, 58090, 0)
	if len(origins) != 4 {
		t.Fatalf("origins %v", origins)
	}
	for u, want := range map[string]bool{
		"http://127.0.0.1:58080/patients":                 true,
		"http://localhost:58080/#launch=x":                true,
		"http://127.0.0.1:58090/start/key":                true,
		"about:blank":                                     true,
		"blob:http://127.0.0.1:58080/4f1c":                true,
		"blob:https://example.com/4f1c":                   false,
		"http://127.0.0.1:58081/":                         false,
		"https://127.0.0.1:58080/":                        false,
		"https://ollama.com/download":                     false,
		"http://127.0.0.1.evil.example:58080/":            false,
		"file:///C:/Users/x/AppData/Local/IntelliDocs/pg": false,
		"javascript:alert(1)":                             false,
		"data:text/html,<p>x</p>":                         false,
		"http://user@127.0.0.1:58080@evil.example:80/":    false,
	} {
		if got := InWindow(u, origins); got != want {
			t.Errorf("InWindow(%q) = %v, want %v", u, got, want)
		}
	}
}

func TestExternalOpensOnlyWebAndMailLinks(t *testing.T) {
	for u, want := range map[string]bool{
		"https://ollama.com/download": true, "http://example.com": true, "mailto:x@example.com": true,
		"file:///C:/Windows/System32/calc.exe": false, "ms-settings:privacy": false, "javascript:alert(1)": false,
		"https://": false, "": false, "\\\\server\\share": false,
	} {
		if got := External(u); got != want {
			t.Errorf("External(%q) = %v, want %v", u, got, want)
		}
	}
}

func TestStatusPageShowAsksTheWindowForward(t *testing.T) {
	s, _ := statusPage(t)
	got := make(chan string, 2)
	s.OnShow = func(path string) { got <- path }
	st := State{StatusPort: s.Port(), StatusKey: s.Key}
	if err := ShowRunning(context.Background(), st, ""); err != nil {
		t.Fatal(err)
	}
	if p := <-got; p != "" {
		t.Fatalf("path %q", p)
	}
	if err := ShowRunning(context.Background(), st, "//evil.example"); err != nil {
		t.Fatal(err)
	}
	if p := <-got; p != "/" {
		t.Fatalf("path %q, want it cleaned to /", p)
	}
	// Another program, without the key, can't.
	if err := ShowRunning(context.Background(), State{StatusPort: s.Port(), StatusKey: "guess"}, ""); err == nil {
		t.Fatal("shown without the key")
	}
	select {
	case p := <-got:
		t.Fatalf("shown %q without the key", p)
	case <-time.After(50 * time.Millisecond):
	}
	if err := ShowRunning(context.Background(), State{}, ""); err == nil {
		t.Fatal("no status page, no error")
	}
}

func TestMintLaunchURLForAPage(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"token":"abc"}`))
	}))
	defer srv.Close()
	port := srv.Listener.Addr().(*net.TCPAddr).Port
	u, err := MintLaunchURLFor(context.Background(), srv.Client(), port, "itok", "/insights/d1")
	if err != nil || !strings.HasSuffix(u, "/insights/d1#launch=abc") {
		t.Fatalf("url %q, %v", u, err)
	}
	u, _ = MintLaunchURLFor(context.Background(), srv.Client(), port, "itok", "https://evil.example/")
	if !strings.HasSuffix(u, ":"+itoaPort(port)+"/#launch=abc") {
		t.Fatalf("url %q", u)
	}
}

func itoaPort(p int) string { return strings.TrimPrefix(Origins(p)[0], "http://127.0.0.1:") }

func TestClearWebViewEnv(t *testing.T) {
	t.Setenv("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--remote-debugging-port=9222")
	t.Setenv("webview2_user_data_folder", `C:\elsewhere`)
	t.Setenv("INTELLIDOCS_KEEP_ME", "1")
	ClearWebViewEnv()
	for _, k := range []string{"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "webview2_user_data_folder"} {
		if v, ok := os.LookupEnv(k); ok {
			t.Errorf("%s still set: %q", k, v)
		}
	}
	if v, _ := os.LookupEnv("INTELLIDOCS_KEEP_ME"); v != "1" {
		t.Error("cleared an unrelated variable")
	}
}
