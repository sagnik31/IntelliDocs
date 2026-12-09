package desktop

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"backend/internal/db"
	"backend/internal/migrate"
)

// Backups and restores from the status page. A backup is a folder,
// backups\manual-<time>\, holding a pg_dump of the database, a copy of the
// uploads folder and a manifest written last (a folder without one is an
// unfinished backup and is never offered). It stays until the person
// deletes it. A restore stops the API and the AI service, backs up what
// is there now, replaces the database and the uploads with the
// backup's, upgrades the database when the backup is from an older release
// (refusing one from a newer release), and starts both again. The
// database stays up throughout. See docs/adr/0014-desktop-release.md.

const (
	manualPrefix = "manual-"
	manifestName = "backup.json"
	dumpName     = "intellidocs.dump"
	// BackupFormat is the manifest's format; a restore refuses another.
	BackupFormat = 1
)

// BackupInfo is a backup's manifest, and its folder's name.
type BackupInfo struct {
	Name          string    `json:"name"` // the folder, under backups\
	Format        int       `json:"format"`
	Created       time.Time `json:"created"`
	AppVersion    string    `json:"app_version"`
	SchemaVersion int       `json:"schema_version"` // the newest migration the database had
	Files         int       `json:"files"`          // uploads copied
	Bytes         int64     `json:"bytes"`          // the dump and the files
	// Reason is "manual", or "before_restore" for the one a restore makes
	// first.
	Reason string `json:"reason"`
}

// backupDB is what a backup and a restore need from the database beyond
// the PostgreSQL programs; the tests fake it.
type backupDB interface {
	// SchemaVersion is the newest migration applied to intellidocs.
	SchemaVersion(ctx context.Context) (int, error)
	// Recreate ends every session on intellidocs, drops it and creates it empty.
	Recreate(ctx context.Context) error
	// Prepare brings a restored database to this build: pending
	// migrations, the roles and their passwords, the owner account.
	Prepare(ctx context.Context) error
	// RebaseUploads points documents stored under another folder at the
	// file of the same name in root, when it is there (db.RebaseUploads).
	RebaseUploads(ctx context.Context, root string) (int, error)
	// Empty reports whether intellidocs has no tables at all: left so by a
	// crash between emptying it and restoring into it.
	Empty(ctx context.Context) (bool, error)
}

// liveDB is backupDB on the launcher's cluster.
type liveDB struct{ l *Launcher }

func (d liveDB) SchemaVersion(ctx context.Context) (int, error) {
	conn, err := pgx.Connect(ctx, d.l.pg.SuperURL(DatabaseName))
	if err != nil {
		return 0, err
	}
	defer conn.Close(context.Background())
	var meta *string
	if err := conn.QueryRow(ctx, `SELECT to_regclass('`+migrate.MetaSchema+`.schema_migrations')::text`).Scan(&meta); err != nil {
		return 0, err
	}
	if meta == nil {
		return 0, migrate.ErrNotMigrated
	}
	applied, err := migrate.History(ctx, conn)
	if err != nil {
		return 0, err
	}
	v := 0
	for _, a := range applied {
		v = max(v, a.Version)
	}
	return v, nil
}

func (d liveDB) Recreate(ctx context.Context) error {
	conn, err := pgx.Connect(ctx, d.l.pg.SuperURL("postgres"))
	if err != nil {
		return err
	}
	defer conn.Close(context.Background())
	for _, q := range []string{
		`SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '` + DatabaseName + `' AND pid <> pg_backend_pid()`,
		`DROP DATABASE IF EXISTS ` + DatabaseName + ` WITH (FORCE)`,
		`CREATE DATABASE ` + DatabaseName + ` ENCODING 'UTF8' TEMPLATE template0`,
	} {
		if _, err := conn.Exec(ctx, q); err != nil {
			return err
		}
	}
	return nil
}

