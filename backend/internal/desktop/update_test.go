package desktop

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestParseAndCompareVersions(t *testing.T) {
	for _, bad := range []string{"dev", "0.0.0-dev", "1.2", "1.2.3.4.5", "v1..3", "2026.12.1-rc1", "a.b.c", ""} {
		if _, ok := ParseVersion(bad); ok {
			t.Errorf("%q parsed", bad)
		}
	}
	v := func(s string) []int {
		out, ok := ParseVersion(s)
		if !ok {
			t.Fatalf("%q didn't parse", s)
		}
		return out
	}
	newer := [][2]string{{"2026.12.7", "2026.12.1"}, {"v2026.12.1.2", "2026.12.1"}, {"2027.1.1", "2026.12.31.9"}, {"2026.12.10", "2026.12.9"}}
	for _, c := range newer {
		if !NewerVersion(v(c[0]), v(c[1])) || NewerVersion(v(c[1]), v(c[0])) {
			t.Errorf("%s should be newer than %s", c[0], c[1])
		}
	}
	if NewerVersion(v("2026.12.1"), v("v2026.12.1")) {
		t.Error("a version is newer than itself")
	}
}

func TestSumFor(t *testing.T) {
	h := strings.Repeat("ab", 32)
	sums := h + "  IntelliDocs-Setup-2026.12.7.exe\r\n" + strings.Repeat("cd", 32) + " *other.exe\n"
	if got, err := SumFor(sums, "IntelliDocs-Setup-2026.12.7.exe"); err != nil || got != h {
		t.Fatalf("%q %v", got, err)
	}
	if got, err := SumFor(sums, "other.exe"); err != nil || got != strings.Repeat("cd", 32) {
		t.Fatalf("%q %v", got, err)
	}
	if _, err := SumFor(sums, "missing.exe"); err == nil {
		t.Fatal("a missing file had a sum")
	}
	if _, err := SumFor("xyz  a.exe\n", "a.exe"); err == nil {
		t.Fatal("an unreadable sum was taken")
	}
}

func TestParsePublicKey(t *testing.T) {
	if _, err := ParsePublicKey("# only comments\n"); err == nil {
		t.Fatal("an empty key file gave a key")
	}
	pub, _, _ := ed25519.GenerateKey(rand.Reader)
	text := "# comment\n" + b64(pub) + "\n"
	if k, err := ParsePublicKey(text); err != nil || !k.Equal(pub) {
		t.Fatalf("%v", err)
	}
	if _, err := ParsePublicKey(text + b64(pub) + "\n"); err == nil {
		t.Fatal("two keys were taken")
	}
}

// releaseServer is GitHub for the tests: the latest release and its files,
// over TLS. Its fields may be changed before a request.
type releaseServer struct {
	mu        sync.Mutex
	srv       *httptest.Server
	status    int // the latest-release answer's status; 0 is 200
	tag       string
	draft     bool
	installer []byte
	sums      string // "" is the right one for installer
	sig       string // "" is a good signature over sums
	noSig     bool
	priv      ed25519.PrivateKey
	gets      []string
	// stall makes the installer's download send its headers and a few
	// bytes, then nothing until the client gives up; stalling is told
	// each time it has sent them.
	stall    atomic.Bool
	stalling chan struct{}
}

func newReleaseServer(t *testing.T) (*releaseServer, ed25519.PublicKey) {
	t.Helper()
	pub, priv, _ := ed25519.GenerateKey(rand.Reader)
	rs := &releaseServer{tag: "v2026.12.7", installer: []byte("MZ the new installer"), priv: priv,
		stalling: make(chan struct{}, 1)}
	rs.srv = httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/dl/installer" && rs.stall.Load() {
			_, _ = w.Write([]byte("MZ"))
			w.(http.Flusher).Flush()
			select {
			case rs.stalling <- struct{}{}:
			default:
			}
			<-r.Context().Done()
			return
		}
		rs.serve(w, r)
	}))
	t.Cleanup(rs.srv.Close)
	return rs, pub
}

