package desktop

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// fakeBackupDB is the database side of a backup and a restore.
type fakeBackupDB struct {
	mu          sync.Mutex
	version     int
	calls       []string
	recreateErr error
	rebaseRoot  string // the folder RebaseUploads was last given
	empty       bool   // the live database has no tables
}

func (d *fakeBackupDB) Empty(context.Context) (bool, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.calls = append(d.calls, "empty")
	return d.empty, nil
}

func (d *fakeBackupDB) SchemaVersion(context.Context) (int, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.calls = append(d.calls, "version")
	return d.version, nil
}

func (d *fakeBackupDB) Recreate(context.Context) error {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.calls = append(d.calls, "recreate")
	return d.recreateErr
}

func (d *fakeBackupDB) Prepare(context.Context) error {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.calls = append(d.calls, "prepare")
	return nil
}

func (d *fakeBackupDB) RebaseUploads(_ context.Context, root string) (int, error) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.calls = append(d.calls, "rebase")
	d.rebaseRoot = root
	return 0, nil
}

func (d *fakeBackupDB) called() string {
	d.mu.Lock()
	defer d.mu.Unlock()
	return strings.Join(d.calls, ",")
}

// pgTools fakes pg_dump (it writes the dump named after -f) and pg_restore:
// --list fails on a file that isn't a dump, a restore fails when restoreErr
// is set.
func pgTools(r *fakeRunner, restoreErr error) {
	pgToolsFailing(r, func(string) error { return restoreErr })
}

// pgToolsFailing is pgTools whose restore of a dump fails with restoreErr(dump).
func pgToolsFailing(r *fakeRunner, restoreErr func(dump string) error) {
	r.onRun = func(c Cmd) error {
		switch filepath.Base(c.Path) {
		case "pg_dump.exe":
			for i, a := range c.Args {
				if a == "-f" {
					return os.WriteFile(c.Args[i+1], []byte("PGDMP"), 0o600)
				}
			}
		case "pg_restore.exe":
			dump := c.Args[len(c.Args)-1]
			if slices.Contains(c.Args, "--list") {
				if b, err := os.ReadFile(dump); err != nil || !strings.HasPrefix(string(b), "PGDMP") {
					return errors.New("exit status 1")
				}
				return nil
			}
			return restoreErr(dump)
		}
		return nil
	}
}

// backupLauncher is a launcher whose database runs, with migrations up to
// 0003 shipped, an upload and a fake database side.
func backupLauncher(t *testing.T, r *fakeRunner) (*Launcher, *fakeBackupDB) {
	t.Helper()
	l := testLauncher(t, r, nil)
	L := l.o.Layout
	mig := filepath.Join(L.DBDir(), "migrations")
	if err := os.MkdirAll(mig, 0o700); err != nil {
		t.Fatal(err)
	}
	for _, n := range []string{"0001_baseline.sql", "0002_two.sql", "0003_three.sql"} {
		if err := os.WriteFile(filepath.Join(mig, n), []byte("SELECT 1;"), 0o600); err != nil {
			t.Fatal(err)
		}
	}
	writeFile(t, filepath.Join(L.Uploads(), "a.pdf"), "first")
	db := &fakeBackupDB{version: 3}
	l.db = db
	l.setPart("postgres", "running")
	tick := time.Date(2026, 12, 1, 9, 0, 0, 0, time.UTC)
	l.o.Now = func() time.Time { tick = tick.Add(time.Second); return tick }
	return l, db
}

func writeFile(t *testing.T, path, text string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
}

func readFile(t *testing.T, path string) string {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return string(b)
}

