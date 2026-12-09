package desktop

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"html/template"
	"io"
	"net"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// StatusServer is the launcher's own page, on a loopback port of its own:
// what is running, what failed and how to fix it, and the model downloads.
// It answers even when the API never started. Only this user's browser,
// opened by the launcher, holds its cookie; any other request (another
// local program, a website rebinding its name) is refused.
type StatusServer struct {
	L    *Launcher
	Key  string // the cookie's value, set by /start/<key>
	addr string
	srv  *http.Server
	// OnQuit stops IntelliDocs, as the tray's Quit does; nil hides the button.
	OnQuit func()
	// OnShow brings the window forward, showing path when given: a second
	// start of IntelliDocs asks this of the running one (ShowRunning).
	OnShow func(path string)
}

const statusCookie = "intellidocs_launcher"

// Listen binds 127.0.0.1:port (0 for any) and serves in the background.
func (s *StatusServer) Listen(port int) (int, error) {
	ln, err := net.Listen("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)))
	if err != nil {
		ln, err = net.Listen("tcp", "127.0.0.1:0")
		if err != nil {
			return 0, err
		}
	}
	got := ln.Addr().(*net.TCPAddr).Port
	s.addr = "127.0.0.1:" + strconv.Itoa(got)
	s.srv = &http.Server{Handler: s.Handler(), ReadHeaderTimeout: 5 * time.Second}
	go func() { _ = s.srv.Serve(ln) }()
	return got, nil
}

// Port is the page's port, once listening.
func (s *StatusServer) Port() int {
	_, p, _ := net.SplitHostPort(s.addr)
	n, _ := strconv.Atoi(p)
	return n
}

// URL opens the page and gives the browser its cookie.
func (s *StatusServer) URL() string { return "http://" + s.addr + "/start/" + s.Key }

func (s *StatusServer) Close() {
	if s.srv != nil {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = s.srv.Shutdown(ctx)
	}
}

func (s *StatusServer) authorised(r *http.Request) bool {
	c, err := r.Cookie(statusCookie)
	return err == nil && subtle.ConstantTimeCompare([]byte(c.Value), []byte(s.Key)) == 1
}

// Handler is the page's routes; exported for the tests.
func (s *StatusServer) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/start/", func(w http.ResponseWriter, r *http.Request) {
		if subtle.ConstantTimeCompare([]byte(strings.TrimPrefix(r.URL.Path, "/start/")), []byte(s.Key)) != 1 {
			http.Error(w, "open IntelliDocs from its tray icon", http.StatusForbidden)
			return
		}
		http.SetCookie(w, &http.Cookie{Name: statusCookie, Value: s.Key, Path: "/", HttpOnly: true, SameSite: http.SameSiteStrictMode})
		http.Redirect(w, r, "/", http.StatusSeeOther)
	})
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/" {
			http.NotFound(w, r)
			return
		}
		if !s.authorised(r) {
			http.Error(w, "open IntelliDocs from its tray icon", http.StatusForbidden)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		_ = pageTemplate.Execute(w, page{Status: s.L.Status(), CanQuit: s.OnQuit != nil,
			Backups: ListBackups(s.L.o.Layout), BackupsDir: s.L.o.Layout.Backups()})
	})
	mux.HandleFunc("/app.js", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/javascript; charset=utf-8")
		_, _ = w.Write([]byte(pageScript))
	})
	mux.HandleFunc("/status.json", func(w http.ResponseWriter, r *http.Request) {
		if !s.authorised(r) {
			http.Error(w, "forbidden", http.StatusForbidden)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(s.L.Status())
	})
	action := func(path string, do func(r *http.Request) (any, error)) {
		mux.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
			if r.Method != http.MethodPost {
				w.WriteHeader(http.StatusMethodNotAllowed)
				return
			}
			// The cookie is SameSite=Strict and the header can't be set by a
			// form on another site, so a page elsewhere can't press a button.
			if !s.authorised(r) || r.Header.Get("X-Requested-With") != "intellidocs" {
				http.Error(w, "forbidden", http.StatusForbidden)
				return
			}
			out, err := do(r)
			w.Header().Set("Content-Type", "application/json")
			if err != nil {
				w.WriteHeader(http.StatusConflict)
				_ = json.NewEncoder(w).Encode(map[string]string{"error": err.Error()})
				return
			}
			_ = json.NewEncoder(w).Encode(out)
		})
	}
	action("/pull", func(r *http.Request) (any, error) {
		var req struct {
			Model string `json:"model"`
		}
		if err := json.NewDecoder(http.MaxBytesReader(nil, r.Body, 1024)).Decode(&req); err != nil {
			return nil, err
		}
		// Runs on after the request: a pull takes minutes.
		go func() { _ = s.L.Pull(context.Background(), req.Model) }()
		return map[string]string{"pulling": req.Model}, nil
	})
	action("/check", func(r *http.Request) (any, error) {
		missing, err := s.L.CheckOllama(r.Context(), 30*time.Second)
		return map[string]any{"missing_models": missing}, err
	})
	action("/quit", func(r *http.Request) (any, error) {
		if s.OnQuit == nil {
			return nil, errors.New("quit from the tray icon")
		}
		go s.OnQuit() // after the answer: quitting closes this server
		return map[string]bool{"quitting": true}, nil
	})
	action("/show", func(r *http.Request) (any, error) {
		var req struct {
			Path string `json:"path"`
		}
		if err := json.NewDecoder(http.MaxBytesReader(nil, r.Body, 2048)).Decode(&req); err != nil && !errors.Is(err, io.EOF) {
			return nil, err
		}
		if s.OnShow == nil {
			return nil, errors.New("no window")
		}
		path := ""
		if req.Path != "" {
			path = AppPath(req.Path)
		}
		go s.OnShow(path)
		return map[string]bool{"shown": true}, nil
	})
	// Backups run on after the request (a restore restarts the API and the
	// AI service); the page follows them through the status.
	action("/backup", func(r *http.Request) (any, error) {
		if op := s.L.Status().Operation; op != "" {
			return nil, errors.New("a " + op + " is already under way")
		}
		go func() { _, _ = s.L.BackUp(context.Background()) }()
		return map[string]bool{"started": true}, nil
	})
	action("/restore", func(r *http.Request) (any, error) {
		var req struct {
			Name string `json:"name"`
		}
		if err := json.NewDecoder(http.MaxBytesReader(nil, r.Body, 1024)).Decode(&req); err != nil {
			return nil, err
		}
		if _, err := s.L.CheckRestore(r.Context(), req.Name); err != nil {
			return nil, err
		}
		if op := s.L.Status().Operation; op != "" {
			return nil, errors.New("a " + op + " is already under way")
		}
		go func() { _ = s.L.Restore(context.Background(), req.Name) }()
		return map[string]bool{"started": true}, nil
	})
	// Updates (docs/adr/0016-updates-from-the-app.md): a check asks
	// GitHub; an install downloads, checks, backs up and hands over to the
	// installer. Both run on after the request; the page follows the status.
	action("/update/check", func(r *http.Request) (any, error) {
		if s.L.updateBusy() {
			return nil, errors.New("an update is already under way")
		}
		go func() { _ = s.L.CheckUpdate(context.Background()) }()
		return map[string]bool{"started": true}, nil
	})
	action("/update/install", func(r *http.Request) (any, error) {
		var req struct {
			Version string `json:"version"`
		}
		if err := json.NewDecoder(http.MaxBytesReader(nil, r.Body, 1024)).Decode(&req); err != nil {
			return nil, err
		}
		u := s.L.updateState()
		if u.State != "available" || req.Version != u.Version {
			return nil, errors.New("check for updates first")
		}
		if op := s.L.Status().Operation; op != "" {
			return nil, errors.New("a " + op + " is already under way")
		}
		go func() { _ = s.L.InstallUpdate(context.Background()) }()
		return map[string]bool{"started": true}, nil
	})
	action("/open", func(r *http.Request) (any, error) {
		url, err := s.L.LaunchURL(r.Context())
		if err != nil {
			return nil, err
		}
		return map[string]string{"url": url}, nil
	})
	return withPageHeaders(s, mux)
}

