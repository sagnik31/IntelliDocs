// Command desktop is IntelliDocs's Windows launcher (intellidocs.exe): it sets up
// and runs the bundled database, the AI service and the API on this
// computer, shows a tray icon, and opens the app in a window of its own,
// signed in.
// See docs/adr/0014-desktop-release.md and docs/desktop.md.
//
// Flags are for testing an install and are never read from the
// environment: --data-dir and --app-dir move the folders, --no-browser
// writes the addresses and notifications to the log instead of showing
// them, --open shows a page of the app (a second start passes it to the
// running one; a notification's click starts intellidocs.exe with
// intellidocs:open?path=<page>, which does the same),
// --devtools-port turns on the window's developer tools, --ollama-exe
// says where Ollama is ("none": nowhere), `intellidocs replay <step_id>` replays
// a stored pipeline step with the bundled AI service, and --selftest starts the whole
// stack once in a temporary data folder, checks it answers, and stops;
// with --upgrade-from <fixture.sql> it first loads that older database and
// checks that the upgrade kept its data.
package main

import (
	"context"
	"crypto/rand"
	_ "embed"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"fyne.io/systray"

	"backend/internal/desktop"
	"backend/internal/desktop/webview"
	"backend/internal/migrate"
)

// version is set at build time: -ldflags "-X main.version=1.2.3".
var version = "dev"

//go:embed icon.ico
var icon []byte

type flags struct {
	dataDir, appDir, ollamaExe string
	noBrowser, selftest, ver   bool
	// open is a page of the app to show (a notification's click).
	open         string
	devtoolsPort int
	// upgradeFrom is an upgrade fixture for the self-test
	// (db/upgrade-fixtures/NNNN_<name>.sql).
	upgradeFrom string
}

