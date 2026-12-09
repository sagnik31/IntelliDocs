package desktop

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

// Updates from the app. Only when the person asks, the launcher reads the
// latest published release of the project's GitHub repository, and offers
// it when it is newer than this copy. Installing it downloads SHA256SUMS,
// its signature and the installer, checks the signature with the key this
// build carries and the installer against the signed checksum, backs up,
// and hands the installer to the caller (Options.OnUpdate), which stops
// IntelliDocs and runs it silently; the installer starts IntelliDocs again. Nothing
// that fails a check is ever run. See docs/adr/0016-updates-from-the-app.md.

const (
	// UpdateRepo is where releases are published.
	UpdateRepo = "sagnik31/intellidocs"
	// LatestReleaseURL is GitHub's answer for the latest published release
	// (never a draft or a pre-release).
	LatestReleaseURL = "https://api.github.com/repos/" + UpdateRepo + "/releases/latest"
	// ReleasesPage is where a person downloads a release by hand.
	ReleasesPage = "https://github.com/" + UpdateRepo + "/releases"

	sumsName = "SHA256SUMS"
	sigName  = "SHA256SUMS.sig"
	// maxInstallerBytes bounds a download whatever the release claims.
	maxInstallerBytes = 4 << 30
)

// Update is what the status page shows of updates.
type Update struct {
	// State is checking, up_to_date, available, downloading, installing or
	// failed; "" before any check.
	State   string `json:"state"`
	Version string `json:"version,omitempty"` // the release offered
	Page    string `json:"page,omitempty"`    // its page on GitHub
	Message string `json:"message,omitempty"`
	Bytes   int64  `json:"bytes,omitempty"` // the installer's size
	Done    int64  `json:"done,omitempty"`  // downloaded so far
}

type releaseAsset struct {
	Name string `json:"name"`
	URL  string `json:"browser_download_url"`
	Size int64  `json:"size"`
}

type release struct {
	Tag        string         `json:"tag_name"`
	Draft      bool           `json:"draft"`
	Prerelease bool           `json:"prerelease"`
	Page       string         `json:"html_url"`
	Assets     []releaseAsset `json:"assets"`
}

func (r release) asset(name string) (releaseAsset, bool) {
	for _, a := range r.Assets {
		if a.Name == name {
			return a, true
		}
	}
	return releaseAsset{}, false
}

// ParseVersion reads a release version, with or without its v: three or
// four numbers (2026.12.1, 2026.12.1.2). Anything else, a development
// build's "dev" or "0.0.0-dev" included, is not one.
func ParseVersion(v string) ([]int, bool) {
	parts := strings.Split(strings.TrimPrefix(v, "v"), ".")
	if len(parts) < 3 || len(parts) > 4 {
		return nil, false
	}
	out := make([]int, 4)
	for i, p := range parts {
		if p == "" || len(p) > 9 || strings.Trim(p, "0123456789") != "" {
			return nil, false
		}
		out[i], _ = strconv.Atoi(p)
	}
	return out, true
}

// NewerVersion reports whether a is a later release than b.
func NewerVersion(a, b []int) bool {
	for i := range a {
		if a[i] != b[i] {
			return a[i] > b[i]
		}
	}
	return false
}

func (l *Launcher) updateKey() ed25519.PublicKey {
	if l.o.UpdateKey != nil {
		return l.o.UpdateKey
	}
	return ReleaseKey()
}

func (l *Launcher) updateClient() *http.Client {
	if l.o.UpdateClient != nil {
		return l.o.UpdateClient
	}
	// The system's proxy settings apply: this is the one request that
	// leaves the computer.
	return &http.Client{Transport: &http.Transport{Proxy: http.ProxyFromEnvironment,
		TLSHandshakeTimeout: 20 * time.Second, ResponseHeaderTimeout: 30 * time.Second}}
}

func (l *Launcher) setUpdate(u Update) {
	l.mu.Lock()
	l.status.Update = &u
	l.mu.Unlock()
}

func (l *Launcher) updateState() Update {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.status.Update == nil {
		return Update{}
	}
	return *l.status.Update
}

// CheckUpdate asks GitHub for the latest published release and says, in
// the status, whether it is newer than this copy.
func (l *Launcher) CheckUpdate(ctx context.Context) error {
	l.mu.Lock()
	if u := l.status.Update; u != nil && (u.State == "checking" || u.State == "downloading" || u.State == "installing") {
		l.mu.Unlock()
		return errors.New("an update is already under way")
	}
	l.status.Update = &Update{State: "checking"}
	l.release = nil
	l.mu.Unlock()

	rel, err := l.checkUpdate(ctx)
	if err != nil {
		l.logf("update check: %v", err)
		l.setUpdate(Update{State: "failed", Message: err.Error()})
		return err
	}
	if rel == nil {
		l.setUpdate(Update{State: "up_to_date", Message: "This is the latest release."})
		return nil
	}
	plain := strings.TrimPrefix(rel.Tag, "v")
	inst, _ := rel.asset(installerName(plain))
	l.logf("update check: %s is available", plain)
	l.mu.Lock()
	l.release = rel
	l.status.Update = &Update{State: "available", Version: plain, Page: rel.Page, Bytes: inst.Size}
	l.mu.Unlock()
	return nil
}