func (d liveDB) Prepare(ctx context.Context) error {
	// Backed up already, just before the restore: no upgrade dump of the
	// restored database is needed.
	res, err := Migrate(ctx, d.l.pg, d.l.secrets, true, "", d.l.o.Now())
	if err != nil {
		return err
	}
	for _, f := range res.Applied {
		d.l.logf("restore: applied migration %04d_%s", f.Version, f.Name)
	}
	_, err = EnsureOwner(ctx, d.l.pg, d.l.secrets, OwnerName(), d.l.o.Now())
	return err
}

func (d liveDB) Empty(ctx context.Context) (bool, error) {
	conn, err := pgx.Connect(ctx, d.l.pg.SuperURL(DatabaseName))
	if err != nil {
		return false, err
	}
	defer conn.Close(context.Background())
	var tables int
	err = conn.QueryRow(ctx, `SELECT count(*) FROM pg_catalog.pg_tables
WHERE schemaname NOT IN ('pg_catalog', 'information_schema')`).Scan(&tables)
	return tables == 0, err
}

func (d liveDB) RebaseUploads(ctx context.Context, root string) (int, error) {
	store, err := db.New(ctx, d.l.pg.SuperURL(DatabaseName))
	if err != nil {
		return 0, err
	}
	defer store.Close()
	return store.RebaseUploads(ctx, root)
}

// rebaseUploads points the documents at this data folder's uploads: a
// folder copied to another account or computer, or a backup restored from
// one, names the uploads folder where it was made. Only the count is
// logged. See docs/adr/0014-desktop-release.md.
func (l *Launcher) rebaseUploads(ctx context.Context) error {
	n, err := l.backupDB().RebaseUploads(ctx, l.o.Layout.Uploads())
	if err != nil {
		return err
	}
	if n > 0 {
		l.logf("pointed %d documents at this folder's uploads", n)
	}
	return nil
}

// LatestMigration is the newest migration this build ships.
func LatestMigration(l Layout) (int, error) {
	files, err := migrate.Load(filepath.Join(l.DBDir(), "migrations"))
	if err != nil {
		return 0, err
	}
	v := 0
	for _, f := range files {
		v = max(v, f.Version)
	}
	return v, nil
}

// ListBackups is the finished backups in the backups folder, newest first.
func ListBackups(l Layout) []BackupInfo {
	entries, err := os.ReadDir(l.Backups())
	if err != nil {
		return nil
	}
	var out []BackupInfo
	for _, e := range entries {
		if !e.IsDir() || !strings.HasPrefix(e.Name(), manualPrefix) {
			continue
		}
		if info, err := readManifest(l, e.Name()); err == nil {
			out = append(out, info)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name > out[j].Name })
	return out
}

func readManifest(l Layout, name string) (BackupInfo, error) {
	var info BackupInfo
	data, err := os.ReadFile(filepath.Join(l.Backups(), name, manifestName))
	if err != nil {
		return info, err
	}
	if err := json.Unmarshal(data, &info); err != nil {
		return info, err
	}
	info.Name = name
	return info, nil
}

// validBackupName is a folder name a backup could have: nothing that
// leaves the backups folder.
func validBackupName(name string) bool {
	if !strings.HasPrefix(name, manualPrefix) || len(name) > 80 {
		return false
	}
	for _, r := range name {
		if !(r >= '0' && r <= '9' || r >= 'a' && r <= 'z' || r == '-') {
			return false
		}
	}
	return true
}

// beginOp marks a backup or restore under way; only one runs at a time.
func (l *Launcher) beginOp(op string) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.status.Operation != "" {
		return fmt.Errorf("a %s is already under way", l.status.Operation)
	}
	if l.pg == nil || l.status.Parts["postgres"] != "running" {
		return errors.New("the database isn't running, so nothing can be backed up or restored now")
	}
	l.status.Operation = op
	l.status.OperationResult = ""
	return nil
}

func (l *Launcher) endOp(result string) {
	l.mu.Lock()
	l.status.Operation = ""
	l.status.OperationResult = result
	l.mu.Unlock()
}