func TestBackUpWritesTheDumpTheUploadsAndAManifestLast(t *testing.T) {
	r := &fakeRunner{}
	pgTools(r, nil)
	l, _ := backupLauncher(t, r)
	writeFile(t, filepath.Join(l.o.Layout.Uploads(), "sub", "b.png"), "second")

	info, err := l.BackUp(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(l.o.Layout.Backups(), info.Name)
	if !strings.HasPrefix(info.Name, "manual-2026-12-01-0900") || info.SchemaVersion != 3 || info.Files != 2 ||
		info.AppVersion != "1.2.3" || info.Reason != "manual" || info.Format != BackupFormat {
		t.Errorf("info = %+v", info)
	}
	if readFile(t, filepath.Join(dir, dumpName)) != "PGDMP" || readFile(t, filepath.Join(dir, "uploads", "sub", "b.png")) != "second" {
		t.Error("the backup lacks the dump or an upload")
	}
	c := r.ranCmds()[0]
	if !strings.Contains(strings.Join(c.Args, " "), "-U postgres -Fc") {
		t.Errorf("pg_dump args %v", c.Args)
	}
	if envMap(c.Env)["PGPASSWORD"] != "su" || strings.Contains(strings.Join(c.Args, " "), "PGPASSWORD") {
		t.Errorf("the password isn't in pg_dump's environment only: %v", c.Args)
	}
	list := ListBackups(l.o.Layout)
	if len(list) != 1 || list[0].Name != info.Name {
		t.Fatalf("list = %+v", list)
	}
	if st := l.Status(); st.Operation != "" || !strings.Contains(st.OperationResult, info.Name) {
		t.Errorf("status = %+v", st)
	}

	// A folder without a manifest is unfinished: never listed.
	if err := os.MkdirAll(filepath.Join(l.o.Layout.Backups(), "manual-2026-01-01-000000"), 0o700); err != nil {
		t.Fatal(err)
	}
	if len(ListBackups(l.o.Layout)) != 1 {
		t.Error("an unfinished backup is listed")
	}
}

func TestAFailedBackUpLeavesNothingBehind(t *testing.T) {
	r := &fakeRunner{runErr: errors.New("exit status 1")}
	l, _ := backupLauncher(t, r)
	if _, err := l.BackUp(context.Background()); err == nil {
		t.Fatal("a failed pg_dump is a success")
	}
	entries, _ := os.ReadDir(l.o.Layout.Backups())
	if len(entries) != 0 {
		t.Errorf("left %v", entries)
	}
	if st := l.Status(); !strings.HasPrefix(st.OperationResult, "The backup failed") {
		t.Errorf("status = %+v", st)
	}

	// Without a running database there is nothing to back up.
	l.setPart("postgres", "stopped")
	if _, err := l.BackUp(context.Background()); err == nil || !strings.Contains(err.Error(), "isn't running") {
		t.Errorf("err = %v", err)
	}
}

// A restore backs up first, stops the API and the AI service, replaces the
// database and the uploads, upgrades the database and starts both again.
func TestRestoreBacksUpFirstThenReplacesTheDatabaseAndTheUploads(t *testing.T) {
	var ready atomic.Bool
	ready.Store(true)
	_, aiPort := healthServer(t, "/health", &ready)
	_, apiPort := healthServer(t, "/api/healthz", &ready)
	var procs []*fakeProcess
	var pmu sync.Mutex
	r := &fakeRunner{onStart: func(Cmd) *fakeProcess {
		pmu.Lock()
		defer pmu.Unlock()
		p := newFakeProcess()
		procs = append(procs, p)
		return p
	}}
	pgTools(r, nil)
	l, db := backupLauncher(t, r)
	l.state.Ports["ai"], l.state.Ports["api"] = aiPort, apiPort
	if err := l.startAI("http://127.0.0.1:11434"); err != nil {
		t.Fatal(err)
	}
	if err := l.startAPI(); err != nil {
		t.Fatal(err)
	}
	l.ollamaURL = "http://127.0.0.1:11434"

	old, err := l.BackUp(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	// Since then: a new upload and a changed one.
	writeFile(t, filepath.Join(l.o.Layout.Uploads(), "a.pdf"), "changed")
	writeFile(t, filepath.Join(l.o.Layout.Uploads(), "new.pdf"), "new")

	if err := l.Restore(context.Background(), old.Name); err != nil {
		t.Fatal(err)
	}
	up := l.o.Layout.Uploads()
	if readFile(t, filepath.Join(up, "a.pdf")) != "first" || readFile(t, filepath.Join(up, "new.pdf")) != "" {
		t.Error("the uploads aren't the backup's")
	}
	// The documents are pointed at this folder's uploads once they are in
	// place, as a backup from another computer names its own.
	if got := db.called(); got != "version,empty,version,recreate,prepare,rebase" || db.rebaseRoot != up {
		t.Errorf("database calls: %s (rebase of %q)", got, db.rebaseRoot)
	}
	var restored bool
	for _, c := range r.ranCmds() {
		if filepath.Base(c.Path) == "pg_restore.exe" && !slices.Contains(c.Args, "--list") {
			restored = true
			args := strings.Join(c.Args, " ")
			if !strings.Contains(args, "--single-transaction") || !strings.HasSuffix(args, filepath.Join(old.Name, dumpName)) {
				t.Errorf("pg_restore %s", args)
			}
		}
	}
	if !restored {
		t.Fatal("pg_restore never ran")
	}
	list := ListBackups(l.o.Layout)
	if len(list) != 2 || list[0].Reason != "before_restore" {
		t.Fatalf("backups = %+v", list)
	}
	before := filepath.Join(l.o.Layout.Backups(), list[0].Name, "uploads")
	if readFile(t, filepath.Join(before, "a.pdf")) != "changed" || readFile(t, filepath.Join(before, "new.pdf")) != "new" {
		t.Error("the backup made first lacks what was there")
	}
	pmu.Lock()
	n := len(procs)
	firstStopped := procs[0].wasStopped() && procs[1].wasStopped()
	pmu.Unlock()
	if n != 4 || !firstStopped {
		t.Errorf("processes: %d started, the first two stopped: %v", n, firstStopped)
	}
	st := l.Status()
	if st.Phase != "running" || st.Parts["api"] != "running" || st.Operation != "" ||
		!strings.Contains(st.OperationResult, list[0].Name) {
		t.Errorf("status = %+v", st)
	}
	if fileExists(up+".replaced") || fileExists(up+".restoring") {
		t.Error("a temporary uploads folder is left")
	}
}

// Every start points the documents at this data folder's uploads, after the
// migrations, so a folder moved to another account or computer still finds
// its originals.
func TestStartingPointsTheDocumentsAtThisFoldersUploads(t *testing.T) {
	l, db := backupLauncher(t, &fakeRunner{})
	if err := l.rebaseUploads(context.Background()); err != nil {
		t.Fatal(err)
	}
	if db.called() != "rebase" || db.rebaseRoot != l.o.Layout.Uploads() {
		t.Errorf("calls %s, root %q", db.called(), db.rebaseRoot)
	}
}

func TestARestoreThatFailsKeepsTheUploadsAndNamesTheBackupMadeFirst(t *testing.T) {
	r := &fakeRunner{}
	pgTools(r, errors.New("exit status 1"))
	l, _ := backupLauncher(t, r)
	old, err := l.BackUp(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	writeFile(t, filepath.Join(l.o.Layout.Uploads(), "a.pdf"), "changed")
	err = l.Restore(context.Background(), old.Name)
	if KindOf(err) != FixRestoreFailed {
		t.Fatalf("err = %v", err)
	}
	if readFile(t, filepath.Join(l.o.Layout.Uploads(), "a.pdf")) != "changed" {
		t.Error("the uploads changed although the database wasn't restored")
	}
	st := l.Status()
	before := ListBackups(l.o.Layout)[0].Name
	if st.Phase != "needs_attention" || st.Fix == nil || st.Fix.Kind != FixRestoreFailed ||
		!strings.Contains(st.Detail, before) || !strings.Contains(st.OperationResult, before) {
		t.Errorf("status = %+v", st)
	}
}

// A backup whose uploads are missing or short, or whose dump can't be
// read, is refused before anything live changes.
func TestARestoreRefusesAnIncompleteBackup(t *testing.T) {
	for name, spoil := range map[string]func(dir string){
		"no uploads folder": func(dir string) { _ = os.RemoveAll(filepath.Join(dir, "uploads")) },
		"a file short":      func(dir string) { _ = os.Remove(filepath.Join(dir, "uploads", "a.pdf")) },
		"unreadable dump":   func(dir string) { _ = os.WriteFile(filepath.Join(dir, dumpName), []byte("garbage"), 0o600) },
	} {
		t.Run(name, func(t *testing.T) {
			r := &fakeRunner{}
			pgTools(r, nil)
			l, db := backupLauncher(t, r)
			old, err := l.BackUp(context.Background())
			if err != nil || old.Files != 1 {
				t.Fatalf("backup = %+v, %v", old, err)
			}
			spoil(filepath.Join(l.o.Layout.Backups(), old.Name))
			writeFile(t, filepath.Join(l.o.Layout.Uploads(), "a.pdf"), "changed")

			if err := l.Restore(context.Background(), old.Name); err == nil {
				t.Fatal("an incomplete backup was restored")
			}
			if strings.Contains(db.called(), "recreate") || len(ListBackups(l.o.Layout)) != 1 {
				t.Errorf("a refused restore changed something: %s", db.called())
			}
			if readFile(t, filepath.Join(l.o.Layout.Uploads(), "a.pdf")) != "changed" {
				t.Error("the live uploads changed")
			}
		})
	}
}

// A restore that fails once the database was emptied puts back the backup
// made first, by itself, and starts the services again.
func TestAFailedRestoreIsRolledBackToTheBackupMadeFirst(t *testing.T) {
	var ready atomic.Bool
	ready.Store(true)
	_, aiPort := healthServer(t, "/health", &ready)
	_, apiPort := healthServer(t, "/api/healthz", &ready)
	r := &fakeRunner{onStart: func(Cmd) *fakeProcess { return newFakeProcess() }}
	var target string
	pgToolsFailing(r, func(dump string) error {
		if target != "" && strings.Contains(dump, target) {
			return errors.New("exit status 1")
		}
		return nil
	})
	l, db := backupLauncher(t, r)
	l.state.Ports["ai"], l.state.Ports["api"] = aiPort, apiPort
	l.ollamaURL = "http://127.0.0.1:11434"
	old, err := l.BackUp(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	target = old.Name
	writeFile(t, filepath.Join(l.o.Layout.Uploads(), "a.pdf"), "changed")

	err = l.Restore(context.Background(), old.Name)
	if err == nil {
		t.Fatal("a failed restore reported success")
	}
	if got := db.called(); strings.Count(got, "recreate") != 2 || !strings.HasSuffix(got, "prepare,rebase") {
		t.Errorf("database calls: %s, want the restore and then the roll-back", got)
	}
	if readFile(t, filepath.Join(l.o.Layout.Uploads(), "a.pdf")) != "changed" {
		t.Error("the uploads aren't what was there before")
	}
	before := ListBackups(l.o.Layout)[0]
	st := l.Status()
	if before.Reason != "before_restore" || st.Phase != "running" ||
		!strings.Contains(st.OperationResult, "put back") || !strings.Contains(st.OperationResult, before.Name) {
		t.Errorf("status = %+v", st)
	}
}

// A database left empty (a crash between emptying it and restoring into it)
// has nothing to back up: the restore goes ahead without a backup first.
func TestARestoreOverAnEmptyDatabaseNeedsNoBackupFirst(t *testing.T) {
	var ready atomic.Bool
	ready.Store(true)
	_, aiPort := healthServer(t, "/health", &ready)
	_, apiPort := healthServer(t, "/api/healthz", &ready)
	r := &fakeRunner{onStart: func(Cmd) *fakeProcess { return newFakeProcess() }}
	pgTools(r, nil)
	l, db := backupLauncher(t, r)
	l.state.Ports["ai"], l.state.Ports["api"] = aiPort, apiPort
	l.ollamaURL = "http://127.0.0.1:11434"
	old, err := l.BackUp(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	db.empty = true

	if err := l.Restore(context.Background(), old.Name); err != nil {
		t.Fatal(err)
	}
	if got := db.called(); got != "version,empty,recreate,prepare,rebase" {
		t.Errorf("database calls: %s", got)
	}
	if n := len(ListBackups(l.o.Layout)); n != 1 {
		t.Errorf("%d backups, want no backup of the empty database", n)
	}
}

func TestRestoreRefusesANewerBackupAndNamesOutsideTheFolder(t *testing.T) {
	r := &fakeRunner{}
	pgTools(r, nil)
	l, db := backupLauncher(t, r)
	db.version = 4 // a database a newer release migrated
	newer, err := l.BackUp(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	err = l.Restore(context.Background(), newer.Name)
	if err == nil || !strings.Contains(err.Error(), "newer IntelliDocs") {
		t.Fatalf("err = %v", err)
	}
	for _, name := range []string{"../secrets", `manual-..\x`, "other", "", "manual-2026-01-01-000000"} {
		if err := l.Restore(context.Background(), name); err == nil {
			t.Errorf("%q restored", name)
		}
	}
	if strings.Contains(db.called(), "recreate") || len(ListBackups(l.o.Layout)) != 1 {
		t.Error("a refused restore changed something")
	}
}

func TestOnlyOneBackupOrRestoreRunsAtATime(t *testing.T) {
	l, _ := backupLauncher(t, &fakeRunner{})
	if err := l.beginOp("restore"); err != nil {
		t.Fatal(err)
	}
	if _, err := l.BackUp(context.Background()); err == nil || !strings.Contains(err.Error(), "already under way") {
		t.Errorf("err = %v", err)
	}
	l.endOp("")
}