// ShowRunning asks the launcher already running for this data folder to
// bring its window forward (showing path, when given), through its status
// page, whose port and key it saved in state.json.
func ShowRunning(ctx context.Context, st State, path string) error {
	if st.StatusPort <= 0 || st.StatusKey == "" {
		return errors.New("the running launcher has no status page yet")
	}
	body, _ := json.Marshal(map[string]string{"path": path})
	addr := "http://127.0.0.1:" + strconv.Itoa(st.StatusPort)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, addr+"/show", strings.NewReader(string(body)))
	if err != nil {
		return err
	}
	req.Header.Set("X-Requested-With", "intellidocs")
	req.Header.Set("Content-Type", "application/json")
	req.AddCookie(&http.Cookie{Name: statusCookie, Value: st.StatusKey})
	client := &http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{Proxy: nil}}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	if resp.StatusCode != http.StatusOK {
		return errors.New("show: " + resp.Status)
	}
	return nil
}

// withPageHeaders checks the Host (only the address the launcher opened)
// and sets a strict policy: the page runs only its own script.
func withPageHeaders(s *StatusServer, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if s.addr != "" && !strings.EqualFold(r.Host, s.addr) {
			http.Error(w, "unknown host", http.StatusMisdirectedRequest)
			return
		}
		h := w.Header()
		h.Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
		h.Set("X-Content-Type-Options", "nosniff")
		h.Set("X-Frame-Options", "DENY")
		h.Set("Referrer-Policy", "no-referrer")
		h.Set("Cache-Control", "no-store")
		next.ServeHTTP(w, r)
	})
}