// BackUp writes a backup folder now (the status page's Back up now).
func (l *Launcher) BackUp(ctx context.Context) (BackupInfo, error) {
	if err := l.beginOp("backup"); err != nil {
		return BackupInfo{}, err
	}
	info, err := l.backUp(ctx, "manual")
	if err != nil {
		l.logf("backup failed: %v", err)
		l.endOp("The backup failed: " + detailOf(err))
		return info, err
	}
	l.logf("backed up to %s", info.Name)
	l.endOp("Backed up to " + filepath.Join(l.o.Layout.Backups(), info.Name) + ".")
	return info, nil
}

func (l *Launcher) backUp(ctx context.Context, reason string) (BackupInfo, error) {
	L := l.o.Layout
	now := l.o.Now()
	info := BackupInfo{Format: BackupFormat, Created: now.UTC(), AppVersion: l.o.Version, Reason: reason}
	name := manualPrefix + now.Format("2006-01-02-150405")
	for i := 2; fileExists(filepath.Join(L.Backups(), name)); i++ {
		name = manualPrefix + now.Format("2006-01-02-150405") + "-" + strconv.Itoa(i)
	}
	info.Name = name
	dir := filepath.Join(L.Backups(), name)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return info, err
	}
	ok := false
	defer func() {
		if !ok {
			_ = os.RemoveAll(dir) // never leave half a backup
		}
	}()
	var err error
	if info.SchemaVersion, err = l.backupDB().SchemaVersion(ctx); err != nil {
		return info, fmt.Errorf("reading the database's version: %w", err)
	}
	dump := filepath.Join(dir, dumpName)
	if err := l.pg.Dump(ctx, dump); err != nil {
		return info, err
	}
	if st, err := os.Stat(dump); err == nil {
		info.Bytes = st.Size()
	}
	files, size, err := copyTree(L.Uploads(), filepath.Join(dir, "uploads"))
	if err != nil {
		return info, fmt.Errorf("copying the uploads: %w", err)
	}
	info.Files, info.Bytes = files, info.Bytes+size
	data, err := json.MarshalIndent(info, "", "  ")
	if err != nil {
		return info, err
	}
	if err := os.WriteFile(filepath.Join(dir, manifestName), data, 0o600); err != nil {
		return info, err
	}
	ok = true
	return info, nil
}

func (l *Launcher) backupDB() backupDB {
	if l.db != nil {
		return l.db
	}
	return liveDB{l}
}

// CheckRestore says why a backup can't be restored, or nil. Nothing live
// is touched: the uploads are counted against the manifest, and the dump is
// read through (pg_restore --list) without loading it.
func (l *Launcher) CheckRestore(ctx context.Context, name string) (BackupInfo, error) {
	if !validBackupName(name) {
		return BackupInfo{}, errors.New("no such backup")
	}
	info, err := readManifest(l.o.Layout, name)
	if err != nil {
		return info, errors.New("that backup is unfinished or unreadable")
	}
	if info.Format != BackupFormat {
		return info, fmt.Errorf("that backup was made in a format this release doesn't read (%d)", info.Format)
	}
	dir := filepath.Join(l.o.Layout.Backups(), name)
	if !fileExists(filepath.Join(dir, dumpName)) {
		return info, errors.New("that backup has no database dump")
	}
	if info.Files > 0 {
		n, err := countFiles(filepath.Join(dir, "uploads"))
		if err != nil {
			return info, errors.New("that backup's uploads folder is missing or unreadable")
		}
		if n != info.Files {
			return info, fmt.Errorf("that backup's uploads folder has %d files, and it was made with %d", n, info.Files)
		}
	}
	if l.pg == nil {
		return info, errors.New("the database isn't running")
	}
	if err := l.pg.CheckDump(ctx, filepath.Join(dir, dumpName)); err != nil {
		return info, errors.New("that backup's database dump is unreadable")
	}
	latest, err := LatestMigration(l.o.Layout)
	if err != nil {
		return info, err
	}
	if info.SchemaVersion > latest {
		return info, fmt.Errorf("that backup is from a newer IntelliDocs (%s): install that release or a newer one to restore it", info.AppVersion)
	}
	return info, nil
}

