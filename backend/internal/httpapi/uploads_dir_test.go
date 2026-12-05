package httpapi

import (
	"bytes"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"testing"

	"backend/internal/db"
)

// File modes only mean something on POSIX; on Windows the profile's ACLs
// keep the uploads private, so these tests run in Linux CI.

func TestPrepareUploadsDirIsPrivate(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("POSIX file modes; Windows relies on the profile's ACLs")
	}
	dir := filepath.Join(t.TempDir(), "uploads")
	if err := PrepareUploadsDir(dir); err != nil {
		t.Fatal(err)
	}
	if fi, err := os.Stat(dir); err != nil || fi.Mode().Perm() != 0o700 {
		t.Fatalf("new uploads dir mode = %v, %v; want 0700", fi.Mode().Perm(), err)
	}

	wide := filepath.Join(t.TempDir(), "old-uploads")
	if err := os.Mkdir(wide, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(wide, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := PrepareUploadsDir(wide); err != nil {
		t.Fatal(err)
	}
	if fi, _ := os.Stat(wide); fi.Mode().Perm() != 0o700 {
		t.Errorf("existing wide uploads dir mode = %v, want 0700", fi.Mode().Perm())
	}
}

func TestUploadedFileIsReadableOnlyByTheService(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("POSIX file modes; Windows relies on the profile's ACLs")
	}
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	body, contentType := multipartFile(t, "file", "cbc.pdf", pdfBytes)
	rec := e.do(http.MethodPost, e.uploadPath(), auth, body, contentType)
	if rec.Code != http.StatusCreated {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	doc := decodeJSON[db.Document](t, rec)
	path := e.store.documents[doc.ID].StoragePath
	fi, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if fi.Mode().Perm() != 0o600 {
		t.Errorf("upload mode = %v, want 0600", fi.Mode().Perm())
	}
	if saved, _ := os.ReadFile(path); !bytes.Equal(saved, pdfBytes) {
		t.Error("saved file differs")
	}
}