// page is what the template shows: the status, and whether it has Quit.
type page struct {
	Status
	CanQuit    bool
	Backups    []BackupInfo
	BackupsDir string
}

// UpdateBusy is true while a check, a download or an install runs.
func (p page) UpdateBusy() bool {
	if p.Update == nil {
		return false
	}
	switch p.Update.State {
	case "checking", "downloading", "installing":
		return true
	}
	return false
}

// UpdateReady is true when a newer release can be installed.
func (p page) UpdateReady() bool { return p.Update != nil && p.Update.State == "available" }

var pageTemplate = template.Must(template.New("page").Parse(`<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>IntelliDocs</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{font-family:system-ui,sans-serif;background:#f1f5f9;color:#0f172a;margin:0}
main{max-width:44rem;margin:2rem auto;background:#fff;border-radius:.75rem;box-shadow:0 1px 3px #0002;padding:1.5rem}
h1{font-size:1.4rem;margin:0 0 .5rem} h2{font-size:1.1rem;margin:1.2rem 0 .4rem}
.fix{background:#fffbeb;border:1px solid #fcd34d;border-radius:.5rem;padding:.75rem 1rem}
.ok{color:#047857}.bad{color:#b91c1c} button{padding:.45rem .9rem;border-radius:.4rem;border:0;background:#0f172a;color:#fff;cursor:pointer}
button[disabled]{opacity:.5} code,.mono{font-family:ui-monospace,monospace;font-size:.85rem} td{padding:.2rem .6rem .2rem 0}
progress{width:14rem}
</style></head><body data-sig="{{.Sig}}"><main>
<h1>IntelliDocs {{.Version}}</h1>
{{if .Fix}}<div class="fix" role="alert"><h2 style="margin-top:0">{{.Fix.Title}}</h2><p>{{.Fix.What}}</p>
<ol>{{range .Fix.Steps}}<li>{{.}}</li>{{end}}</ol>{{if .Detail}}<p class="mono">Details: {{.Detail}}</p>{{end}}</div>
{{else if eq .Phase "running"}}<p class="ok">Everything is running.</p>{{else}}<p>Status: {{.Phase}}</p>{{end}}
{{if .Missing}}<h2>Models</h2><table>{{range .Missing}}<tr><td class="mono">{{.}}</td>
<td><button data-pull="{{.}}">Download</button></td><td><progress data-progress="{{.}}" max="1" value="0" hidden></progress> <span data-state="{{.}}"></span></td></tr>{{end}}</table>{{end}}
<h2>Parts</h2><table>{{range $k, $v := .Parts}}<tr><td>{{$k}}</td><td>{{$v}}</td></tr>{{end}}</table>
<p><button id="open" {{if ne .Phase "running"}}{{if not .Missing}}disabled{{end}}{{end}}>Open IntelliDocs</button> <button id="check">Check again</button>{{if .CanQuit}} <button id="quit">Quit IntelliDocs</button>{{end}}</p>
<h2 id="backups">Backups</h2>
<p>A backup is a copy of the database and of every uploaded file, in <span class="mono">{{.BackupsDir}}</span>. It is kept until you delete its folder. Restoring one replaces every patient and document with the backup's; IntelliDocs backs up what is there first.</p>
{{if and .Operation (ne .Operation "update")}}<p role="status"><strong>{{if eq .Operation "restore"}}Restoring. IntelliDocs's window can't be used until this finishes.{{else}}Backing up...{{end}}</strong></p>{{end}}
{{if .OperationResult}}<p role="status">{{.OperationResult}}</p>{{end}}
<p><button id="backup" {{if .Operation}}disabled{{end}}>Back up now</button></p>
{{if .Backups}}<table>{{range .Backups}}<tr><td class="mono">{{.Name}}</td><td>{{.Created.Local.Format "2006-01-02 15:04"}}</td><td>IntelliDocs {{.AppVersion}}</td>
<td>{{.Files}} files</td><td>{{if eq .Reason "before_restore"}}made before a restore{{else if eq .Reason "before_update"}}made before an update{{end}}</td>
<td><button data-restore="{{.Name}}" {{if $.Operation}}disabled{{end}}>Restore</button></td></tr>{{end}}</table>{{else}}<p>No backups yet.</p>{{end}}
<h2 id="updates">Updates</h2>
<p>Checking asks GitHub for the latest published release of IntelliDocs. IntelliDocs goes online for nothing else, and only when you ask. An update is checked against the project's signature before it runs, and IntelliDocs backs up first.</p>
{{with .Update}}<p role="status">{{if eq .State "checking"}}Checking...{{else if eq .State "up_to_date"}}<span class="ok">IntelliDocs {{$.Version}} is up to date.</span>
{{else if eq .State "available"}}<strong>IntelliDocs {{.Version}} is available.</strong>{{if .Page}} <a href="{{.Page}}">What's new</a>{{end}}
{{else if eq .State "downloading"}}Downloading IntelliDocs {{.Version}}... <progress id="update-progress" max="{{if .Bytes}}{{.Bytes}}{{else}}1{{end}}" value="{{.Done}}"></progress>
{{else if eq .State "installing"}}<strong>Installing IntelliDocs {{.Version}}.</strong> {{.Message}}
{{else if eq .State "failed"}}<span class="bad">{{.Message}}</span>{{end}}</p>{{end}}
<p><button id="update-check" {{if .UpdateBusy}}disabled{{end}}>Check for updates</button>{{if .UpdateReady}} <button id="update-install" data-version="{{.Update.Version}}" {{if .Operation}}disabled{{end}}>Install IntelliDocs {{.Update.Version}}</button>{{end}}</p>
<p>Data folder: <span class="mono">{{.DataDir}}</span><br>Logs: <span class="mono">{{.LogsDir}}</span></p>
<p style="font-size:.85rem;color:#475569">IntelliDocs is a research demo, not a medical device. A document that passed every check has not been read by a person; one with flagged values needs a person to review and sign it off.</p>
<p id="msg" role="status"></p>
</main><script src="/app.js"></script></body></html>`))

