package desktop

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

// RouterModel is the embedding model the router asks when the packs' rules
// can't place a document (docs/adr/0019-intellidocs-routing-filing-and-folders.md).
const RouterModel = "all-minilm"

// Models are the ones the desktop build runs: the primary and the fallback,
// then the router model. Only these: see docs/adr/0014-desktop-release.md.
var Models = []string{"qwen3.5:4b", "gemma4:e2b", RouterModel}

// OllamaURL is where the user's Ollama listens, from OLLAMA_HOST as Ollama
// itself reads it ("host", "host:port", "http://host:port", ":port"),
// default 127.0.0.1:11434. An address off this machine is refused: the
// desktop build never sends a document elsewhere (ADR 0005). The
// unspecified address, which Ollama listens on when told to listen
// everywhere, is reached at 127.0.0.1.
func OllamaURL(ollamaHost string) (string, error) {
	h := strings.TrimSpace(ollamaHost)
	if h == "" {
		return "http://127.0.0.1:11434", nil
	}
	scheme := "http"
	if i := strings.Index(h, "://"); i >= 0 {
		scheme, h = strings.ToLower(h[:i]), h[i+3:]
	}
	h = strings.TrimSuffix(strings.SplitN(h, "/", 2)[0], "/")
	host, port, err := net.SplitHostPort(h)
	if err != nil {
		host, port = h, "11434"
	}
	if port == "" {
		port = "11434"
	}
	host = strings.Trim(host, "[]")
	switch {
	case host == "" || host == "0.0.0.0" || host == "::":
		host = "127.0.0.1"
	case strings.EqualFold(host, "localhost"):
		host = "127.0.0.1"
	default:
		ip := net.ParseIP(host)
		if ip == nil || !ip.IsLoopback() {
			return "", Failuref(FixOllamaNotLocal, "OLLAMA_HOST is not this computer")
		}
	}
	if scheme != "http" && scheme != "https" {
		return "", Failuref(FixOllamaNotLocal, "OLLAMA_HOST has an unknown scheme")
	}
	if _, err := strconv.Atoi(port); err != nil {
		return "", Failuref(FixOllamaNotLocal, "OLLAMA_HOST has no valid port")
	}
	return scheme + "://" + net.JoinHostPort(host, port), nil
}

// Ollama talks to the user's Ollama.
type Ollama struct {
	BaseURL string
	Client  *http.Client // a short timeout for checks; pulls use their own

	mu    sync.Mutex
	pulls map[string]*PullState
}

func NewOllama(base string) *Ollama {
	// Never through a proxy: Ollama is on this machine.
	tr := &http.Transport{Proxy: nil}
	return &Ollama{BaseURL: strings.TrimRight(base, "/"),
		Client: &http.Client{Timeout: 5 * time.Second, Transport: tr},
		pulls:  map[string]*PullState{}}
}

// Up reports whether Ollama answers /api/version.
func (o *Ollama) Up(ctx context.Context) bool {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, o.BaseURL+"/api/version", nil)
	if err != nil {
		return false
	}
	resp, err := o.Client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	return resp.StatusCode == http.StatusOK
}

// Installed lists the models Ollama has, by name.
func (o *Ollama) Installed(ctx context.Context) (map[string]bool, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, o.BaseURL+"/api/tags", nil)
	if err != nil {
		return nil, err
	}
	resp, err := o.Client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("ollama /api/tags: %s", resp.Status)
	}
	var tags struct {
		Models []struct {
			Name  string `json:"name"`
			Model string `json:"model"`
		} `json:"models"`
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 4<<20)).Decode(&tags); err != nil {
		return nil, err
	}
	have := map[string]bool{}
	for _, m := range tags.Models {
		for _, n := range []string{m.Name, m.Model} {
			n = strings.ToLower(strings.TrimSuffix(n, ":latest"))
			if n != "" {
				have[n] = true
			}
		}
	}
	return have, nil
}

// MissingModels is the desktop models Ollama doesn't have, in order.
func (o *Ollama) MissingModels(ctx context.Context) ([]string, error) {
	have, err := o.Installed(ctx)
	if err != nil {
		return nil, err
	}
	var missing []string
	for _, m := range Models {
		if !have[strings.ToLower(m)] {
			missing = append(missing, m)
		}
	}
	return missing, nil
}

// PullState is a model download's progress, for the setup page.
type PullState struct {
	Model     string `json:"model"`
	Status    string `json:"status"` // Ollama's own words: "pulling manifest", "downloading", "success"
	Completed int64  `json:"completed"`
	Total     int64  `json:"total"`
	Done      bool   `json:"done"`
	Error     string `json:"error,omitempty"`
}

