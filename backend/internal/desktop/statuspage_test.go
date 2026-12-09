package desktop

import (
	"io"
	"net/http"
	"net/http/cookiejar"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func statusPage(t *testing.T) (*StatusServer, string) {
	t.Helper()
	l := testLauncher(t, &fakeRunner{}, nil)
	s := &StatusServer{L: l, Key: "k3y"}
	if _, err := s.Listen(0); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(s.Close)
	return s, "http://" + s.addr
}

func TestStatusPageNeedsItsCookie(t *testing.T) {
	s, base := statusPage(t)
	for _, path := range []string{"/", "/status.json"} {
		resp, err := http.Get(base + path)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		if resp.StatusCode != http.StatusForbidden {
			t.Errorf("%s without the cookie: %d", path, resp.StatusCode)
		}
	}
	resp, _ := http.Get(base + "/start/wrong")
	resp.Body.Close()
	if resp.StatusCode != http.StatusForbidden {
		t.Errorf("wrong key: %d", resp.StatusCode)
	}

	jar, _ := cookiejar.New(nil)
	c := &http.Client{Jar: jar}
	resp, err := c.Get(s.URL())
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if resp.StatusCode != http.StatusOK || !strings.Contains(string(body), "IntelliDocs 1.2.3") {
		t.Fatalf("with the key: %d %s", resp.StatusCode, body)
	}
	csp := resp.Header.Get("Content-Security-Policy")
	if !strings.Contains(csp, "script-src 'self'") || !strings.Contains(csp, "frame-ancestors 'none'") {
		t.Errorf("CSP %q", csp)
	}
	if !strings.Contains(string(body), `data-sig="starting|`) {
		t.Error("the page carries no signature to reload on")
	}
	if strings.Contains(string(body), "<script>") {
		t.Error("inline script on the page")
	}

	// Actions need the header as well as the cookie.
	req, _ := http.NewRequest(http.MethodPost, base+"/check", nil)
	resp, _ = c.Do(req)
	resp.Body.Close()
	if resp.StatusCode != http.StatusForbidden {
		t.Errorf("POST without the header: %d", resp.StatusCode)
	}
	req, _ = http.NewRequest(http.MethodPost, base+"/pull", strings.NewReader(`{"model":"qwen3.5:4b"}`))
	req.Header.Set("X-Requested-With", "intellidocs")
	resp, _ = http.DefaultClient.Do(req) // no cookie
	resp.Body.Close()
	if resp.StatusCode != http.StatusForbidden {
		t.Errorf("POST without the cookie: %d", resp.StatusCode)
	}
	req, _ = http.NewRequest(http.MethodGet, base+"/check", nil)
	resp, _ = c.Do(req)
	resp.Body.Close()
	if resp.StatusCode != http.StatusMethodNotAllowed {
		t.Errorf("GET of an action: %d", resp.StatusCode)
	}
}

func TestStatusPageQuit(t *testing.T) {
	s, base := statusPage(t)
	quit := make(chan struct{}, 1)
	jar, _ := cookiejar.New(nil)
	c := &http.Client{Jar: jar}
	resp, err := c.Get(s.URL())
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if strings.Contains(string(body), `id="quit"`) {
		t.Error("a Quit button without a way to quit")
	}
	post := func() int {
		req, _ := http.NewRequest(http.MethodPost, base+"/quit", nil)
		req.Header.Set("X-Requested-With", "intellidocs")
		resp, err := c.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		resp.Body.Close()
		return resp.StatusCode
	}
	if code := post(); code != http.StatusConflict {
		t.Errorf("quit without OnQuit: %d", code)
	}
	s.OnQuit = func() { quit <- struct{}{} }
	if code := post(); code != http.StatusOK {
		t.Fatalf("quit: %d", code)
	}
	select {
	case <-quit:
	case <-time.After(2 * time.Second):
		t.Fatal("OnQuit wasn't called")
	}
}

func TestStatusPageRefusesOtherHosts(t *testing.T) {
	_, base := statusPage(t)
	req, _ := http.NewRequest(http.MethodGet, base+"/start/k3y", nil)
	req.Host = "attacker.example:80"
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusMisdirectedRequest {
		t.Fatalf("rebinding host: %d", resp.StatusCode)
	}
}

func TestStatusPageShowsAFix(t *testing.T) {
	s, _ := statusPage(t)
	_ = s.L.fail(Failuref(FixOllamaMissing, "no <b>Ollama</b>"))
	jar, _ := cookiejar.New(nil)
	c := &http.Client{Jar: jar}
	resp, err := c.Get(s.URL())
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	page := string(body)
	if !strings.Contains(page, FixFor(Failuref(FixOllamaMissing, ""), s.L.o.Layout).Title) {
		t.Errorf("fix title missing: %s", page)
	}
	if strings.Contains(page, "<b>Ollama</b>") {
		t.Error("detail not escaped")
	}
}

func TestStatusPageListsBackupsAndRefusesAnUnknownOne(t *testing.T) {
	s, base := statusPage(t)
	writeFile(t, filepath.Join(s.L.o.Layout.Backups(), "manual-2026-12-01-090000", manifestName),
		`{"format": 1, "created": "2026-12-01T09:00:00Z", "app_version": "1.2.3", "schema_version": 3, "files": 2, "reason": "manual"}`)
	jar, _ := cookiejar.New(nil)
	c := &http.Client{Jar: jar}
	resp, err := c.Get(s.URL())
	if err != nil {
		t.Fatal(err)
	}
	body, _ := io.ReadAll(resp.Body)
	resp.Body.Close()
	if !strings.Contains(string(body), `data-restore="manual-2026-12-01-090000"`) || !strings.Contains(string(body), "Back up now") {
		t.Errorf("page = %s", body)
	}
	req, _ := http.NewRequest(http.MethodPost, base+"/restore", strings.NewReader(`{"name":"../secrets"}`))
	req.Header.Set("X-Requested-With", "intellidocs")
	resp, err = c.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusConflict {
		t.Errorf("restore of an unknown backup: %d", resp.StatusCode)
	}
}