func (rs *releaseServer) sumsText() string {
	if rs.sums != "" {
		return rs.sums
	}
	h := sha256.Sum256(rs.installer)
	return hex.EncodeToString(h[:]) + "  " + installerName(strings.TrimPrefix(rs.tag, "v")) + "\n"
}

func (rs *releaseServer) serve(w http.ResponseWriter, r *http.Request) {
	rs.mu.Lock()
	defer rs.mu.Unlock()
	rs.gets = append(rs.gets, r.URL.Path)
	base := rs.srv.URL
	plain := strings.TrimPrefix(rs.tag, "v")
	switch r.URL.Path {
	case "/latest":
		if rs.status != 0 {
			w.WriteHeader(rs.status)
			return
		}
		assets := []releaseAsset{
			{Name: installerName(plain), URL: base + "/dl/installer", Size: int64(len(rs.installer))},
			{Name: sumsName, URL: base + "/dl/sums"},
		}
		if !rs.noSig {
			assets = append(assets, releaseAsset{Name: sigName, URL: base + "/dl/sig"})
		}
		_ = json.NewEncoder(w).Encode(release{Tag: rs.tag, Draft: rs.draft, Page: "https://github.com/x/releases/tag/" + rs.tag, Assets: assets})
	case "/dl/installer":
		_, _ = w.Write(rs.installer)
	case "/dl/sums":
		_, _ = w.Write([]byte(rs.sumsText()))
	case "/dl/sig":
		sig := rs.sig
		if sig == "" {
			sig = SignRelease(rs.priv, []byte(rs.sumsText()))
		}
		_, _ = w.Write([]byte(sig))
	default:
		http.NotFound(w, r)
	}
}

// updateLauncher is a backup-ready launcher at 2026.12.1 that reads
// releases from rs, and records the installer it is handed.
func updateLauncher(t *testing.T, rs *releaseServer, pub ed25519.PublicKey) (*Launcher, *Installer) {
	t.Helper()
	r := &fakeRunner{}
	pgTools(r, nil)
	l, _ := backupLauncher(t, r)
	l.o.Version = "2026.12.1"
	l.o.UpdateURL = rs.srv.URL + "/latest"
	l.o.UpdateKey = pub
	l.o.UpdateClient = rs.srv.Client()
	handed := new(Installer)
	l.o.OnUpdate = func(i Installer) { *handed = i }
	return l, handed
}

func TestCheckUpdateOffersOnlyANewerSignedRelease(t *testing.T) {
	rs, pub := newReleaseServer(t)
	l, _ := updateLauncher(t, rs, pub)
	ctx := context.Background()

	if err := l.CheckUpdate(ctx); err != nil {
		t.Fatal(err)
	}
	u := l.Status().Update
	if u == nil || u.State != "available" || u.Version != "2026.12.7" || u.Bytes != int64(len(rs.installer)) {
		t.Fatalf("%+v", u)
	}

	cases := []struct {
		name  string
		set   func()
		state string
	}{
		{"the same version", func() { rs.tag = "v2026.12.1" }, "up_to_date"},
		{"an older version", func() { rs.tag = "v2026.11.29" }, "up_to_date"},
		{"nothing published", func() { rs.status = http.StatusNotFound }, "up_to_date"},
		{"a draft", func() { rs.draft = true }, "up_to_date"},
		{"a release without a signature", func() { rs.noSig = true }, "failed"},
		{"GitHub failing", func() { rs.status = http.StatusBadGateway }, "failed"},
	}
	for _, c := range cases {
		rs.mu.Lock()
		rs.tag, rs.status, rs.draft, rs.noSig = "v2026.12.7", 0, false, false
		c.set()
		rs.mu.Unlock()
		_ = l.CheckUpdate(ctx)
		if got := l.Status().Update.State; got != c.state {
			t.Errorf("%s: %s, want %s", c.name, got, c.state)
		}
		if c.state != "available" && l.InstallUpdate(ctx) == nil {
			t.Errorf("%s: installed without an update on offer", c.name)
		}
	}
}