// Pull downloads model through Ollama's /api/pull, keeping its progress
// for Pulls. It is only ever called from the user's click on the setup
// page: the launcher never downloads a model on its own.
func (o *Ollama) Pull(ctx context.Context, model string) error {
	allowed := false
	for _, m := range Models {
		allowed = allowed || m == model
	}
	if !allowed {
		return fmt.Errorf("%s is not one of the desktop models", model)
	}
	st := &PullState{Model: model, Status: "starting"}
	o.mu.Lock()
	if cur, ok := o.pulls[model]; ok && !cur.Done {
		o.mu.Unlock()
		return nil // already downloading
	}
	o.pulls[model] = st
	o.mu.Unlock()

	set := func(f func(*PullState)) {
		o.mu.Lock()
		f(st)
		o.mu.Unlock()
	}
	body, _ := json.Marshal(map[string]any{"model": model, "stream": true})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, o.BaseURL+"/api/pull", bytes.NewReader(body))
	if err != nil {
		set(func(s *PullState) { s.Done, s.Error = true, err.Error() })
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	client := &http.Client{Transport: o.Client.Transport} // no timeout: gigabytes
	resp, err := client.Do(req)
	if err != nil {
		set(func(s *PullState) { s.Done, s.Error = true, "Ollama didn't answer" })
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		set(func(s *PullState) { s.Done, s.Error = true, "Ollama answered "+resp.Status })
		return fmt.Errorf("pull %s: %s", model, resp.Status)
	}
	sc := bufio.NewScanner(resp.Body)
	sc.Buffer(make([]byte, 64<<10), 1<<20)
	for sc.Scan() {
		var line struct {
			Status    string `json:"status"`
			Completed int64  `json:"completed"`
			Total     int64  `json:"total"`
			Error     string `json:"error"`
		}
		if json.Unmarshal(sc.Bytes(), &line) != nil {
			continue
		}
		if line.Error != "" {
			set(func(s *PullState) { s.Done, s.Error = true, line.Error })
			return fmt.Errorf("pull %s: %s", model, line.Error)
		}
		set(func(s *PullState) {
			s.Status = line.Status
			if line.Total > 0 {
				s.Completed, s.Total = line.Completed, line.Total
			}
			if line.Status == "success" {
				s.Done = true
			}
		})
	}
	if err := sc.Err(); err != nil {
		set(func(s *PullState) { s.Done, s.Error = true, "the download was cut off" })
		return err
	}
	set(func(s *PullState) {
		if !s.Done {
			s.Done, s.Error = true, "the download ended early"
		}
	})
	o.mu.Lock()
	msg := st.Error
	o.mu.Unlock()
	if msg != "" {
		return fmt.Errorf("pull %s: %s", model, msg)
	}
	return nil
}

// Pulls is a copy of every download's progress.
func (o *Ollama) Pulls() []PullState {
	o.mu.Lock()
	defer o.mu.Unlock()
	var out []PullState
	for _, m := range Models {
		if p, ok := o.pulls[m]; ok {
			out = append(out, *p)
		}
	}
	return out
}

// FindOllama is the Ollama program to start: the tray app of a usual
// install (it starts the server with the user's own settings), else
// ollama.exe from the install folder or PATH. "" when none is found.
// override, when set, is used instead (a test flag); "none" finds nothing.
func FindOllama(override string, getenv func(string) string) (path string, serve bool) {
	if override == "none" {
		return "", false
	}
	if override != "" {
		return override, !strings.EqualFold(filepath.Base(override), "ollama app.exe")
	}
	if local := getenv("LOCALAPPDATA"); local != "" {
		dir := filepath.Join(local, "Programs", "Ollama")
		if fileExists(filepath.Join(dir, "ollama app.exe")) {
			return filepath.Join(dir, "ollama app.exe"), false
		}
		if fileExists(filepath.Join(dir, "ollama.exe")) {
			return filepath.Join(dir, "ollama.exe"), true
		}
	}
	if p, err := exec.LookPath("ollama"); err == nil {
		return p, true
	}
	return "", false
}

func fileExists(p string) bool {
	st, err := os.Stat(p)
	return err == nil && !st.IsDir()
}

// EnsureOllama makes sure Ollama answers: if it doesn't, it starts the
// installed one (detached, with the user's own environment, since it is
// the user's) and waits up to wait for it.
func EnsureOllama(ctx context.Context, o *Ollama, r Runner, exe string, serve bool, userEnv []string, wait time.Duration) error {
	if o.Up(ctx) {
		return nil
	}
	if exe == "" {
		return Failuref(FixOllamaMissing, "no Ollama program found")
	}
	c := Cmd{Path: exe, Env: userEnv, Detached: true}
	if serve {
		c.Args = []string{"serve"}
		u, _ := url.Parse(o.BaseURL)
		c.Env = append(append([]string{}, userEnv...), "OLLAMA_HOST="+u.Host)
	}
	if _, err := r.Start(c); err != nil {
		return Failure(FixOllamaNotRunning, err)
	}
	deadline := time.Now().Add(wait)
	for time.Now().Before(deadline) {
		if o.Up(ctx) {
			return nil
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(500 * time.Millisecond):
		}
	}
	return Failuref(FixOllamaNotRunning, "Ollama didn't answer within %s of starting", wait)
}