// checkUpdate is the release to offer, or nil when there is none newer.
func (l *Launcher) checkUpdate(ctx context.Context) (*release, error) {
	current, ok := ParseVersion(l.o.Version)
	if !ok {
		return nil, fmt.Errorf("this is a development build (%s), which doesn't update itself", l.o.Version)
	}
	if l.updateKey() == nil {
		return nil, errors.New("this copy was built without the key that checks updates, so it can't install one: download new releases from " + ReleasesPage)
	}
	src := l.o.UpdateURL
	if src == "" {
		src = LatestReleaseURL
	}
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, src, nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Accept", "application/vnd.github+json")
	req.Header.Set("User-Agent", "IntelliDocs-desktop")
	resp, err := l.updateClient().Do(req)
	if err != nil {
		return nil, fmt.Errorf("GitHub didn't answer: %s", detailOf(err))
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusNotFound {
		return nil, nil // nothing published yet
	}
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("GitHub answered %s", resp.Status)
	}
	var rel release
	if err := json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(&rel); err != nil {
		return nil, errors.New("GitHub's answer was unreadable")
	}
	latest, ok := ParseVersion(rel.Tag)
	if rel.Draft || rel.Prerelease || !ok || !NewerVersion(latest, current) {
		return nil, nil
	}
	plain := strings.TrimPrefix(rel.Tag, "v")
	for _, name := range []string{installerName(plain), sumsName, sigName} {
		a, ok := rel.asset(name)
		if !ok {
			return nil, fmt.Errorf("the release %s has no %s, so it can't be installed from here: download it from %s", plain, name, ReleasesPage)
		}
		if u, err := url.Parse(a.URL); err != nil || u.Scheme != "https" {
			return nil, fmt.Errorf("the release %s gives an address for %s that isn't https", plain, name)
		}
	}
	return &rel, nil
}

func installerName(plain string) string { return "IntelliDocs-Setup-" + plain + ".exe" }

// Installer is an update's installer as it was checked: its path and the
// SHA-256 the signed checksum file gave for it.
type Installer struct {
	Path   string
	SHA256 string
}

// Unchanged checks the installer against its signed checksum again.
// Between the first check and the installer's start the launcher backs
// up and stops everything, which can take minutes; checking again just
// before the start leaves an installer changed in that time unrun. See
// docs/adr/0016-updates-from-the-app.md.
func (i Installer) Unchanged() error {
	if i.Path == "" || i.SHA256 == "" {
		return errors.New("no checked installer")
	}
	f, err := os.Open(i.Path)
	if err != nil {
		return err
	}
	defer f.Close()
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		return err
	}
	if hex.EncodeToString(h.Sum(nil)) != i.SHA256 {
		return errors.New("the installer changed after it was checked, so it wasn't run")
	}
	return nil
}

// InstallUpdate downloads and checks the release CheckUpdate found, backs
// up, and hands the installer to Options.OnUpdate. On any failure nothing
// is run and IntelliDocs carries on as it was.
func (l *Launcher) InstallUpdate(ctx context.Context) error {
	l.mu.Lock()
	rel := l.release
	u := l.status.Update
	l.mu.Unlock()
	if rel == nil || u == nil || u.State != "available" {
		return errors.New("check for updates first")
	}
	if l.o.OnUpdate == nil {
		return errors.New("this copy can't install updates itself")
	}
	if err := l.beginOp("update"); err != nil {
		return err
	}
	plain := strings.TrimPrefix(rel.Tag, "v")
	fail := func(err error) error {
		l.logf("update to %s: %v", plain, err)
		l.setUpdate(Update{State: "failed", Version: plain, Page: rel.Page,
			Message: "The update wasn't installed: " + err.Error()})
		l.endOp("")
		return err
	}
	l.setUpdate(Update{State: "downloading", Version: plain, Page: rel.Page, Bytes: u.Bytes})
	// The download has a deadline as a whole, on top of fetch's idle limit,
	// so a connection that trickles can't hold the launcher's one operation
	// (and so every backup and restore) for ever.
	dctx, cancel := context.WithTimeout(ctx, l.o.UpdateTimeout)
	path, sum, err := l.downloadUpdate(dctx, *rel)
	timedOut := errors.Is(dctx.Err(), context.DeadlineExceeded) && ctx.Err() == nil
	cancel()
	if err != nil {
		if timedOut {
			err = fmt.Errorf("the download took longer than %s", l.o.UpdateTimeout)
		}
		return fail(err)
	}
	info, err := l.backUp(ctx, "before_update")
	if err != nil {
		_ = os.Remove(path)
		return fail(fmt.Errorf("backing up first failed (%s)", detailOf(err)))
	}
	l.logf("update to %s: checked %s, backed up to %s; installing", plain, filepath.Base(path), info.Name)
	l.setUpdate(Update{State: "installing", Version: plain, Page: rel.Page,
		Message: "Backed up to " + info.Name + ". IntelliDocs closes, installs " + plain + " and starts again by itself."})
	l.endOp("")
	l.o.OnUpdate(Installer{Path: path, SHA256: sum})
	return nil
}