func TestADevelopmentBuildOrOneWithoutAKeyNeverAsks(t *testing.T) {
	rs, pub := newReleaseServer(t)
	l, _ := updateLauncher(t, rs, pub)
	l.o.Version = "0.0.0-dev"
	if err := l.CheckUpdate(context.Background()); err == nil || !strings.Contains(err.Error(), "development build") {
		t.Fatalf("%v", err)
	}
	l.o.Version = "2026.12.1"
	l.o.UpdateKey = nil
	saved := updateKeyFile
	updateKeyFile = "# no key"
	t.Cleanup(func() { updateKeyFile = saved })
	if err := l.CheckUpdate(context.Background()); err == nil || !strings.Contains(err.Error(), "without the key") {
		t.Fatalf("%v", err)
	}
	if len(rs.gets) != 0 {
		t.Fatalf("asked GitHub: %v", rs.gets)
	}
}

func TestInstallUpdateChecksBacksUpAndHandsOverTheInstaller(t *testing.T) {
	rs, pub := newReleaseServer(t)
	l, handed := updateLauncher(t, rs, pub)
	ctx := context.Background()
	if err := l.CheckUpdate(ctx); err != nil {
		t.Fatal(err)
	}
	if err := l.InstallUpdate(ctx); err != nil {
		t.Fatal(err)
	}
	want := filepath.Join(l.o.Layout.Updates(), "IntelliDocs-Setup-2026.12.7.exe")
	if handed.Path != want || readFile(t, want) != string(rs.installer) {
		t.Fatalf("handed %+v", *handed)
	}
	if err := handed.Unchanged(); err != nil {
		t.Fatalf("the installer just checked: %v", err)
	}
	backups := ListBackups(l.o.Layout)
	if len(backups) != 1 || backups[0].Reason != "before_update" {
		t.Fatalf("%+v", backups)
	}
	s := l.Status()
	if s.Update.State != "installing" || s.Operation != "" || !strings.Contains(s.Update.Message, backups[0].Name) {
		t.Fatalf("%+v / %q", s.Update, s.Operation)
	}
}

// A download that stalls ends with a clear message, leaves no partial file
// and releases the launcher for a backup.
// manualTimers are downloads' idle timers that run out only when the test
// says, so whether a download stalls doesn't depend on the machine's load.
type manualTimers struct {
	mu    sync.Mutex
	fires []func()
}

type manualTimer struct{}

func (manualTimer) Reset(time.Duration) bool { return true }
func (manualTimer) Stop() bool               { return true }

func (m *manualTimers) start(_ time.Duration, f func()) IdleTimer {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.fires = append(m.fires, f)
	return manualTimer{}
}

// runOutLast runs out the idle timer of the download started last.
func (m *manualTimers) runOutLast() {
	m.mu.Lock()
	f := m.fires[len(m.fires)-1]
	m.mu.Unlock()
	f()
}

