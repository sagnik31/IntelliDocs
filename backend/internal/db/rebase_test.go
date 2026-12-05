package db

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

// After the data folder is moved (another account, a restore under another
// root), documents still name the old uploads folder. RebaseUploads points
// each at the same file name in the current folder when that file is there,
// and leaves every other row alone. See docs/adr/0014-desktop-release.md.
func TestRebaseUploadsPointsMovedFilesAtTheCurrentFolder(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	p := mustPatient(t, s, me.OrgID, me.ID, "SH-1")
	oldRoot := filepath.Join(t.TempDir(), "old", "uploads")
	root := filepath.Join(t.TempDir(), "new", "uploads")
	if err := os.MkdirAll(root, 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "aa11.pdf"), []byte("%PDF"), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(root, "cc33.pdf"), []byte("%PDF"), 0o600); err != nil {
		t.Fatal(err)
	}

	moved := mustDocument(t, s, p, me, filepath.Join(oldRoot, "aa11.pdf"))
	dataset := mustDocument(t, s, p, me, filepath.Join(t.TempDir(), "dataset", "d01.pdf"))
	missing := mustDocument(t, s, p, me, filepath.Join(oldRoot, "bb22.pdf"))
	here := mustDocument(t, s, p, me, filepath.Join(root, "cc33.pdf"))

	n, err := s.RebaseUploads(ctx, root)
	if err != nil || n != 1 {
		t.Fatalf("RebaseUploads = %d, %v; want 1", n, err)
	}
	pathOf := func(id string) string {
		var path string
		if err := s.pool.QueryRow(ctx, `SELECT storage_path FROM documents WHERE id = $1`, id).Scan(&path); err != nil {
			t.Fatal(err)
		}
		return path
	}
	if got := pathOf(moved.ID); got != filepath.Join(root, "aa11.pdf") {
		t.Errorf("moved = %s", got)
	}
	for _, d := range []*Document{dataset, missing, here} {
		if got := pathOf(d.ID); got != d.StoragePath {
			t.Errorf("%s changed to %s", d.StoragePath, got)
		}
	}
	// Run again: nothing left to do.
	if n, err := s.RebaseUploads(ctx, root); err != nil || n != 0 {
		t.Errorf("second run = %d, %v", n, err)
	}
}
