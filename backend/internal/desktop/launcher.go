package desktop

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

// minFreeBytes is the free space a first run needs: the database, a few
// documents and room for backups.
const minFreeBytes = 2 << 30

// Options configure a Launcher. Zero values are the installed defaults.
type Options struct {
	Layout  Layout
	Version string
	// OllamaExe overrides where Ollama is looked for ("none": nowhere). A
	// test flag only; never read from the environment.
	OllamaExe string
	Runner    Runner
	// Environ is the launcher's own environment, which only Ollama sees
	// unchanged; Getenv reads it.
	Environ []string
	Getenv  func(string) string
	Now     func() time.Time
	Log     *log.Logger
	// Worker false starts the AI service without its document worker (the
	// self-test).
	NoWorker bool
	// SkipOllama leaves Ollama out of start-up (the self-test).
	SkipOllama bool
	// FreeBytes reports free disk space (tests fake it).
	FreeBytes     func(string) (uint64, error)
	PortFree      func(int) bool
	HealthTimeout time.Duration
	StopGrace     time.Duration
	// UpdateIdleTimeout ends an update download that has sent nothing for
	// this long; UpdateTimeout ends one that has run this long in all.
	UpdateIdleTimeout time.Duration
	UpdateTimeout     time.Duration
	// OnUpdate is handed a checked installer after the backup made before
	// an update: it stops IntelliDocs and runs the installer
	// (docs/adr/0016-updates-from-the-app.md). nil: no updates from here.
	OnUpdate func(installer Installer)
	// UpdateURL, UpdateKey and UpdateClient replace the latest-release
	// address, the release key and the HTTP client: for the tests only.
	UpdateURL    string
	UpdateKey    ed25519.PublicKey
	UpdateClient *http.Client
	// UpdateIdleTimer starts the idle timer of one download, calling f once
	// it runs out: time.AfterFunc, or a test's own timer so a stall is
	// given up on when the test says, whatever the machine's load.
	UpdateIdleTimer func(d time.Duration, f func()) IdleTimer
	// BeforeMigrate runs once the database is up and before intellidocs is
	// created or migrated: the self-test's upgrade check loads an older
	// release's database there (SeedFixture). nil: nothing.
	BeforeMigrate func(ctx context.Context, pg *Postgres) error
}

// Status is what the tray and the status page show.
type Status struct {
	Phase   string            `json:"phase"` // starting, running, needs_attention, stopping, stopped
	Fix     *Fix              `json:"fix,omitempty"`
	Detail  string            `json:"detail,omitempty"`
	Parts   map[string]string `json:"parts"` // postgres, ai, api -> starting, running, stopped, failed
	Missing []string          `json:"missing_models,omitempty"`
	Pulls   []PullState       `json:"pulls,omitempty"`
	Version string            `json:"version"`
	DataDir string            `json:"data_folder"`
	LogsDir string            `json:"logs_folder"`
	AppURL  string            `json:"app_url,omitempty"` // without a token
	// Operation is a backup or restore under way ("backup", "restore"), and
	// OperationResult what the last one ended with, in a sentence.
	Operation       string `json:"operation,omitempty"`
	OperationResult string `json:"operation_result,omitempty"`
	// Update is the last check for updates and what came of it.
	Update *Update `json:"update,omitempty"`
	// Sig is what the status page shows, in one string: the page reloads
	// when it changes.
	Sig string `json:"sig"`
}

// Launcher runs the desktop stack.
type Launcher struct {
	o       Options
	state   State
	secrets Secrets
	pg      *Postgres
	ollama  *Ollama
	http    *http.Client
	// ollamaURL is the Ollama the AI service was started with, for a
	// restart after a restore.
	ollamaURL string
	// db is the database side of backups and restores; nil is the live
	// cluster (liveDB). The tests set a fake.
	db backupDB
	// release is the update the last check found.
	release *release
	// migrated is what this start's Migrate did.
	migrated MigrateResult

	mu      sync.Mutex
	status  Status
	apiPort int // this run's, once chosen; read by the window's checks
	ai      Process
	api     Process
	// watchers are the goroutines that wait on each child; Stop waits for
	// them, so every log file is closed when it returns.
	watchers sync.WaitGroup
}