func TestAStalledUpdateDownloadGivesUp(t *testing.T) {
	rs, pub := newReleaseServer(t)
	l, handed := updateLauncher(t, rs, pub)
	timers := &manualTimers{}
	l.o.UpdateIdleTimer = timers.start
	ctx := context.Background()
	if err := l.CheckUpdate(ctx); err != nil {
		t.Fatal(err)
	}
	rs.stall.Store(true)

	done := make(chan error, 1)
	go func() { done <- l.InstallUpdate(ctx) }()
	// The installer's download has sent its first bytes and stopped: its
	// idle timer runs out (the checksums' and signature's never do).
	select {
	case <-rs.stalling:
		timers.runOutLast()
	case err := <-done:
		t.Fatalf("ended before the installer's download stalled: %v", err)
	case <-time.After(30 * time.Second):
		t.Fatal("the installer's download never started")
	}
	select {
	case err := <-done:
		if err == nil || !strings.Contains(err.Error(), "downloading the installer: the download stalled") {
			t.Errorf("err = %v, want the installer's download stalled", err)
		}
	case <-time.After(30 * time.Second):
		t.Fatal("a stalled download kept the launcher busy")
	}
	if handed.Path != "" {
		t.Errorf("handed over %+v", *handed)
	}
	entries, _ := os.ReadDir(l.o.Layout.Updates())
	if len(entries) != 0 {
		t.Errorf("left in updates: %v", entries)
	}
	if u := l.Status().Update; u.State != "failed" || !strings.Contains(u.Message, "stalled") {
		t.Errorf("update = %+v", u)
	}
	if _, err := l.BackUp(ctx); err != nil {
		t.Errorf("a backup after the failed update: %v", err)
	}
}

// The whole install has a deadline too, however the bytes trickle in.
func TestAnUpdateDownloadHasAnOverallDeadline(t *testing.T) {
	rs, pub := newReleaseServer(t)
	l, _ := updateLauncher(t, rs, pub)
	l.o.UpdateTimeout = 300 * time.Millisecond
	ctx := context.Background()
	if err := l.CheckUpdate(ctx); err != nil {
		t.Fatal(err)
	}
	rs.stall.Store(true)
	start := time.Now()
	if err := l.InstallUpdate(ctx); err == nil || !strings.Contains(err.Error(), "took longer") {
		t.Errorf("err = %v, want the deadline", err)
	}
	if time.Since(start) > 10*time.Second {
		t.Error("the deadline didn't end the download")
	}
}

func TestAnUpdateThatFailsACheckIsNeverRun(t *testing.T) {
	_, other, _ := ed25519.GenerateKey(rand.Reader)
	cases := []struct {
		name string
		set  func(rs *releaseServer)
		want string
	}{
		{"signed by another key", func(rs *releaseServer) {
			rs.sig = SignRelease(other, []byte(rs.sumsText()))
		}, "isn't signed by this project"},
		{"an unreadable signature", func(rs *releaseServer) { rs.sig = "not base64!" }, "isn't signed by this project"},
		{"an installer that doesn't match", func(rs *releaseServer) {
			rs.sums = strings.Repeat("0", 64) + "  IntelliDocs-Setup-2026.12.7.exe\n"
		}, "doesn't match the signed checksum"},
		{"sums without the installer", func(rs *releaseServer) {
			rs.sums = strings.Repeat("0", 64) + "  something-else.exe\n"
		}, "no checksum"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			rs, pub := newReleaseServer(t)
			l, handed := updateLauncher(t, rs, pub)
			ctx := context.Background()
			if err := l.CheckUpdate(ctx); err != nil {
				t.Fatal(err)
			}
			rs.mu.Lock()
			c.set(rs)
			rs.mu.Unlock()
			err := l.InstallUpdate(ctx)
			if err == nil || !strings.Contains(err.Error(), c.want) {
				t.Fatalf("%v", err)
			}
			if handed.Path != "" {
				t.Fatal("the installer was handed over")
			}
			if n := len(ListBackups(l.o.Layout)); n != 0 {
				t.Fatalf("%d backups", n)
			}
			entries, _ := os.ReadDir(l.o.Layout.Updates())
			if len(entries) != 0 {
				t.Fatalf("left %v", entries)
			}
			s := l.Status()
			if s.Update.State != "failed" || s.Operation != "" || !strings.Contains(s.Update.Message, "wasn't installed") {
				t.Fatalf("%+v %q", s.Update, s.Operation)
			}
		})
	}
}

