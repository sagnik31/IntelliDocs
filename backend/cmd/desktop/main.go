// Command desktop is Med-Sum's Windows launcher (medsum.exe): it sets up
// and runs the bundled database, the AI service and the API on this
// computer, shows a tray icon, and opens the app in the browser, signed in.
// See docs/adr/0014-desktop-release.md and docs/desktop.md.
//
// Flags are for testing an install and are never read from the
// environment: --data-dir and --app-dir move the folders, --no-browser
// writes the addresses to the log instead of opening them, --ollama-exe
// says where Ollama is ("none": nowhere), and --selftest starts the whole
// stack once in a temporary data folder, checks it answers, and stops.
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
	"path/filepath"
	"strings"
	"sync"
	"time"

	"fyne.io/systray"

	"backend/internal/desktop"
)

// version is set at build time: -ldflags "-X main.version=1.2.3".
var version = "dev"

//go:embed icon.ico
var icon []byte

type flags struct {
	dataDir, appDir, ollamaExe string
	noBrowser, selftest, ver   bool
}

func parseFlags(args []string) (flags, error) {
	var f flags
	fs := flag.NewFlagSet("medsum", flag.ContinueOnError)
	fs.SetOutput(io.Discard)
	fs.StringVar(&f.dataDir, "data-dir", "", "the data folder (default %LOCALAPPDATA%\\Med-Sum)")
	fs.StringVar(&f.appDir, "app-dir", "", "the program folder (default: this program's)")
	fs.StringVar(&f.ollamaExe, "ollama-exe", "", "the Ollama program to start; none for nowhere")
	fs.BoolVar(&f.noBrowser, "no-browser", false, "log the addresses instead of opening them")
	fs.BoolVar(&f.selftest, "selftest", false, "start once in a temporary data folder, check, stop")
	fs.BoolVar(&f.ver, "version", false, "print the version")
	if err := fs.Parse(args); err != nil {
		return f, err
	}
	if fs.NArg() > 0 {
		return f, fmt.Errorf("unexpected argument %q", fs.Arg(0))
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

func main() {
	f, err := parseFlags(os.Args[1:])
	attached := false
	if f.selftest || f.ver || err != nil {
		attached = desktop.AttachParentConsole()
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "medsum:", err)
		os.Exit(2)
	}
	if f.ver {
		fmt.Println(version)
		return
	}
	layout, err := layoutFor(f)
	if err != nil {
		fmt.Fprintln(os.Stderr, "medsum:", err)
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
	run(layout, f)
}

// selftest starts the stack without the worker or Ollama in a temporary
// data folder (unless --data-dir names one), checks that the API mints a
// launch token, stops, and removes the folder it made.
func selftest(layout desktop.Layout, f flags) int {
	if f.dataDir == "" {
		dir, err := os.MkdirTemp("", "medsum-selftest-")
		if err != nil {
			fmt.Fprintln(os.Stderr, "selftest:", err)
			return 1
		}
		defer os.RemoveAll(dir)
		layout.DataDir = dir
	}
	logger := log.New(os.Stdout, "selftest: ", log.Ltime)
	l := desktop.New(desktop.Options{Layout: layout, Version: version, Log: logger, NoWorker: true, SkipOllama: true})
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	logger.Printf("Med-Sum %s, program %s, data %s", version, layout.AppDir, layout.DataDir)
	err := l.Start(ctx)
	if err == nil {
		_, err = l.LaunchURL(ctx)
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

func randomKey() string {
	b := make([]byte, 24)
	_, _ = rand.Read(b)
	return hex.EncodeToString(b)
}

// instanceName is the mutex: one launcher per data folder.
func instanceName(dataDir string) string {
	return "MedSum-" + strings.NewReplacer(`\`, "_", ":", "_", "/", "_").Replace(strings.ToLower(dataDir))
}

func run(layout desktop.Layout, f flags) {
	desktop.AttachHiddenConsole()
	open := func(what, url string) {
		if f.noBrowser {
			log.Printf("%s: %s", what, url)
			return
		}
		if err := desktop.Open(url); err != nil {
			log.Printf("open %s: %v", what, err)
		}
	}

	if err := layout.PrepareDataDir(); err != nil {
		// No data folder means no log either: a message box is all there is.
		desktop.Alert("Med-Sum", "Med-Sum can't use its data folder "+layout.DataDir+": "+err.Error())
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
		// Already running: open what it shows rather than start again.
		log.Printf("already running; opening it")
		openRunning(layout, open)
		return
	}
	if release != nil {
		defer release()
	}
	// The installer and uninstaller wait for this to be released (AppMutex
	// in packaging/windows/medsum.iss).
	defer desktop.HoldMutex("MedSumLauncher")()

	l := desktop.New(desktop.Options{Layout: layout, Version: version, OllamaExe: f.ollamaExe,
		Log: log.New(log.Writer(), "", log.LstdFlags)})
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
	var quitOnce sync.Once
	quit := func() {
		quitOnce.Do(func() {
			cancel()
			systray.SetTooltip("Med-Sum: stopping")
			stopCtx, done := context.WithTimeout(context.Background(), 90*time.Second)
			defer done()
			l.Stop(stopCtx)
			page.Close()
			systray.Quit()
		})
	}
	page.OnQuit = quit

	systray.Run(func() {
		systray.SetIcon(icon)
		systray.SetTitle("Med-Sum")
		systray.SetTooltip("Med-Sum: starting")
		mOpen := systray.AddMenuItem("Open Med-Sum", "Open the app in the browser")
		mStatus := systray.AddMenuItem("Status and setup", "What is running, and how to fix what isn't")
		mData := systray.AddMenuItem("Open data folder", layout.DataDir)
		var mSamples *systray.MenuItem
		if st, err := os.Stat(layout.SamplesDir()); err == nil && st.IsDir() {
			mSamples = systray.AddMenuItem("Open sample documents", "Synthetic documents to try")
		}
		systray.AddSeparator()
		mQuit := systray.AddMenuItem("Quit Med-Sum", "Stop the app and its database")

		go func() {
			startUp(ctx, l, page, open)
		}()
		go func() {
			var samples <-chan struct{}
			if mSamples != nil {
				samples = mSamples.ClickedCh
			}
			for {
				select {
				case <-mOpen.ClickedCh:
					openApp(ctx, l, page, open)
				case <-mStatus.ClickedCh:
					open("status page", page.URL())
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
				tip := "Med-Sum: " + strings.ReplaceAll(s.Phase, "_", " ")
				if s.Fix != nil {
					tip += ": " + s.Fix.Title
				}
				systray.SetTooltip(tip)
				time.Sleep(2 * time.Second)
			}
		}()
	}, func() {})
}

// startUp starts the stack, then checks Ollama and the models, and opens
// the app signed in, or the status page when something needs the user.
func startUp(ctx context.Context, l *desktop.Launcher, page *desktop.StatusServer, open func(string, string)) {
	if err := l.Start(ctx); err != nil {
		log.Printf("start: %v", err)
		open("status page", page.URL())
		return
	}
	missing, err := l.CheckOllama(ctx, time.Minute)
	if err != nil || len(missing) > 0 {
		log.Printf("ollama: missing %v, %v", missing, err)
		open("status page", page.URL())
		return
	}
	openApp(ctx, l, page, open)
}

func openApp(ctx context.Context, l *desktop.Launcher, page *desktop.StatusServer, open func(string, string)) {
	url, err := l.LaunchURL(ctx)
	if err != nil {
		open("status page", page.URL())
		return
	}
	open("app", url)
}

// openRunning opens the running launcher's app, signed in, or its status
// page when the app isn't up.
func openRunning(layout desktop.Layout, open func(string, string)) {
	st := desktop.LoadState(layout.StateFile())
	sec, err := desktop.LoadSecrets(layout.SecretsFile())
	if err == nil && st.Ports["api"] > 0 {
		client := &http.Client{Timeout: 5 * time.Second, Transport: &http.Transport{Proxy: nil}}
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		if url, err := desktop.MintLaunchURL(ctx, client, st.Ports["api"], sec.InternalToken); err == nil {
			open("app", url)
			return
		} else if !errors.Is(err, context.DeadlineExceeded) {
			log.Printf("launch token: %v", err)
		}
	}
	if st.StatusPort > 0 && st.StatusKey != "" {
		open("status page", fmt.Sprintf("http://127.0.0.1:%d/start/%s", st.StatusPort, st.StatusKey))
		return
	}
	desktop.Alert("Med-Sum", "Med-Sum is already starting. Try again in a minute.")
}
