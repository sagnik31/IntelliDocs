package desktop

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"backend/internal/auth"
)

func envMap(env []string) map[string]string {
	m := map[string]string{}
	for _, kv := range env {
		k, v, _ := strings.Cut(kv, "=")
		m[strings.ToUpper(k)] = v
	}
	return m
}

func TestChildEnvKeepsOnlySystemVariables(t *testing.T) {
	base := []string{
		`SystemRoot=C:\Windows`, `TEMP=C:\t`, `PATH=C:\evil;C:\Python`, `PYTHONPATH=C:\x`, `PYTHONHOME=C:\y`,
		`PGPASSWORD=owner`, `PGHOST=elsewhere`, `INTELLIDOCS_PRIMARY_PROVIDER=gemini`, `INTELLIDOCS_SYNTHETIC_DEPLOYMENT=1`,
		`OLLAMA_HOST=10.0.0.5`, `HTTPS_PROXY=http://proxy`, `GEMINI_API_KEY=k`, `usERprofile=C:\u`,
	}
	env := envMap(ChildEnv(base, []string{`C:\app\bin`}, map[string]string{"INTELLIDOCS_MODE": "desktop"}))
	for _, gone := range []string{"PYTHONPATH", "PYTHONHOME", "PGPASSWORD", "PGHOST", "INTELLIDOCS_PRIMARY_PROVIDER",
		"INTELLIDOCS_SYNTHETIC_DEPLOYMENT", "OLLAMA_HOST", "HTTPS_PROXY", "GEMINI_API_KEY"} {
		if _, ok := env[gone]; ok {
			t.Errorf("%s reached the child", gone)
		}
	}
	if env["SYSTEMROOT"] != `C:\Windows` || env["TEMP"] != `C:\t` || env["USERPROFILE"] != `C:\u` {
		t.Errorf("system variables lost: %v", env)
	}
	if !strings.HasPrefix(env["PATH"], `C:\app\bin`) || strings.Contains(env["PATH"], "evil") ||
		!strings.Contains(env["PATH"], filepath.Join(`C:\Windows`, "System32")) {
		t.Errorf("PATH = %q", env["PATH"])
	}
	if env["INTELLIDOCS_MODE"] != "desktop" {
		t.Errorf("set variable missing")
	}
}

func TestOllamaURLAllowsOnlyThisComputer(t *testing.T) {
	ok := map[string]string{
		"":                        "http://127.0.0.1:11434",
		"127.0.0.1":               "http://127.0.0.1:11434",
		"localhost:9999":          "http://127.0.0.1:9999",
		"http://127.0.0.1:12345":  "http://127.0.0.1:12345",
		"0.0.0.0":                 "http://127.0.0.1:11434",
		":11500":                  "http://127.0.0.1:11500",
		"[::1]:11434":             "http://[::1]:11434",
		"http://localhost:11434/": "http://127.0.0.1:11434",
	}
	for in, want := range ok {
		got, err := OllamaURL(in)
		if err != nil || got != want {
			t.Errorf("OllamaURL(%q) = %q, %v; want %q", in, got, err, want)
		}
	}
	for _, in := range []string{"10.0.0.5", "http://ollama.example.com:11434", "192.168.1.2:11434", "ftp://127.0.0.1", "127.0.0.1:port"} {
		if _, err := OllamaURL(in); KindOf(err) != FixOllamaNotLocal {
			t.Errorf("OllamaURL(%q) err = %v, want %s", in, err, FixOllamaNotLocal)
		}
	}
}

// fakeOllama answers like Ollama: /api/version, /api/tags with have, and
// /api/pull streaming progress (or an error line for "bad").
type fakeOllama struct {
	have  []string
	pulls []string
	fail  bool
}

