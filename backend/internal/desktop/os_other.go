//go:build !windows

package desktop

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"syscall"
)

// The desktop build is Windows only; these let the package build and its
// tests run elsewhere (CI runs on Linux).

type jobHandle struct{}

func newJob() jobHandle            { return jobHandle{} }
func (jobHandle) assign(int) error { return nil }
func AttachHiddenConsole()         {}
func AttachParentConsole() bool    { return true }
func sysProcAttr(bool) *syscall.SysProcAttr {
	return &syscall.SysProcAttr{Setpgid: true}
}

func interrupt(pid int) error { return syscall.Kill(pid, syscall.SIGINT) }

func FreeBytes(path string) (uint64, error) {
	var st syscall.Statfs_t
	if err := syscall.Statfs(path, &st); err != nil {
		return 0, err
	}
	return st.Bavail * uint64(st.Bsize), nil
}

func Open(target string) error { return exec.Command("xdg-open", target).Start() }

func SingleInstance(name string) (func(), bool, error) {
	if _, err := os.Stat(os.TempDir()); err != nil {
		return nil, false, errors.New("no temp folder")
	}
	return func() {}, true, nil
}

// Alert writes the message to stderr.
func Alert(title, text string) { fmt.Fprintln(os.Stderr, title+": "+text) }

// HoldMutex does nothing off Windows.
func HoldMutex(string) func() { return func() {} }

// ShowToast writes the notification to stderr off Windows.
func ShowToast(_ string, t Toast) error {
	fmt.Fprintln(os.Stderr, t.Title+": "+t.Text)
	return nil
}

// StartInstaller: updates install on Windows only.
func StartInstaller(string, string) error { return errors.New("updates install on Windows only") }