// downloadUpdate fetches SHA256SUMS and its signature, checks the
// signature, then fetches the installer into the data folder's updates
// folder and checks it against the signed checksum. It returns the
// installer's path and that checksum; anything that fails a check is
// deleted.
func (l *Launcher) downloadUpdate(ctx context.Context, rel release) (path, sum string, err error) {
	plain := strings.TrimPrefix(rel.Tag, "v")
	name := installerName(plain)
	sumsAsset, _ := rel.asset(sumsName)
	sigAsset, _ := rel.asset(sigName)
	instAsset, _ := rel.asset(name)

	var sums, sig strings.Builder
	if err := l.fetch(ctx, sumsAsset.URL, 64<<10, &sums, nil); err != nil {
		return "", "", fmt.Errorf("downloading %s: %w", sumsName, err)
	}
	if err := l.fetch(ctx, sigAsset.URL, 4<<10, &sig, nil); err != nil {
		return "", "", fmt.Errorf("downloading %s: %w", sigName, err)
	}
	if err := VerifyRelease(l.updateKey(), []byte(sums.String()), sig.String()); err != nil {
		return "", "", fmt.Errorf("the release isn't signed by this project (%v), so it wasn't run", err)
	}
	want, err := SumFor(sums.String(), name)
	if err != nil {
		return "", "", err
	}

	dir := l.o.Layout.Updates()
	// Only ever this release's installer in the folder: an older one has
	// been installed or given up on.
	_ = os.RemoveAll(dir)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return "", "", err
	}
	part := filepath.Join(dir, name+".part")
	f, err := os.OpenFile(part, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return "", "", err
	}
	h := sha256.New()
	limit := int64(maxInstallerBytes)
	if instAsset.Size > 0 && instAsset.Size < limit {
		limit = instAsset.Size
	}
	err = l.fetch(ctx, instAsset.URL, limit, io.MultiWriter(f, h), func(n int64) {
		l.mu.Lock()
		if l.status.Update != nil {
			l.status.Update.Done = n
		}
		l.mu.Unlock()
	})
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		_ = os.Remove(part)
		return "", "", fmt.Errorf("downloading the installer: %w", err)
	}
	if got := hex.EncodeToString(h.Sum(nil)); got != want {
		_ = os.Remove(part)
		return "", "", errors.New("the downloaded installer doesn't match the signed checksum, so it wasn't run")
	}
	path = filepath.Join(dir, name)
	if err := os.Rename(part, path); err != nil {
		_ = os.Remove(part)
		return "", "", err
	}
	return path, want, nil
}

// errStalled is why fetch gives up on a download that has stopped sending.
var errStalled = errors.New("stalled")

// IdleTimer is a download's idle timer: a *time.Timer, or a test's.
type IdleTimer interface {
	Reset(d time.Duration) bool
	Stop() bool
}

// fetch GETs an https address into w, refusing more than limit bytes, and
// reports the bytes so far to progress. A download that sends nothing for
// Options.UpdateIdleTimeout is given up.
func (l *Launcher) fetch(ctx context.Context, addr string, limit int64, w io.Writer, progress func(int64)) (err error) {
	if u, err := url.Parse(addr); err != nil || u.Scheme != "https" {
		return errors.New("not an https address")
	}
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	idle := l.o.UpdateIdleTimer(l.o.UpdateIdleTimeout, func() { cancel(errStalled) })
	defer idle.Stop()
	defer func() {
		if err != nil && errors.Is(context.Cause(ctx), errStalled) {
			err = fmt.Errorf("the download stalled (nothing for %s)", l.o.UpdateIdleTimeout)
		}
	}()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, addr, nil)
	if err != nil {
		return err
	}
	req.Header.Set("User-Agent", "IntelliDocs-desktop")
	resp, err := l.updateClient().Do(req)
	if err != nil {
		return errors.New(detailOf(err))
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return errors.New(resp.Status)
	}
	var n int64
	buf := make([]byte, 256<<10)
	body := io.LimitReader(resp.Body, limit+1)
	for {
		k, rerr := body.Read(buf)
		if k > 0 {
			idle.Reset(l.o.UpdateIdleTimeout)
			n += int64(k)
			if n > limit {
				return errors.New("larger than the release says")
			}
			if _, err := w.Write(buf[:k]); err != nil {
				return err
			}
			if progress != nil {
				progress(n)
			}
		}
		if rerr == io.EOF {
			// A body cut off by the download's own cancel (stalled, or out
			// of time) can still end in a clean EOF; it is not complete.
			if cause := context.Cause(ctx); cause != nil {
				return cause
			}
			return nil
		}
		if rerr != nil {
			return rerr
		}
	}
}

func (l *Launcher) updateBusy() bool {
	switch l.updateState().State {
	case "checking", "downloading", "installing":
		return true
	}
	return false
}