func New(o Options) *Launcher {
	if o.Runner == nil {
		o.Runner = NewOSRunner()
	}
	if o.Environ == nil {
		o.Environ = os.Environ()
	}
	if o.Getenv == nil {
		o.Getenv = os.Getenv
	}
	if o.Now == nil {
		o.Now = time.Now
	}
	if o.Log == nil {
		o.Log = log.New(io.Discard, "", 0)
	}
	if o.FreeBytes == nil {
		o.FreeBytes = FreeBytes
	}
	if o.HealthTimeout == 0 {
		o.HealthTimeout = 3 * time.Minute // a frozen Python service is slow to import on a cold disk
	}
	if o.StopGrace == 0 {
		o.StopGrace = 20 * time.Second
	}
	if o.UpdateIdleTimeout == 0 {
		o.UpdateIdleTimeout = time.Minute
	}
	if o.UpdateTimeout == 0 {
		o.UpdateTimeout = 30 * time.Minute
	}
	if o.UpdateIdleTimer == nil {
		o.UpdateIdleTimer = func(d time.Duration, f func()) IdleTimer { return time.AfterFunc(d, f) }
	}
	if o.Version == "" {
		o.Version = "dev"
	}
	return &Launcher{o: o, http: &http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{Proxy: nil}},
		status: Status{Phase: "starting", Parts: map[string]string{}, Version: o.Version,
			DataDir: o.Layout.DataDir, LogsDir: o.Layout.Logs()}}
}

func (l *Launcher) logf(format string, args ...any) { l.o.Log.Printf(format, args...) }

// Status is a copy of the current status.
func (l *Launcher) Status() Status {
	l.mu.Lock()
	defer l.mu.Unlock()
	s := l.status
	s.Parts = map[string]string{}
	for k, v := range l.status.Parts {
		s.Parts[k] = v
	}
	if l.ollama != nil {
		s.Pulls = l.ollama.Pulls()
	}
	s.Sig = s.Phase + "|" + strings.Join(s.Missing, ",") + "|" + s.Operation + "|" + s.OperationResult
	if s.Fix != nil {
		s.Sig += "|" + string(s.Fix.Kind)
	}
	if l.status.Update != nil {
		u := *l.status.Update
		s.Update = &u
		s.Sig += "|" + u.State + "|" + u.Version + "|" + u.Message
	}
	parts := make([]string, 0, len(s.Parts))
	for k, v := range s.Parts {
		parts = append(parts, k+"="+v)
	}
	sort.Strings(parts)
	s.Sig += "|" + strings.Join(parts, ",")
	return s
}

func (l *Launcher) setPart(part, state string) {
	l.mu.Lock()
	l.status.Parts[part] = state
	l.mu.Unlock()
}

func (l *Launcher) fail(err error) error {
	fix := FixFor(err, l.o.Layout)
	l.mu.Lock()
	l.status.Phase = "needs_attention"
	l.status.Fix = &fix
	l.status.Detail = detailOf(err)
	l.mu.Unlock()
	l.logf("needs attention: %s: %v", fix.Kind, err)
	return err
}

// Ports is this run's ports, after Start has chosen them.
func (l *Launcher) Ports() map[string]int { return l.state.Ports }

// APIPort is the API's port once Start has chosen it, else 0. Safe to
// call while Start runs.
func (l *Launcher) APIPort() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.apiPort
}

// Secrets is the data folder's secrets, after Start has read them.
func (l *Launcher) Secrets() Secrets { return l.secrets }

// Migrated is what the last Start's migration did: the backup it took
// first and the files it applied.
func (l *Launcher) Migrated() MigrateResult { return l.migrated }

// AppURL is the app's address (no token).
func (l *Launcher) AppURL() string {
	return fmt.Sprintf("http://127.0.0.1:%d/", l.state.Ports["api"])
}