// Restore replaces the database and the uploads with a backup's. It stops
// the API and the AI service and backs up the current state (unless the
// database is empty, with nothing to back up). If the restore fails after
// the database was emptied, it puts that backup back by itself; the
// operation message and the log say how each step ended.
func (l *Launcher) Restore(ctx context.Context, name string) error {
	if _, err := l.CheckRestore(ctx, name); err != nil {
		return err
	}
	if err := l.beginOp("restore"); err != nil {
		return err
	}
	// Stopped first, so nothing is written between the backup and the restore.
	l.stopServices()
	notRestored := func(err error, why string) error {
		l.logf("restore of %s: %s: %v", name, why, err)
		msg := "Nothing was restored: " + why + " (" + detailOf(err) + ")."
		if serr := l.startServices(); serr != nil {
			l.endOp(msg)
			return l.fail(serr)
		}
		l.endOp(msg)
		return err
	}
	empty, err := l.backupDB().Empty(ctx)
	if err != nil {
		return notRestored(err, "reading the current database failed")
	}
	var before BackupInfo
	if empty {
		l.logf("restore of %s: the database is empty, so there is nothing to back up first", name)
	} else {
		if before, err = l.backUp(ctx, "before_restore"); err != nil {
			return notRestored(err, "backing up the current records first failed")
		}
		l.logf("restore of %s: backed up the current state to %s", name, before.Name)
	}

	if touched, err := l.restoreFrom(ctx, name); err != nil {
		l.logf("restore of %s failed: %v", name, err)
		if !touched {
			return notRestored(err, "restoring it failed before anything was changed")
		}
		if before.Name == "" {
			l.endOp("The restore failed, and the database was empty before it.")
			return l.fail(Failuref(FixRestoreFailed, "restoring %s failed (%v); the database was empty before", name, err))
		}
		l.logf("restore of %s: putting back %s", name, before.Name)
		if _, rerr := l.restoreFrom(ctx, before.Name); rerr != nil {
			l.logf("restore of %s: putting back %s failed: %v", name, before.Name, rerr)
			l.endOp("The restore failed, and putting back what was there before failed too. What was there before is in the backup " + before.Name + ".")
			return l.fail(Failuref(FixRestoreFailed, "restoring %s failed (%v), and putting back %s failed too (%v); what was there before is in %s",
				name, err, before.Name, rerr, before.Name))
		}
		l.logf("restore of %s: put back %s", name, before.Name)
		msg := "The restore failed (" + detailOf(err) + "). What was there before was put back from the backup " + before.Name + "."
		if serr := l.startServices(); serr != nil {
			l.endOp(msg)
			return l.fail(serr)
		}
		l.endOp(msg)
		return fmt.Errorf("restoring %s failed (%w); what was there before was put back from %s", name, err, before.Name)
	}
	l.logf("restored %s", name)
	if err := l.startServices(); err != nil {
		l.endOp("The backup was restored, but IntelliDocs didn't start again: see above.")
		return l.fail(err)
	}
	if before.Name == "" {
		l.endOp("Restored " + name + ".")
	} else {
		l.endOp("Restored " + name + ". What was there before is in the backup " + before.Name + ".")
	}
	return nil
}