const pageScript = `
const post = (path, body) => fetch(path, {method: "POST", headers: {"X-Requested-With": "intellidocs", "Content-Type": "application/json"}, body: JSON.stringify(body || {})})
  .then(async (r) => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || r.statusText); return j; });
const msg = (t) => { document.getElementById("msg").textContent = t; };
document.querySelectorAll("[data-pull]").forEach((b) => b.addEventListener("click", () => {
  b.disabled = true; post("/pull", {model: b.dataset.pull}).then(() => msg("Downloading " + b.dataset.pull + "...")).catch((e) => { b.disabled = false; msg(e.message); });
}));
document.getElementById("check").addEventListener("click", () => { msg("Checking..."); post("/check").then(() => location.reload()).catch((e) => { msg(e.message); setTimeout(() => location.reload(), 1500); }); });
const quit = document.getElementById("quit");
let quitting = false;
if (quit) quit.addEventListener("click", () => post("/quit").then(() => { quitting = true; document.body.textContent = "IntelliDocs is stopping. Start it again from the Start menu."; }).catch((e) => msg(e.message)));
document.getElementById("backup").addEventListener("click", (e) => { e.target.disabled = true; post("/backup").then(() => msg("Backing up...")).catch((err) => { e.target.disabled = false; msg(err.message); }); });
document.querySelectorAll("[data-restore]").forEach((b) => b.addEventListener("click", () => {
  if (!confirm("Restore the backup " + b.dataset.restore + "? Every patient and document now in IntelliDocs is replaced by the backup's. IntelliDocs backs up what is there first, and its window can't be used until the restore finishes.")) return;
  b.disabled = true; post("/restore", {name: b.dataset.restore}).then(() => msg("Restoring...")).catch((e) => { b.disabled = false; msg(e.message); });
}));
document.getElementById("update-check").addEventListener("click", (e) => { e.target.disabled = true; post("/update/check").then(() => msg("Checking for updates...")).catch((err) => { e.target.disabled = false; msg(err.message); }); });
const install = document.getElementById("update-install");
if (install) install.addEventListener("click", () => {
  const v = install.dataset.version;
  if (!confirm("Install IntelliDocs " + v + "? IntelliDocs backs up every patient and document first, then closes, installs the update and starts again by itself. Documents being read stop and are read again after the restart.")) return;
  install.disabled = true; post("/update/install", {version: v}).then(() => msg("Downloading IntelliDocs " + v + "...")).catch((e) => { install.disabled = false; msg(e.message); });
});
document.getElementById("open").addEventListener("click", () => post("/open").then((j) => { location.href = j.url; }).catch((e) => msg(e.message)));
// Reload when what the page shows (phase, missing models, fix, parts) has
// changed since it was rendered; the progress bars update in place.
setInterval(() => quitting || fetch("/status.json").then((r) => r.json()).then((s) => {
  for (const p of s.pulls || []) {
    const bar = document.querySelector('[data-progress="' + p.model + '"]'), st = document.querySelector('[data-state="' + p.model + '"]');
    if (!bar) continue;
    bar.hidden = false; bar.max = p.total || 1; bar.value = p.completed || 0;
    st.textContent = p.error ? "Failed: " + p.error : p.done ? "Done" : (p.status || "") + (p.total ? " " + Math.round(100 * p.completed / p.total) + "%" : "");
  }
  const up = document.getElementById("update-progress");
  if (up && s.update) { up.max = s.update.bytes || 1; up.value = s.update.done || 0; }
  if (s.sig !== document.body.dataset.sig) location.reload();
}).catch(() => {}), 1500);
`