// Start brings up the database, the AI service and the API, in that order,
// each only once the one before answers. On a failure the status names its
// fix and Start returns the error; what started stays up for Stop.
func (l *Launcher) Start(ctx context.Context) error {
	L := l.o.Layout
	if missing := L.Missing(); len(missing) > 0 {
		return l.fail(Failuref(FixBrokenInstall, "missing: %v", missing))
	}
	if err := L.PrepareDataDir(); err != nil {
		return l.fail(err)
	}
	// The installer of an update already installed, or given up on.
	_ = os.RemoveAll(L.Updates())
	var err error
	var fresh bool
	if l.secrets, fresh, err = LoadOrCreateSecrets(L.SecretsFile(), l.o.Now()); err != nil {
		return l.fail(err)
	}
	l.state = LoadState(L.StateFile())
	if err := ChoosePorts(&l.state, l.o.PortFree); err != nil {
		return l.fail(err)
	}
	l.mu.Lock()
	l.apiPort = l.state.Ports["api"]
	l.mu.Unlock()
	env := ChildEnv(l.o.Environ, []string{L.PGBin()}, nil)
	l.pg = &Postgres{L: L, Port: l.state.Ports["postgres"], Password: l.secrets.SuperuserPassword, Run: l.o.Runner, Env: env}

	if !l.pg.Initialized() {
		if free, err := l.o.FreeBytes(L.DataDir); err == nil && free < minFreeBytes {
			return l.fail(Failuref(FixLowDisk, "%d MB free", free>>20))
		}
		if !fresh {
			l.logf("secrets exist but the database doesn't: setting up the database again")
		}
		l.logf("first run: creating the database cluster")
		l.setPart("postgres", "initialising")
		if err := l.pg.Init(ctx); err != nil {
			l.setPart("postgres", "failed")
			return l.fail(err)
		}
	}
	l.setPart("postgres", "starting")
	if err := l.pg.Start(ctx); err != nil {
		l.setPart("postgres", "failed")
		return l.fail(err)
	}
	l.setPart("postgres", "running")

	if l.o.BeforeMigrate != nil {
		if err := l.o.BeforeMigrate(ctx, l.pg); err != nil {
			return l.fail(err)
		}
	}
	created, err := l.pg.EnsureDatabase(ctx)
	if err != nil {
		return l.fail(err)
	}
	res, err := Migrate(ctx, l.pg, l.secrets, created, l.state.Version, l.o.Now())
	if err != nil {
		return l.fail(err)
	}
	l.migrated = res
	if res.Backup != "" {
		l.logf("backed up the database to %s before upgrading", res.Backup)
	}
	for _, f := range res.Applied {
		l.logf("applied migration %04d_%s", f.Version, f.Name)
	}
	if made, err := EnsureOwner(ctx, l.pg, l.secrets, OwnerName(), l.o.Now()); err != nil {
		return l.fail(err)
	} else if made {
		l.logf("set up the owner account")
	}
	if err := l.rebaseUploads(ctx); err != nil {
		return l.fail(Failure(FixDatabase, err))
	}
	l.state.Version = l.o.Version
	if err := SaveState(L.StateFile(), l.state); err != nil {
		return l.fail(Failure(FixDataFolder, err))
	}

	ollamaURL := "http://127.0.0.1:11434"
	if !l.o.SkipOllama {
		if ollamaURL, err = OllamaURL(l.o.Getenv("OLLAMA_HOST")); err != nil {
			return l.fail(err)
		}
	}
	l.ollama = NewOllama(ollamaURL)
	l.ollamaURL = ollamaURL

	if err := l.startAI(ollamaURL); err != nil {
		return l.failUnlessStopping(err)
	}
	if l.stopping() {
		return ErrStopping
	}
	if err := l.startAPI(); err != nil {
		return l.failUnlessStopping(err)
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	if stoppingPhase(l.status.Phase) {
		return ErrStopping
	}
	l.status.Phase = "running"
	l.status.AppURL = l.AppURL()
	return nil
}

// ErrStopping ends a start that Stop overtook: not a failure to show.
var ErrStopping = errors.New("quitting")

func stoppingPhase(phase string) bool { return phase == "stopping" || phase == "stopped" }

// stopping reports whether Stop has begun.
func (l *Launcher) stopping() bool {
	l.mu.Lock()
	defer l.mu.Unlock()
	return stoppingPhase(l.status.Phase)
}

// failUnlessStopping is fail, except while quitting, when a service that
// didn't come up was stopped on purpose.
func (l *Launcher) failUnlessStopping(err error) error {
	if errors.Is(err, ErrStopping) || l.stopping() {
		return ErrStopping
	}
	return l.fail(err)
}

func (l *Launcher) startAI(ollamaURL string) error {
	L := l.o.Layout
	worker := "1"
	if l.o.NoWorker {
		worker = "0"
	}
	port := l.state.Ports["ai"]
	env := aiServiceEnv(L, l.o.Environ, l.pg, l.secrets, l.o.Version, ollamaURL, worker)
	_, err := l.startChild("ai", Cmd{Path: L.AIExe(), Args: []string{"--host", "127.0.0.1", "--port", strconv.Itoa(port)},
		Env: env, Dir: L.AIDir()}, fmt.Sprintf("http://127.0.0.1:%d/health", port), func(p Process) { l.ai = p })
	return err
}

func (l *Launcher) startAPI() error {
	L := l.o.Layout
	port := l.state.Ports["api"]
	hosts := fmt.Sprintf("127.0.0.1:%d,localhost:%d", port, port)
	origins := fmt.Sprintf("http://127.0.0.1:%d,http://localhost:%d", port, port)
	env := ChildEnv(l.o.Environ, []string{L.AppDir}, map[string]string{
		"DATABASE_URL":              l.pg.URL(APIRole, l.secrets.APIPassword, DatabaseName),
		"INTERNAL_API_TOKEN":        l.secrets.InternalToken,
		"HTTP_ADDRESS":              fmt.Sprintf("127.0.0.1:%d", port),
		"UPLOADS_DIR":               L.Uploads(),
		"INSIGHTS_SERVICE_URL":      fmt.Sprintf("http://127.0.0.1:%d", l.state.Ports["ai"]),
		"ALLOWED_ORIGINS":           origins,
		"ALLOWED_HOSTS":             hosts,
		"COOKIE_SECURE":             "true",
		"INTELLIDOCS_APP_URL":       fmt.Sprintf("http://127.0.0.1:%d", port),
		"STATIC_DIR":                L.WebDir(),
		"INTELLIDOCS_MODE":          "desktop",
		"INTELLIDOCS_DESKTOP_OWNER": l.secrets.OwnerEmail,
		"INTELLIDOCS_DATA_DIR":      L.DataDir,
		"INTELLIDOCS_CODE_VERSION":  l.o.Version,
		"INTELLIDOCS_SPANS_FILE":    L.Log("spans-api.jsonl"),
	})
	_, err := l.startChild("api", Cmd{Path: L.APIExe(), Env: env, Dir: L.DataDir},
		fmt.Sprintf("http://127.0.0.1:%d/api/healthz", port), func(p Process) { l.api = p })
	return err
}

// startChild starts a service, its output to logs\<part>.log, and waits
// until health answers 200, or the process exits, or the timeout passes,
// or Stop begins. publish stores the process where Stop finds it (under
// l.mu) as soon as it is started, not once it answers, so a Quit during
// the health wait stops it; one started after Stop took its list is
// stopped here.
func (l *Launcher) startChild(part string, c Cmd, health string, publish func(Process)) (Process, error) {
	logf, err := openLog(l.o.Layout.Log(part + ".log"))
	if err != nil {
		return nil, Failure(FixDataFolder, err)
	}
	fmt.Fprintf(logf, "\n[%s] starting %s %s\n", l.o.Now().Format(time.RFC3339), part, l.o.Version)
	c.Log = logf
	l.setPart(part, "starting")
	p, err := l.o.Runner.Start(c)
	if err != nil {
		logf.Close()
		l.setPart(part, "failed")
		return nil, Failure(FixService, fmt.Errorf("start %s: %w", part, err))
	}
	l.mu.Lock()
	late := stoppingPhase(l.status.Phase)
	if !late {
		publish(p)
		l.watchers.Add(1)
	}
	l.mu.Unlock()
	if late {
		// Stop has already taken its list of processes: stop this one here.
		if err := p.Stop(l.o.StopGrace); err != nil {
			l.logf("%s: %v", part, err)
		}
		logf.Close()
		l.setPart(part, "stopped")
		return p, ErrStopping
	}
	go func() {
		defer l.watchers.Done()
		<-p.Done()
		logf.Close()
		l.mu.Lock()
		stopping := l.status.Phase == "stopping" || l.status.Phase == "stopped" || l.status.Phase == "restoring"
		l.mu.Unlock()
		if !stopping {
			l.logf("%s exited: %v", part, p.Err())
			l.setPart(part, "stopped")
			_ = l.fail(Failuref(FixService, "%s stopped (%v); its log is %s", part, p.Err(), l.o.Layout.Log(part+".log")))
		}
	}()
	deadline := time.Now().Add(l.o.HealthTimeout)
	for {
		if l.healthy(health) {
			l.setPart(part, "running")
			return p, nil
		}
		if l.stopping() {
			return p, ErrStopping // Stop stops it
		}
		select {
		case <-p.Done():
			if l.stopping() {
				return p, ErrStopping
			}
			l.setPart(part, "failed")
			return p, Failuref(FixService, "%s exited while starting (%v); its log is %s", part, p.Err(), l.o.Layout.Log(part+".log"))
		case <-time.After(250 * time.Millisecond):
		}
		if time.Now().After(deadline) {
			l.setPart(part, "failed")
			return p, Failuref(FixService, "%s didn't answer within %s; its log is %s", part, l.o.HealthTimeout, l.o.Layout.Log(part+".log"))
		}
	}
}

func (l *Launcher) healthy(url string) bool {
	resp, err := l.http.Get(url)
	if err != nil {
		return false
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	return resp.StatusCode == http.StatusOK
}

// CheckOllama makes sure Ollama answers (starting the installed one if
// not) and has every desktop model. It returns the missing models; a problem is
// in the status, as its fix.
func (l *Launcher) CheckOllama(ctx context.Context, wait time.Duration) ([]string, error) {
	if l.ollama == nil {
		return nil, errors.New("not started")
	}
	exe, serve := FindOllama(l.o.OllamaExe, l.o.Getenv)
	if err := EnsureOllama(ctx, l.ollama, l.o.Runner, exe, serve, l.o.Environ, wait); err != nil {
		return nil, l.fail(err)
	}
	missing, err := l.ollama.MissingModels(ctx)
	if err != nil {
		return nil, l.fail(Failure(FixOllamaNotRunning, err))
	}
	l.mu.Lock()
	l.status.Missing = missing
	if len(missing) > 0 {
		fix := FixFor(Failuref(FixModelsMissing, "missing %v", missing), l.o.Layout)
		l.status.Phase, l.status.Fix, l.status.Detail = "needs_attention", &fix, ""
	} else if l.status.Fix != nil && isOllamaFix(l.status.Fix.Kind) {
		l.status.Phase, l.status.Fix, l.status.Detail = "running", nil, ""
	}
	l.mu.Unlock()
	return missing, nil
}

func isOllamaFix(k FixKind) bool {
	switch k {
	case FixOllamaMissing, FixOllamaNotRunning, FixModelsMissing, FixPullFailed:
		return true
	}
	return false
}

// Pull downloads one missing model, on the user's click.
func (l *Launcher) Pull(ctx context.Context, model string) error {
	if l.ollama == nil {
		return errors.New("not started")
	}
	if err := l.ollama.Pull(ctx, model); err != nil {
		return l.fail(Failure(FixPullFailed, err))
	}
	_, err := l.CheckOllama(ctx, 0)
	return err
}

// LaunchURL asks the API for a launch token and returns the app's address
// with it in the fragment.
func (l *Launcher) LaunchURL(ctx context.Context) (string, error) {
	return l.LaunchURLFor(ctx, "/")
}

// LaunchURLFor is LaunchURL for a page of the app (AppPath).
func (l *Launcher) LaunchURLFor(ctx context.Context, path string) (string, error) {
	return MintLaunchURLFor(ctx, l.http, l.state.Ports["api"], l.secrets.InternalToken, path)
}

// DocumentEvents asks the running API which documents ended after since
// (FetchEvents), for the notifications.
func (l *Launcher) DocumentEvents(ctx context.Context, since time.Time) ([]DocumentEvent, time.Time, error) {
	return FetchEvents(ctx, l.http, l.state.Ports["api"], l.secrets.InternalToken, since)
}

// CheckSignIn mints a launch token and exchanges it for a session, as the
// window does when it opens: the self-test's proof that the owner can sign
// in, not only that a token can be made.
func CheckSignIn(ctx context.Context, client *http.Client, port int, internalToken string) error {
	link, err := MintLaunchURL(ctx, client, port, internalToken)
	if err != nil {
		return err
	}
	_, token, _ := strings.Cut(link, "#launch=")
	body, _ := json.Marshal(map[string]string{"token": token})
	req, err := http.NewRequestWithContext(ctx, http.MethodPost,
		fmt.Sprintf("http://127.0.0.1:%d/api/auth/desktop-launch", port), bytes.NewReader(body))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Requested-With", "intellidocs")
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("signing in with a launch token: %s", resp.Status)
	}
	return nil
}

// CheckSignIn is the package's CheckSignIn against the running API.
func (l *Launcher) CheckSignIn(ctx context.Context) error {
	return CheckSignIn(ctx, l.http, l.state.Ports["api"], l.secrets.InternalToken)
}

// MintLaunchURL asks the API on port for a launch token. A second
// launcher, finding the first running, uses it too.
func MintLaunchURL(ctx context.Context, client *http.Client, port int, internalToken string) (string, error) {
	return MintLaunchURLFor(ctx, client, port, internalToken, "/")
}

// MintLaunchURLFor is MintLaunchURL for a page of the app: the SPA serves
// the path, takes the token out of the fragment and signs in there.
func MintLaunchURLFor(ctx context.Context, client *http.Client, port int, internalToken, path string) (string, error) {
	base := fmt.Sprintf("http://127.0.0.1:%d", port)
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/api/internal/desktop/launch-token", bytes.NewReader(nil))
	if err != nil {
		return "", err
	}
	req.Header.Set("X-Internal-Token", internalToken)
	req.Header.Set("X-Requested-With", "intellidocs")
	resp, err := client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("launch token: %s", resp.Status)
	}
	var out struct {
		Token string `json:"token"`
	}
	if err := json.NewDecoder(io.LimitReader(resp.Body, 4096)).Decode(&out); err != nil || out.Token == "" {
		return "", fmt.Errorf("launch token: unreadable answer")
	}
	return base + AppPath(path) + "#launch=" + out.Token, nil
}

// Stop ends the API, then the AI service (each asked first, then killed
// after the grace period), then the database.
func (l *Launcher) Stop(ctx context.Context) {
	l.mu.Lock()
	l.status.Phase = "stopping"
	api, ai := l.api, l.ai
	l.mu.Unlock()
	for _, c := range []struct {
		name string
		p    Process
	}{{"api", api}, {"ai", ai}} {
		if c.p == nil {
			continue
		}
		if err := c.p.Stop(l.o.StopGrace); err != nil {
			l.logf("%s: %v", c.name, err)
		}
		l.setPart(c.name, "stopped")
	}
	l.watchers.Wait()
	if l.pg != nil {
		if err := l.pg.Stop(ctx); err != nil {
			l.logf("postgres stop: %v", err)
		}
		l.setPart("postgres", "stopped")
	}
	l.mu.Lock()
	l.status.Phase = "stopped"
	l.mu.Unlock()
}