// restoreFrom replaces the database and the uploads with a backup's. It
// reports whether anything live changed: the uploads are copied beside
// the live folder first, so a bad copy fails before the database is
// emptied.
func (l *Launcher) restoreFrom(ctx context.Context, name string) (touched bool, err error) {
	L := l.o.Layout
	src := filepath.Join(L.Backups(), name)
	db := l.backupDB()
	// The uploads: the new copy is made beside the folder and swapped in
	// at the end, so a failed copy leaves the current files where they were.
	next := L.Uploads() + ".restoring"
	_ = os.RemoveAll(next)
	if _, _, err := copyTree(filepath.Join(src, "uploads"), next); err != nil {
		_ = os.RemoveAll(next)
		return false, fmt.Errorf("copying the uploads: %w", err)
	}
	swapped := false
	defer func() {
		if !swapped {
			_ = os.RemoveAll(next)
		}
	}()
	if err := db.Recreate(ctx); err != nil {
		return true, fmt.Errorf("emptying the database: %w", err)
	}
	if err := l.pg.RestoreDump(ctx, filepath.Join(src, dumpName)); err != nil {
		return true, err
	}
	if err := db.Prepare(ctx); err != nil {
		return true, fmt.Errorf("upgrading the restored database: %w", err)
	}
	old := L.Uploads() + ".replaced"
	_ = os.RemoveAll(old)
	if err := os.Rename(L.Uploads(), old); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return true, fmt.Errorf("moving the current uploads aside: %w", err)
	}
	if err := os.Rename(next, L.Uploads()); err != nil {
		_ = os.Rename(old, L.Uploads())
		return true, fmt.Errorf("putting the restored uploads in place: %w", err)
	}
	swapped = true
	// Already in the backup made first.
	if err := os.RemoveAll(old); err != nil {
		l.logf("restore: couldn't remove %s: %v", old, err)
	}
	if err := l.rebaseUploads(ctx); err != nil {
		return true, fmt.Errorf("pointing the documents at the restored uploads: %w", err)
	}
	return true, nil
}

// countFiles counts the regular files under dir, which must exist.
func countFiles(dir string) (int, error) {
	n := 0
	err := filepath.WalkDir(dir, func(_ string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.Type().IsRegular() {
			n++
		}
		return nil
	})
	return n, err
}

// stopServices stops the API and the AI service, leaving the database up.
func (l *Launcher) stopServices() {
	l.mu.Lock()
	l.status.Phase = "restoring"
	api, ai := l.api, l.ai
	l.api, l.ai = nil, nil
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
}

// startServices starts the AI service and the API again after a restore.
func (l *Launcher) startServices() error {
	if err := l.startAI(l.ollamaURL); err != nil {
		return err
	}
	if l.stopping() {
		return ErrStopping // Quit meanwhile: the API isn't started
	}
	if err := l.startAPI(); err != nil {
		return err
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	if stoppingPhase(l.status.Phase) {
		return ErrStopping
	}
	l.status.Phase, l.status.Fix, l.status.Detail = "running", nil, ""
	return nil
}

// copyTree copies the regular files under src to dst (which it creates),
// returning how many and their size. A missing src is an empty tree.
func copyTree(src, dst string) (int, int64, error) {
	if err := os.MkdirAll(dst, 0o700); err != nil {
		return 0, 0, err
	}
	files, size := 0, int64(0)
	err := filepath.WalkDir(src, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			if errors.Is(err, fs.ErrNotExist) && path == src {
				return filepath.SkipDir
			}
			return err
		}
		rel, err := filepath.Rel(src, path)
		if err != nil {
			return err
		}
		target := filepath.Join(dst, rel)
		switch {
		case d.IsDir():
			return os.MkdirAll(target, 0o700)
		case d.Type().IsRegular():
			n, err := copyFile(path, target)
			files, size = files+1, size+n
			return err
		default:
			return nil // links and devices are never uploads
		}
	})
	return files, size, err
}

func copyFile(src, dst string) (int64, error) {
	in, err := os.Open(src)
	if err != nil {
		return 0, err
	}
	defer in.Close()
	out, err := os.OpenFile(dst, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return 0, err
	}
	n, err := io.Copy(out, in)
	if cerr := out.Close(); err == nil {
		err = cerr
	}
	return n, err
}