func parseFlags(args []string) (flags, error) {
	var f flags
	// A notification's click starts intellidocs.exe with its address
	// (intellidocs:open?path=...): a second start that shows that page.
	if len(args) == 1 {
		if path, ok := desktop.PathFromURI(args[0]); ok {
			f.open = path
			return f, nil
		}
	}
	fs := flag.NewFlagSet("intellidocs", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	fs.StringVar(&f.dataDir, "data-dir", "", "the data folder (default %LOCALAPPDATA%\\IntelliDocs)")
	fs.StringVar(&f.appDir, "app-dir", "", "the program folder (default: this program's)")
	fs.StringVar(&f.ollamaExe, "ollama-exe", "", "the Ollama program to start; none for nowhere")
	fs.BoolVar(&f.noBrowser, "no-browser", false, "log the addresses instead of opening them")
	fs.StringVar(&f.open, "open", "", "a page of the app to show, such as /documents")
	fs.IntVar(&f.devtoolsPort, "devtools-port", 0, "testing only: the window's developer tools and remote debugging on this port")
	fs.BoolVar(&f.selftest, "selftest", false, "start once in a temporary data folder, check, stop")
	fs.StringVar(&f.upgradeFrom, "upgrade-from", "", "with --selftest: load this upgrade fixture first and check the upgrade kept its data")
	fs.BoolVar(&f.ver, "version", false, "print the version")
	if err := fs.Parse(args); err != nil {
		return f, err
	}
	if fs.NArg() > 0 {
		return f, fmt.Errorf("unexpected argument %q", fs.Arg(0))
	}
	if f.upgradeFrom != "" && (!f.selftest || f.dataDir != "") {
		return f, fmt.Errorf("--upgrade-from goes with --selftest, in a temporary data folder (no --data-dir)")
	}
	return f, nil
}

func layoutFor(f flags) (desktop.Layout, error) {
	l, err := desktop.DefaultLayout()
	if err != nil {
		return l, err
	}
	if f.appDir != "" {
		l.AppDir = f.appDir
	}
	if f.dataDir != "" {
		l.DataDir = f.dataDir
	}
	l.AppDir, _ = filepath.Abs(l.AppDir)
	l.DataDir, _ = filepath.Abs(l.DataDir)
	return l, nil
}

// parseReplay reads `replay [--data-dir D] [--app-dir A] <step_id>`.
func parseReplay(args []string) (flags, string, error) {
	var f flags
	fs := flag.NewFlagSet("intellidocs replay", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	fs.StringVar(&f.dataDir, "data-dir", "", "the data folder")
	fs.StringVar(&f.appDir, "app-dir", "", "the program folder")
	if err := fs.Parse(args); err != nil {
		return f, "", err
	}
	if fs.NArg() != 1 {
		return f, "", fmt.Errorf("usage: intellidocs replay [--data-dir D] <step_id>")
	}
	return f, fs.Arg(0), nil
}

// replay runs `intellidocs.exe replay <step_id>` in the console it was started
// from and returns its exit code (0 the same reply, 1 a different one, 2
// it couldn't replay). See docs/adr/0006-durable-traceable-runs.md.
func replay(args []string) int {
	desktop.AttachParentConsole()
	f, stepID, err := parseReplay(args)
	if err != nil {
		fmt.Fprintln(os.Stderr, "intellidocs:", err)
		return 2
	}
	layout, err := layoutFor(f)
	if err != nil {
		fmt.Fprintln(os.Stderr, "intellidocs:", err)
		return 2
	}
	cmd, err := desktop.ReplayCmd(layout, os.Environ(), os.Getenv, version, stepID)
	if err != nil {
		fmt.Fprintln(os.Stderr, "intellidocs:", err)
		return 2
	}
	c := exec.Command(cmd.Path, cmd.Args...)
	c.Env, c.Dir = cmd.Env, cmd.Dir
	c.Stdout, c.Stderr = os.Stdout, os.Stderr
	if err := c.Run(); err != nil {
		var exit *exec.ExitError
		if errors.As(err, &exit) {
			return exit.ExitCode()
		}
		fmt.Fprintln(os.Stderr, "intellidocs:", err)
		return 2
	}
	return 0
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "replay" {
		os.Exit(replay(os.Args[2:]))
	}
	f, err := parseFlags(os.Args[1:])
	attached := false
	if f.selftest || f.ver || err != nil {
		attached = desktop.AttachParentConsole()
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "intellidocs:", err)
		os.Exit(2)
	}
	if f.ver {
		fmt.Println(version)
		return
	}
	layout, err := layoutFor(f)
	if err != nil {
		fmt.Fprintln(os.Stderr, "intellidocs:", err)
		os.Exit(1)
	}
	if f.selftest {
		if !attached {
			// Started without a console (a CI runner): the children still
			// need one to share, for Ctrl+Break.
			desktop.AttachHiddenConsole()
		}
		os.Exit(selftest(layout, f))
	}
	if installer := run(layout, f); installer.Path != "" {
		// run has returned, so every mutex is released and the installer
		// finds IntelliDocs gone (docs/adr/0016-updates-from-the-app.md). It is
		// checked against its signed checksum again first: stopping took
		// a while since the first check.
		err := installer.Unchanged()
		if err == nil {
			err = desktop.StartInstaller(installer.Path, layout.Log("update-setup.log"))
		}
		if err != nil {
			desktop.Alert("IntelliDocs", "IntelliDocs closed to install an update, but the installer didn't start ("+err.Error()+
				"). Start IntelliDocs again from the Start menu and check for updates again.")
		}
	}
}

// selftest starts the stack without the worker or Ollama in a temporary
// data folder (unless --data-dir names one), checks that a launch token
// the API mints signs the owner in, stops, and removes the folder it made. With --upgrade-from
// the database starts as the fixture's older release left it: the start
// must back it up and apply every later migration (none for a fixture at
// the newest one), and the API must then list the fixture's folders and
// documents (docs/adr/0014-desktop-release.md).
func selftest(layout desktop.Layout, f flags) int {
	var fx *migrate.Fixture
	if f.upgradeFrom != "" {
		loaded, err := migrate.LoadFixture(f.upgradeFrom)
		if err != nil {
			fmt.Fprintln(os.Stderr, "selftest:", err)
			return 1
		}
		fx = &loaded
	}
	if f.dataDir == "" {
		dir, err := os.MkdirTemp("", "intellidocs-selftest-")
		if err != nil {
			fmt.Fprintln(os.Stderr, "selftest:", err)
			return 1
		}
		defer os.RemoveAll(dir)
		layout.DataDir = dir
	}
	logger := log.New(os.Stdout, "selftest: ", log.Ltime)
	opts := desktop.Options{Layout: layout, Version: version, Log: logger, NoWorker: true, SkipOllama: true}
	if fx != nil {
		opts.BeforeMigrate = desktop.SeedFixture(*fx)
	}
	l := desktop.New(opts)
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	logger.Printf("IntelliDocs %s, program %s, data %s", version, layout.AppDir, layout.DataDir)
	if fx != nil {
		logger.Printf("upgrading from %s (migration %04d)", filepath.Base(fx.Path), fx.Version)
	}
	err := l.Start(ctx)
	if err == nil && fx != nil {
		err = checkUpgrade(ctx, l, layout, *fx)
		if err == nil {
			logger.Printf("ok: the upgrade applied %d migrations and kept %d folders and %d documents",
				len(l.Migrated().Applied), len(fx.Expect.Folders), len(fx.Expect.Documents))
		}
	}
	if err == nil {
		err = l.CheckSignIn(ctx)
	}
	l.Stop(context.Background())
	if err != nil {
		st := l.Status()
		if st.Fix != nil {
			logger.Printf("FAILED: %s: %s", st.Fix.Title, st.Detail)
		}
		logger.Printf("FAILED: %v (logs in %s)", err, layout.Logs())
		return 1
	}
	logger.Printf("ok: the database, the AI service and the API started, answered and stopped")
	return 0
}

// checkUpgrade is the --upgrade-from part of the self-test, once the
// stack is running.
func checkUpgrade(ctx context.Context, l *desktop.Launcher, layout desktop.Layout, fx migrate.Fixture) error {
	shipped, err := desktop.LatestMigration(layout)
	if err != nil {
		return err
	}
	if err := desktop.CheckUpgrade(l.Migrated(), fx, shipped); err != nil {
		return fmt.Errorf("upgrade: %w", err)
	}
	client := &http.Client{Timeout: 30 * time.Second, Transport: &http.Transport{Proxy: nil}}
	if err := desktop.CheckFixture(ctx, client, l.APIPort(), l.Secrets().InternalToken, fx.Expect); err != nil {
		return fmt.Errorf("upgrade: %w", err)
	}
	return nil
}

func randomKey() string {
	b := make([]byte, 24)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// instanceName is the mutex: one launcher per data folder.
func instanceName(dataDir string) string {
	return "IntelliDocs-" + strings.NewReplacer(`\`, "_", ":", "_", "/", "_").Replace(strings.ToLower(dataDir))
}

// run is IntelliDocs until Quit. It returns an update's checked installer
// when the person chose to install one, for main to start once run's
// mutexes are released; none otherwise.
func run(layout desktop.Layout, f flags) (installer desktop.Installer) {
	desktop.AttachHiddenConsole()
	// The window's engine reads these from the environment; the user's
	// own variables never change the app (ADR 0014).
	desktop.ClearWebViewEnv()

	if err := layout.PrepareDataDir(); err != nil {
		// No data folder means no log either: a message box is all there is.
		desktop.Alert("IntelliDocs", "IntelliDocs can't use its data folder "+layout.DataDir+": "+err.Error())
		os.Exit(1)
	}
	logFile, err := os.OpenFile(layout.Log("launcher.log"), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err == nil {
		log.SetOutput(logFile)
		defer logFile.Close()
	}
	log.SetFlags(log.LstdFlags)

	release, first, err := desktop.SingleInstance(instanceName(layout.DataDir))
	if err != nil {
		log.Printf("single instance: %v", err)
	}
	if !first && err == nil {
		// Already running: bring its window forward rather than start again.
		log.Printf("already running; showing its window")
		showRunning(layout, f.open)
		return desktop.Installer{}
	}
	if release != nil {
		defer release()
	}
	// The installer and uninstaller wait for this to be released (AppMutex
	// in packaging/windows/intellidocs.iss).
	defer desktop.HoldMutex("IntelliDocsLauncher")()

	var quit func()
	var installerMu sync.Mutex
	l := desktop.New(desktop.Options{Layout: layout, Version: version, OllamaExe: f.ollamaExe,
		Log: log.New(log.Writer(), "", log.LstdFlags),
		OnUpdate: func(i desktop.Installer) {
			installerMu.Lock()
			installer = i
			installerMu.Unlock()
			go quit()
		}})
	page := &desktop.StatusServer{L: l, Key: randomKey()}
	st := desktop.LoadState(layout.StateFile())
	if _, err := page.Listen(st.StatusPort); err != nil {
		log.Printf("status page: %v", err)
	}
	st.StatusPort, st.StatusKey = page.Port(), page.Key
	if err := desktop.SaveState(layout.StateFile(), st); err != nil {
		log.Printf("state: %v", err)
	}

	ctx, cancel := context.WithCancel(context.Background())
	shell := &desktop.Shell{Mint: l.LaunchURLFor, StatusURL: page.URL, Log: log.Default(),
		CheckUpdates: func() { go func() { _ = l.CheckUpdate(context.Background()) }() }}
	shell.Win = newWindow(f, layout, l, page, func(source, msg string) {
		shell.OnMessage(ctx, source, appOrigin(l), msg)
	})
	var quitOnce sync.Once
	quit = func() {
		quitOnce.Do(func() {
			cancel()
			shell.Win.Close()
			systray.SetTooltip("IntelliDocs: stopping")
			stopCtx, done := context.WithTimeout(context.Background(), 90*time.Second)
			defer done()
			l.Stop(stopCtx)
			page.Close()
			systray.Quit()
		})
	}
	page.OnQuit = quit
	page.OnShow = func(path string) { shell.Bring(ctx, path) }

	// The tray keeps this, the main thread, and its message loop; the
	// window runs a loop of its own on another thread (package webview).
	systray.Run(func() {
		systray.SetIcon(icon)
		systray.SetTitle("IntelliDocs")
		systray.SetTooltip("IntelliDocs: starting")
		mOpen := systray.AddMenuItem("Open IntelliDocs", "Show the IntelliDocs window")
		mStatus := systray.AddMenuItem("Status and setup", "What is running, and how to fix what isn't")
		mData := systray.AddMenuItem("Open data folder", layout.DataDir)
		var mSamples *systray.MenuItem
		if st, err := os.Stat(layout.SamplesDir()); err == nil && st.IsDir() {
			mSamples = systray.AddMenuItem("Open sample documents", "Synthetic documents to try")
		}
		systray.AddSeparator()
		mQuit := systray.AddMenuItem("Quit IntelliDocs", "Stop the app and its database")

		go startUp(ctx, l, shell, f.open, notifier(f, l))
		go func() {
			var samples <-chan struct{}
			if mSamples != nil {
				samples = mSamples.ClickedCh
			}
			for {
				select {
				case <-mOpen.ClickedCh:
					shell.Bring(ctx, "")
				case <-mStatus.ClickedCh:
					shell.OpenStatus()
				case <-mData.ClickedCh:
					_ = desktop.Open(layout.DataDir)
				case <-samples:
					_ = desktop.Open(layout.SamplesDir())
				case <-mQuit.ClickedCh:
					quit()
					return
				}
			}
		}()
		go func() {
			for ctx.Err() == nil {
				s := l.Status()
				tip := "IntelliDocs: " + strings.ReplaceAll(s.Phase, "_", " ")
				if s.Fix != nil {
					tip += ": " + s.Fix.Title
				}
				systray.SetTooltip(tip)
				time.Sleep(2 * time.Second)
			}
		}()
	}, func() {})
	installerMu.Lock()
	defer installerMu.Unlock()
	return installer
}

func appOrigin(l *desktop.Launcher) string {
	return fmt.Sprintf("http://127.0.0.1:%d", l.APIPort())
}

// newWindow is the app's window: WebView2 when the runtime is there, the
// default browser when it isn't, and the log under --no-browser.
func newWindow(f flags, layout desktop.Layout, l *desktop.Launcher, page *desktop.StatusServer,
	onMessage func(source, msg string)) desktop.Window {
	if f.noBrowser {
		return desktop.BrowserWindow{Open: func(u string) error { log.Printf("window: %s", u); return nil }}
	}
	w, err := webview.New(webview.Options{
		Title:      "IntelliDocs",
		Icon:       icon,
		ProfileDir: layout.WebViewProfile(),
		Allowed: func(u string) bool {
			return desktop.InWindow(u, desktop.Origins(l.APIPort(), page.Port()))
		},
		External: func(u string) {
			if desktop.External(u) {
				_ = desktop.Open(u)
			}
		},
		OnMessage:    onMessage,
		DevToolsPort: f.devtoolsPort,
		Log:          log.Printf,
	})
	if err != nil {
		log.Printf("app window: %v; opening the default browser instead", err)
		return desktop.BrowserWindow{Open: desktop.Open}
	}
	return w
}

// startUp starts the stack, then checks Ollama and the models, and shows
// the app signed in (at path, when given), or the status page when
// something needs the user.
func startUp(ctx context.Context, l *desktop.Launcher, shell *desktop.Shell, path string, n *desktop.Notifier) {
	if err := l.Start(ctx); err != nil {
		log.Printf("start: %v", err)
		if !errors.Is(err, desktop.ErrStopping) { // quitting: nothing to show
			shell.OpenStatus()
		}
		return
	}
	go n.Run(ctx, desktop.NotifyEvery)
	missing, err := l.CheckOllama(ctx, time.Minute)
	if err != nil || len(missing) > 0 {
		log.Printf("ollama: missing %v, %v", missing, err)
		shell.OpenStatus()
		return
	}
	shell.OpenApp(ctx, path)
}

// notifier announces documents that ended with a Windows notification,
// or in the log under --no-browser.
func notifier(f flags, l *desktop.Launcher) *desktop.Notifier {
	show := func(t desktop.Toast) error { return desktop.ShowToast(desktop.AppID, t) }
	if f.noBrowser {
		show = func(t desktop.Toast) error {
			log.Printf("notification: %s: %s (%s)", t.Title, t.Text, t.Path)
			return nil
		}
	}
	return &desktop.Notifier{Fetch: l.DocumentEvents, Show: show, Log: log.Printf}
}

// showRunning asks the running launcher to bring its window forward, at
// path when given.
func showRunning(layout desktop.Layout, path string) {
	webview.AllowForeground()
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := desktop.ShowRunning(ctx, desktop.LoadState(layout.StateFile()), path); err != nil {
		log.Printf("show the running window: %v", err)
		desktop.Alert("IntelliDocs", "IntelliDocs is already starting. Try again in a minute.")
	}
}