func (f *fakeOllama) server(t *testing.T) *httptest.Server {
	t.Helper()
	mux := http.NewServeMux()
	mux.HandleFunc("/api/version", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"version":"0.0.0-fake"}`))
	})
	mux.HandleFunc("/api/tags", func(w http.ResponseWriter, r *http.Request) {
		var models []map[string]string
		for _, m := range f.have {
			models = append(models, map[string]string{"name": m, "model": m})
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"models": models})
	})
	mux.HandleFunc("/api/pull", func(w http.ResponseWriter, r *http.Request) {
		var req struct{ Model string }
		_ = json.NewDecoder(r.Body).Decode(&req)
		f.pulls = append(f.pulls, req.Model)
		enc := json.NewEncoder(w)
		_ = enc.Encode(map[string]any{"status": "pulling manifest"})
		_ = enc.Encode(map[string]any{"status": "downloading", "completed": 5, "total": 10})
		if f.fail {
			_ = enc.Encode(map[string]any{"error": "disk full"})
			return
		}
		_ = enc.Encode(map[string]any{"status": "downloading", "completed": 10, "total": 10})
		f.have = append(f.have, req.Model)
		_ = enc.Encode(map[string]any{"status": "success"})
	})
	srv := httptest.NewServer(mux)
	t.Cleanup(srv.Close)
	return srv
}

func TestOllamaMissingModelsAndPull(t *testing.T) {
	f := &fakeOllama{have: []string{"qwen3.5:4b", "llama3:latest", RouterModel + ":latest"}}
	o := NewOllama(f.server(t).URL)
	ctx := context.Background()
	if !o.Up(ctx) {
		t.Fatal("fake Ollama not up")
	}
	missing, err := o.MissingModels(ctx)
	if err != nil || len(missing) != 1 || missing[0] != "gemma4:e2b" {
		t.Fatalf("missing = %v, %v", missing, err)
	}
	if err := o.Pull(ctx, "llama3"); err == nil {
		t.Fatal("pulled a model that isn't a desktop model")
	}
	if len(f.pulls) != 0 {
		t.Fatal("asked Ollama for a model that isn't a desktop model")
	}
	if err := o.Pull(ctx, "gemma4:e2b"); err != nil {
		t.Fatal(err)
	}
	ps := o.Pulls()
	if len(ps) != 1 || !ps[0].Done || ps[0].Error != "" || ps[0].Completed != 10 || ps[0].Total != 10 {
		t.Fatalf("pulls = %+v", ps)
	}
	if missing, _ := o.MissingModels(ctx); len(missing) != 0 {
		t.Fatalf("still missing %v", missing)
	}
}

func TestTheRouterModelIsListedAndPulledLikeTheOthers(t *testing.T) {
	f := &fakeOllama{have: []string{"qwen3.5:4b", "gemma4:e2b"}}
	o := NewOllama(f.server(t).URL)
	ctx := context.Background()
	missing, err := o.MissingModels(ctx)
	if err != nil || len(missing) != 1 || missing[0] != RouterModel {
		t.Fatalf("missing = %v, %v", missing, err)
	}
	if err := o.Pull(ctx, RouterModel); err != nil {
		t.Fatal(err)
	}
	if missing, _ := o.MissingModels(ctx); len(missing) != 0 {
		t.Fatalf("still missing %v", missing)
	}
}

func TestOllamaPullError(t *testing.T) {
	f := &fakeOllama{fail: true}
	o := NewOllama(f.server(t).URL)
	if err := o.Pull(context.Background(), "qwen3.5:4b"); err == nil || !strings.Contains(err.Error(), "disk full") {
		t.Fatalf("err = %v", err)
	}
	if ps := o.Pulls(); len(ps) != 1 || !ps[0].Done || ps[0].Error != "disk full" {
		t.Fatalf("pulls = %+v", ps)
	}
}

func TestEnsureOllama(t *testing.T) {
	ctx := context.Background()
	t.Run("already up: nothing started", func(t *testing.T) {
		r := &fakeRunner{}
		if err := EnsureOllama(ctx, NewOllama((&fakeOllama{}).server(t).URL), r, "ollama.exe", true, nil, time.Second); err != nil {
			t.Fatal(err)
		}
		if len(r.startedCmds()) != 0 {
			t.Fatal("started Ollama although it was up")
		}
	})
	t.Run("not installed", func(t *testing.T) {
		o := NewOllama("http://127.0.0.1:1")
		if err := EnsureOllama(ctx, o, &fakeRunner{}, "", false, nil, time.Second); KindOf(err) != FixOllamaMissing {
			t.Fatalf("err = %v", err)
		}
	})
	t.Run("installed, not running: started detached, waited for", func(t *testing.T) {
		srv := (&fakeOllama{}).server(t)
		// Ollama "starts" when the runner is asked to: until then the
		// client points at a closed port.
		o := NewOllama("http://127.0.0.1:1")
		r := &fakeRunner{onStart: func(c Cmd) *fakeProcess { o.BaseURL = srv.URL; return newFakeProcess() }}
		if err := EnsureOllama(ctx, o, r, `C:\Ollama\ollama.exe`, true, []string{"OLLAMA_MODELS=D:\\m"}, 5*time.Second); err != nil {
			t.Fatal(err)
		}
		c := r.startedCmds()
		if len(c) != 1 || !c[0].Detached || len(c[0].Args) != 1 || c[0].Args[0] != "serve" {
			t.Fatalf("started %+v", c)
		}
		if env := envMap(c[0].Env); env["OLLAMA_MODELS"] != `D:\m` || env["OLLAMA_HOST"] != "127.0.0.1:1" {
			t.Fatalf("Ollama didn't get the user's environment: %v", env)
		}
	})
	t.Run("started but never answers", func(t *testing.T) {
		o := NewOllama("http://127.0.0.1:1")
		if err := EnsureOllama(ctx, o, &fakeRunner{}, "ollama app.exe", false, nil, 600*time.Millisecond); KindOf(err) != FixOllamaNotRunning {
			t.Fatalf("err = %v", err)
		}
	})
}

func TestFindOllama(t *testing.T) {
	if p, _ := FindOllama("none", func(string) string { return "" }); p != "" {
		t.Fatalf("none found %q", p)
	}
	local := t.TempDir()
	dir := filepath.Join(local, "Programs", "Ollama")
	_ = os.MkdirAll(dir, 0o700)
	_ = os.WriteFile(filepath.Join(dir, "ollama app.exe"), nil, 0o600)
	p, serve := FindOllama("", func(k string) string {
		if k == "LOCALAPPDATA" {
			return local
		}
		return ""
	})
	if p != filepath.Join(dir, "ollama app.exe") || serve {
		t.Fatalf("found %q serve=%v", p, serve)
	}
	if p, serve := FindOllama(`C:\x\ollama.exe`, nil); p != `C:\x\ollama.exe` || !serve {
		t.Fatalf("override %q %v", p, serve)
	}
}

func TestSecretsAreCreatedOnceAndKept(t *testing.T) {
	path := filepath.Join(t.TempDir(), "secrets.json")
	now := time.Date(2026, 11, 29, 10, 0, 0, 0, time.UTC)
	s1, fresh, err := LoadOrCreateSecrets(path, now)
	if err != nil || !fresh {
		t.Fatalf("create: %v fresh=%v", err, fresh)
	}
	seen := map[string]bool{}
	for _, v := range []string{s1.InternalToken, s1.SuperuserPassword, s1.APIPassword, s1.AIServicePassword} {
		if len(v) < 32 || seen[v] {
			t.Fatalf("weak or repeated secret %q", v)
		}
		seen[v] = true
	}
	s2, fresh, err := LoadOrCreateSecrets(path, now.Add(time.Hour))
	if err != nil || fresh || s2 != s1 {
		t.Fatalf("reload changed the secrets: %v fresh=%v", err, fresh)
	}
	if _, err := auth.NormalizeEmail(s1.OwnerEmail); err != nil {
		t.Fatalf("owner email %q is not one the API accepts: %v", s1.OwnerEmail, err)
	}
	_ = os.WriteFile(path, []byte("{not json"), 0o600)
	if _, _, err := LoadOrCreateSecrets(path, now); KindOf(err) != FixDataFolder {
		t.Fatalf("a damaged file was replaced: %v", err)
	}
	if data, _ := os.ReadFile(path); string(data) != "{not json" {
		t.Fatal("the damaged file was overwritten")
	}
}

func TestChoosePorts(t *testing.T) {
	busy := map[int]bool{54329: true}
	free := func(p int) bool { return !busy[p] }
	st := State{Ports: map[string]int{"api": 60001}}
	if err := ChoosePorts(&st, free); err != nil {
		t.Fatal(err)
	}
	if st.Ports["api"] != 60001 {
		t.Errorf("api lost its remembered port: %v", st.Ports)
	}
	if st.Ports["ai"] != 59000 {
		t.Errorf("ai didn't get its preferred port: %v", st.Ports)
	}
	if p := st.Ports["postgres"]; p == 54329 || p == 0 || p == st.Ports["ai"] || p == st.Ports["api"] {
		t.Errorf("postgres port %d: busy, unset or shared", p)
	}
	// Remembered across runs.
	path := filepath.Join(t.TempDir(), "state.json")
	st.Version, st.StatusPort, st.StatusKey = "1.0.0", 5000, "k"
	if err := SaveState(path, st); err != nil {
		t.Fatal(err)
	}
	if got := LoadState(path); got.Ports["postgres"] != st.Ports["postgres"] || got.Version != "1.0.0" || got.StatusPort != 5000 {
		t.Errorf("state reloaded as %+v", got)
	}
	if got := LoadState(filepath.Join(t.TempDir(), "none.json")); got.Ports == nil {
		t.Error("a missing state has no ports map")
	}
}

func TestPruneBackupsKeepsNewestThree(t *testing.T) {
	dir := t.TempDir()
	names := []string{"2026-01-01-000000-v1.0.0.dump", "2026-02-01-000000-v1.1.0.dump", "2026-03-01-000000-v1.2.0.dump",
		"2026-04-01-000000-v1.3.0.dump", "2026-05-01-000000-v1.4.0.dump", "notes.txt"}
	for _, n := range names {
		_ = os.WriteFile(filepath.Join(dir, n), nil, 0o600)
	}
	if err := PruneBackups(dir, 3); err != nil {
		t.Fatal(err)
	}
	var left []string
	entries, _ := os.ReadDir(dir)
	for _, e := range entries {
		left = append(left, e.Name())
	}
	want := "2026-03-01-000000-v1.2.0.dump,2026-04-01-000000-v1.3.0.dump,2026-05-01-000000-v1.4.0.dump,notes.txt"
	if strings.Join(left, ",") != want {
		t.Fatalf("left %v", left)
	}
}

func TestBackupRunsPgDumpWithoutThePasswordInItsArguments(t *testing.T) {
	dir := t.TempDir()
	L := Layout{AppDir: filepath.Join(dir, "app"), DataDir: filepath.Join(dir, "data")}
	if err := L.PrepareDataDir(); err != nil {
		t.Fatal(err)
	}
	r := &fakeRunner{}
	pg := &Postgres{L: L, Port: 54329, Password: "s3cret", Run: r}
	out, err := pg.Backup(context.Background(), "v1.2.0", time.Date(2026, 11, 29, 9, 8, 7, 0, time.UTC), 3)
	if err != nil {
		t.Fatal(err)
	}
	if filepath.Base(out) != "2026-11-29-090807-v1.2.0.dump" {
		t.Errorf("backup named %s", out)
	}
	c := r.ran[0]
	if strings.Contains(strings.Join(c.Args, " "), "s3cret") || envMap(c.Env)["PGPASSWORD"] != "s3cret" {
		t.Errorf("pg_dump args %v", c.Args)
	}
	r.runErr = errors.New("exit status 1")
	if _, err := pg.Backup(context.Background(), "v1", time.Now(), 3); KindOf(err) != FixMigrationFailed {
		t.Errorf("a failed backup is %v", err)
	}
}

func TestInitWritesAndRemovesThePasswordFile(t *testing.T) {
	dir := t.TempDir()
	L := Layout{AppDir: filepath.Join(dir, "app"), DataDir: filepath.Join(dir, "data")}
	_ = L.PrepareDataDir()
	r := &fakeRunner{}
	pg := &Postgres{L: L, Port: 54329, Password: "pw", Run: r}
	if err := pg.Init(context.Background()); err != nil {
		t.Fatal(err)
	}
	args := strings.Join(r.ran[0].Args, " ")
	for _, want := range []string{"--auth=scram-sha-256", "--encoding=UTF8", "--locale-provider=builtin", "-U postgres"} {
		if !strings.Contains(args, want) {
			t.Errorf("initdb lacks %s: %s", want, args)
		}
	}
	if _, err := os.Stat(filepath.Join(L.DataDir, ".pwfile")); !os.IsNotExist(err) {
		t.Error("the password file was left behind")
	}
	log, _ := os.ReadFile(L.Log("postgres-tools.log"))
	if strings.Contains(string(log), "pw\n") || !strings.Contains(string(log), "--pwfile=<file>") {
		t.Errorf("tools log: %s", log)
	}
}

func TestConfigureListensOnLoopbackOnly(t *testing.T) {
	dir := t.TempDir()
	L := Layout{DataDir: dir}
	_ = os.MkdirAll(L.PGData(), 0o700)
	_ = os.WriteFile(filepath.Join(L.PGData(), "postgresql.conf"), []byte("#listen_addresses = 'localhost'\n"), 0o600)
	pg := &Postgres{L: L, Port: 61000}
	for i := 0; i < 2; i++ {
		if err := pg.configure(); err != nil {
			t.Fatal(err)
		}
	}
	conf, _ := os.ReadFile(filepath.Join(L.PGData(), "postgresql.conf"))
	if strings.Count(string(conf), "include_if_exists = 'intellidocs.conf'") != 1 {
		t.Errorf("include added %d times", strings.Count(string(conf), "include_if_exists"))
	}
	own, _ := os.ReadFile(filepath.Join(L.PGData(), "intellidocs.conf"))
	if !strings.Contains(string(own), "listen_addresses = '127.0.0.1'") || !strings.Contains(string(own), "port = 61000") {
		t.Errorf("intellidocs.conf: %s", own)
	}
}

// A unique-violation's DETAIL prints the index key (an MRN), and the launcher
// keeps Postgres's output in logs\postgres.log, so the cluster logs errors
// tersely: no DETAIL, HINT, CONTEXT or QUERY.
func TestConfigureKeepsKeyValuesOutOfTheServerLog(t *testing.T) {
	dir := t.TempDir()
	L := Layout{DataDir: dir}
	_ = os.MkdirAll(L.PGData(), 0o700)
	_ = os.WriteFile(filepath.Join(L.PGData(), "postgresql.conf"), []byte(""), 0o600)
	pg := &Postgres{L: L, Port: 61000}
	if err := pg.configure(); err != nil {
		t.Fatal(err)
	}
	own, _ := os.ReadFile(filepath.Join(L.PGData(), "intellidocs.conf"))
	if !strings.Contains(string(own), "log_error_verbosity = terse") {
		t.Errorf("intellidocs.conf lacks terse error logging: %s", own)
	}
}

func TestEveryFixHasAPage(t *testing.T) {
	L := Layout{AppDir: `C:\app`, DataDir: `C:\data`}
	kinds := []FixKind{FixBrokenInstall, FixDataFolder, FixLowDisk, FixPort, FixDatabase, FixMigrationRefused,
		FixMigrationFailed, FixService, FixOllamaNotLocal, FixOllamaMissing, FixOllamaNotRunning, FixModelsMissing, FixPullFailed,
		FixRestoreFailed}
	seen := map[string]bool{}
	for _, k := range kinds {
		f := FixFor(Failuref(k, "detail"), L)
		if f.Kind != k || f.Title == "" || f.What == "" || len(f.Steps) == 0 {
			t.Errorf("%s: incomplete page %+v", k, f)
		}
		if seen[f.Title] {
			t.Errorf("%s: title %q used twice", k, f.Title)
		}
		seen[f.Title] = true
	}
	if d := detailOf(Failuref(FixOllamaMissing, "no Ollama program found")); d != "no Ollama program found" {
		t.Errorf("details repeat the kind: %q", d)
	}
	if d := detailOf(Failure(FixDatabase, errors.New("refused"))); d != "refused" {
		t.Errorf("details %q", d)
	}
	if FixFor(errors.New("plain"), L).Kind != FixService {
		t.Error("an unclassified error has no page")
	}
}

func TestMissingPartsIsABrokenInstall(t *testing.T) {
	dir := t.TempDir()
	l := New(Options{Layout: Layout{AppDir: filepath.Join(dir, "app"), DataDir: filepath.Join(dir, "data")}, Runner: &fakeRunner{}})
	if err := l.Start(context.Background()); KindOf(err) != FixBrokenInstall {
		t.Fatalf("err = %v", err)
	}
	if st := l.Status(); st.Phase != "needs_attention" || st.Fix == nil || st.Fix.Kind != FixBrokenInstall {
		t.Fatalf("status %+v", st)
	}
	if _, err := os.Stat(filepath.Join(dir, "data")); !os.IsNotExist(err) {
		t.Error("a broken install made a data folder")
	}
}

// healthServer answers path with 200 once ready is true.
func healthServer(t *testing.T, path string, ready *atomic.Bool) (*httptest.Server, int) {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == path && ready.Load() {
			w.WriteHeader(http.StatusOK)
			return
		}
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	t.Cleanup(srv.Close)
	return srv, srv.Listener.Addr().(*net.TCPAddr).Port
}

func testLauncher(t *testing.T, r Runner, environ []string) *Launcher {
	t.Helper()
	dir := t.TempDir()
	L := Layout{AppDir: filepath.Join(dir, "app"), DataDir: filepath.Join(dir, "data")}
	if err := L.PrepareDataDir(); err != nil {
		t.Fatal(err)
	}
	l := New(Options{Layout: L, Runner: r, Environ: environ, Version: "1.2.3", HealthTimeout: 3 * time.Second})
	l.secrets = Secrets{InternalToken: "itok", SuperuserPassword: "su", APIPassword: "apipw", AIServicePassword: "aipw", OwnerEmail: OwnerEmail}
	l.state = State{Ports: map[string]int{"postgres": 54329}}
	l.pg = &Postgres{L: L, Port: 54329, Password: "su", Run: r}
	t.Cleanup(func() { l.Stop(context.Background()) }) // closes the logs before TempDir is removed
	return l
}

func TestAIServiceIsAlwaysLocalOllamaInDesktopMode(t *testing.T) {
	var ready atomic.Bool
	ready.Store(true)
	_, port := healthServer(t, "/health", &ready)
	r := &fakeRunner{}
	hostile := []string{`SystemRoot=C:\Windows`, "INTELLIDOCS_PRIMARY_PROVIDER=gemini", "INTELLIDOCS_FALLBACK_PROVIDER=gemini",
		"INTELLIDOCS_SYNTHETIC_DEPLOYMENT=1", "INTELLIDOCS_PRIMARY_BASE_URL=https://cloud.example", "OLLAMA_HOST=10.1.1.1",
		"GEMINI_API_KEY=k", "INTELLIDOCS_PRIMARY_MODEL=other"}
	l := testLauncher(t, r, hostile)
	l.state.Ports["ai"] = port
	if err := l.startAI("http://127.0.0.1:11434"); err != nil {
		t.Fatal(err)
	}
	env := envMap(r.startedCmds()[0].Env)
	want := map[string]string{"INTELLIDOCS_MODE": "desktop", "INTELLIDOCS_PRIMARY_PROVIDER": "ollama", "INTELLIDOCS_FALLBACK_PROVIDER": "ollama",
		"OLLAMA_HOST": "http://127.0.0.1:11434", "INTELLIDOCS_WORKER": "1", "INTELLIDOCS_CODE_VERSION": "1.2.3", "INTERNAL_API_TOKEN": "itok"}
	for k, v := range want {
		if env[k] != v {
			t.Errorf("%s = %q, want %q", k, env[k], v)
		}
	}
	for _, k := range []string{"INTELLIDOCS_SYNTHETIC_DEPLOYMENT", "INTELLIDOCS_PRIMARY_BASE_URL", "GEMINI_API_KEY", "INTELLIDOCS_PRIMARY_MODEL"} {
		if _, ok := env[k]; ok {
			t.Errorf("%s reached the AI service", k)
		}
	}
	if !strings.Contains(env["DATABASE_URL"], "intellidocs_ai:aipw@127.0.0.1:54329/intellidocs") {
		t.Errorf("DATABASE_URL = %q", env["DATABASE_URL"])
	}
}

func TestAPIGetsDesktopSettings(t *testing.T) {
	var ready atomic.Bool
	ready.Store(true)
	_, port := healthServer(t, "/api/healthz", &ready)
	r := &fakeRunner{}
	l := testLauncher(t, r, nil)
	l.state.Ports["api"], l.state.Ports["ai"] = port, 59000
	if err := l.startAPI(); err != nil {
		t.Fatal(err)
	}
	env := envMap(r.startedCmds()[0].Env)
	if env["INTELLIDOCS_MODE"] != "desktop" || env["INTELLIDOCS_DESKTOP_OWNER"] != OwnerEmail || env["COOKIE_SECURE"] != "true" ||
		!strings.Contains(env["ALLOWED_HOSTS"], "127.0.0.1:") || env["INSIGHTS_SERVICE_URL"] != "http://127.0.0.1:59000" ||
		!strings.Contains(env["DATABASE_URL"], "intellidocs_api:apipw@") {
		t.Errorf("api env %v", env)
	}
}

func TestStartChildWaitsForHealthAndReportsAnExit(t *testing.T) {
	t.Run("healthy after a while", func(t *testing.T) {
		var ready atomic.Bool
		_, port := healthServer(t, "/health", &ready)
		r := &fakeRunner{onStart: func(Cmd) *fakeProcess {
			go func() { time.Sleep(400 * time.Millisecond); ready.Store(true) }()
			return newFakeProcess()
		}}
		l := testLauncher(t, r, nil)
		l.state.Ports["ai"] = port
		if err := l.startAI(""); err != nil {
			t.Fatal(err)
		}
		if l.Status().Parts["ai"] != "running" {
			t.Fatalf("parts %v", l.Status().Parts)
		}
	})
	t.Run("exits while starting", func(t *testing.T) {
		var ready atomic.Bool
		_, port := healthServer(t, "/health", &ready)
		r := &fakeRunner{onStart: func(Cmd) *fakeProcess {
			p := newFakeProcess()
			go func() { time.Sleep(100 * time.Millisecond); p.exit(errors.New("exit status 3")) }()
			return p
		}}
		l := testLauncher(t, r, nil)
		l.state.Ports["ai"] = port
		err := l.startAI("")
		if KindOf(err) != FixService || !strings.Contains(err.Error(), "exit status 3") {
			t.Fatalf("err = %v", err)
		}
	})
	t.Run("never healthy", func(t *testing.T) {
		var ready atomic.Bool
		_, port := healthServer(t, "/health", &ready)
		l := testLauncher(t, &fakeRunner{}, nil)
		l.o.HealthTimeout = 500 * time.Millisecond
		l.state.Ports["ai"] = port
		if err := l.startAI(""); KindOf(err) != FixService || !strings.Contains(err.Error(), "didn't answer") {
			t.Fatalf("err = %v", err)
		}
	})
	t.Run("exits after starting: needs attention", func(t *testing.T) {
		var ready atomic.Bool
		ready.Store(true)
		_, port := healthServer(t, "/health", &ready)
		p := newFakeProcess()
		l := testLauncher(t, &fakeRunner{onStart: func(Cmd) *fakeProcess { return p }}, nil)
		l.state.Ports["ai"] = port
		if err := l.startAI(""); err != nil {
			t.Fatal(err)
		}
		p.exit(errors.New("crashed"))
		deadline := time.Now().Add(2 * time.Second)
		for l.Status().Phase != "needs_attention" && time.Now().Before(deadline) {
			time.Sleep(20 * time.Millisecond)
		}
		if st := l.Status(); st.Phase != "needs_attention" || st.Parts["ai"] != "stopped" {
			t.Fatalf("status %+v", st)
		}
	})
}

func TestStopEndsTheServicesInOrder(t *testing.T) {
	var ready atomic.Bool
	ready.Store(true)
	_, aiPort := healthServer(t, "/health", &ready)
	_, apiPort := healthServer(t, "/api/healthz", &ready)
	var procs []*fakeProcess
	r := &fakeRunner{onStart: func(Cmd) *fakeProcess { p := newFakeProcess(); procs = append(procs, p); return p }}
	l := testLauncher(t, r, nil)
	l.state.Ports["ai"], l.state.Ports["api"] = aiPort, apiPort
	if err := l.startAI(""); err != nil {
		t.Fatal(err)
	}
	if err := l.startAPI(); err != nil {
		t.Fatal(err)
	}
	l.Stop(context.Background())
	if !procs[0].wasStopped() || !procs[1].wasStopped() {
		t.Fatal("a service wasn't stopped")
	}
	if st := l.Status(); st.Phase != "stopped" || st.Fix != nil {
		t.Fatalf("an ordered stop reported %+v", st)
	}
}

func TestCheckOllamaReportsMissingModels(t *testing.T) {
	f := &fakeOllama{have: []string{"qwen3.5:4b", RouterModel}}
	srv := f.server(t)
	l := testLauncher(t, &fakeRunner{}, nil)
	l.ollama = NewOllama(srv.URL)
	missing, err := l.CheckOllama(context.Background(), time.Second)
	if err != nil || len(missing) != 1 {
		t.Fatalf("missing %v, %v", missing, err)
	}
	if st := l.Status(); st.Fix == nil || st.Fix.Kind != FixModelsMissing || len(st.Missing) != 1 {
		t.Fatalf("status %+v", st)
	}
	if err := l.Pull(context.Background(), "gemma4:e2b"); err != nil {
		t.Fatal(err)
	}
	if st := l.Status(); st.Fix != nil || st.Phase != "running" || len(st.Missing) != 0 {
		t.Fatalf("after the pull: %+v", st)
	}
}

func TestCheckOllamaWhenOllamaIsNotInstalled(t *testing.T) {
	l := testLauncher(t, &fakeRunner{}, nil)
	l.o.OllamaExe = "none"
	l.ollama = NewOllama("http://127.0.0.1:1")
	if _, err := l.CheckOllama(context.Background(), time.Second); KindOf(err) != FixOllamaMissing {
		t.Fatalf("err = %v", err)
	}
	if st := l.Status(); st.Fix == nil || st.Fix.Kind != FixOllamaMissing {
		t.Fatalf("status %+v", st)
	}
}

// The self-test signs in with a launch token, as the window does.
func TestCheckSignInExchangesALaunchToken(t *testing.T) {
	ownerOK := true
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == http.MethodPost && r.URL.Path == "/api/internal/desktop/launch-token" && r.Header.Get("X-Internal-Token") == "itok":
			_, _ = w.Write([]byte(`{"token":"abc"}`))
		case r.Method == http.MethodPost && r.URL.Path == "/api/auth/desktop-launch" && r.Header.Get("X-Requested-With") != "":
			var body struct{ Token string }
			if json.NewDecoder(r.Body).Decode(&body) != nil || body.Token != "abc" {
				w.WriteHeader(http.StatusUnauthorized)
				return
			}
			if !ownerOK {
				http.Error(w, "the owner account is missing", http.StatusConflict)
				return
			}
			_, _ = w.Write([]byte(`{"id":"u1"}`))
		default:
			w.WriteHeader(http.StatusForbidden)
		}
	}))
	defer srv.Close()
	port := srv.Listener.Addr().(*net.TCPAddr).Port
	if err := CheckSignIn(context.Background(), srv.Client(), port, "itok"); err != nil {
		t.Fatalf("sign-in: %v", err)
	}
	ownerOK = false
	if err := CheckSignIn(context.Background(), srv.Client(), port, "itok"); err == nil || !strings.Contains(err.Error(), "409") {
		t.Fatalf("an owner who can't sign in: %v", err)
	}
}

func TestMintLaunchURL(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/api/internal/desktop/launch-token" ||
			r.Header.Get("X-Internal-Token") != "itok" || r.Header.Get("X-Requested-With") == "" {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		_, _ = w.Write([]byte(`{"token":"abc"}`))
	}))
	defer srv.Close()
	port := srv.Listener.Addr().(*net.TCPAddr).Port
	url, err := MintLaunchURL(context.Background(), srv.Client(), port, "itok")
	if err != nil || !strings.HasSuffix(url, "/#launch=abc") || !strings.HasPrefix(url, "http://127.0.0.1:") {
		t.Fatalf("url %q, %v", url, err)
	}
	if _, err := MintLaunchURL(context.Background(), srv.Client(), port, "wrong"); err == nil {
		t.Fatal("minted with the wrong token")
	}
}