func TestTheAppsPageMayAskForUpdates(t *testing.T) {
	win := &fakeWindow{}
	s, _ := testShell(win, nil)
	checks := 0
	s.CheckUpdates = func() { checks++ }
	app := "http://127.0.0.1:8"
	s.OnMessage(context.Background(), "https://example.com/", app, UpdatesMessage)
	if checks != 0 || len(win.shown) != 0 {
		t.Fatal("another site asked for a check")
	}
	s.OnMessage(context.Background(), app+"/settings", app, UpdatesMessage)
	if checks != 1 || win.last() != s.StatusURL()+"#updates" {
		t.Fatalf("%d checks, showed %q", checks, win.last())
	}
}

func TestStatusPageUpdates(t *testing.T) {
	s, base := statusPage(t)
	client := cookieClient(t, base, s.Key)
	resp, err := client.Get(base + "/")
	if err != nil {
		t.Fatal(err)
	}
	body := readBody(t, resp)
	if !strings.Contains(body, `id="update-check"`) || strings.Contains(body, `id="update-install"`) {
		t.Fatal("the page should offer a check and no install")
	}
	// Installing before a check finds anything is refused, as is a request
	// without the page's header.
	if code := postJSON(t, client, base+"/update/install", `{"version":"2026.12.7"}`, true); code != http.StatusConflict {
		t.Fatalf("install without a check: %d", code)
	}
	if code := postJSON(t, client, base+"/update/check", `{}`, false); code != http.StatusForbidden {
		t.Fatalf("check without the header: %d", code)
	}
	s.L.setUpdate(Update{State: "available", Version: "2026.12.7", Page: "https://github.com/x"})
	resp, _ = client.Get(base + "/")
	if body := readBody(t, resp); !strings.Contains(body, "Install IntelliDocs 2026.12.7") {
		t.Fatal("an available update isn't offered")
	}
	// The install must name the version the page showed.
	if code := postJSON(t, client, base+"/update/install", `{"version":"2026.12.8"}`, true); code != http.StatusConflict {
		t.Fatalf("install of another version: %d", code)
	}
}

func b64(b []byte) string { return base64.StdEncoding.EncodeToString(b) }

// cookieClient is a client holding the status page's cookie.
func cookieClient(t *testing.T, base, key string) *http.Client {
	t.Helper()
	jar, _ := cookiejar.New(nil)
	c := &http.Client{Jar: jar}
	resp, err := c.Get(base + "/start/" + key)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	return c
}

func readBody(t *testing.T, resp *http.Response) string {
	t.Helper()
	defer resp.Body.Close()
	b, err := io.ReadAll(resp.Body)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func postJSON(t *testing.T, c *http.Client, url, body string, header bool) int {
	t.Helper()
	req, _ := http.NewRequest(http.MethodPost, url, strings.NewReader(body))
	if header {
		req.Header.Set("X-Requested-With", "intellidocs")
	}
	resp, err := c.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	return resp.StatusCode
}

// The launcher stops everything and backs up between checking the
// installer and starting it, which can take minutes: the installer is
// checked again just before it starts, so one changed in the meantime is
// never run.
func TestAnInstallerChangedAfterItsCheckIsNotRun(t *testing.T) {
	rs, pub := newReleaseServer(t)
	l, handed := updateLauncher(t, rs, pub)
	ctx := context.Background()
	if err := l.CheckUpdate(ctx); err != nil {
		t.Fatal(err)
	}
	if err := l.InstallUpdate(ctx); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(handed.Path, []byte("not the release's installer"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := handed.Unchanged(); err == nil {
		t.Fatal("a changed installer passed its second check")
	}
	if err := os.Remove(handed.Path); err != nil {
		t.Fatal(err)
	}
	if err := handed.Unchanged(); err == nil {
		t.Fatal("a missing installer passed its second check")
	}
	if err := (Installer{}).Unchanged(); err == nil {
		t.Fatal("no installer passed")
	}
}
