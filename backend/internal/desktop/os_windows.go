//go:build windows

package desktop

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

// jobHandle is a job object with KILL_ON_JOB_CLOSE: when the launcher
// exits, however it exits, Windows ends every process in the job, so no
// database or service is left running without it.
type jobHandle struct{ h windows.Handle }

func newJob() jobHandle {
	h, err := windows.CreateJobObject(nil, nil)
	if err != nil {
		return jobHandle{}
	}
	info := windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION{
		BasicLimitInformation: windows.JOBOBJECT_BASIC_LIMIT_INFORMATION{
			LimitFlags: windows.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
		},
	}
	if _, err := windows.SetInformationJobObject(h, windows.JobObjectExtendedLimitInformation,
		uintptr(unsafe.Pointer(&info)), uint32(unsafe.Sizeof(info))); err != nil {
		_ = windows.CloseHandle(h)
		return jobHandle{}
	}
	return jobHandle{h: h}
}

func (j jobHandle) assign(pid int) error {
	if j.h == 0 {
		return nil
	}
	p, err := windows.OpenProcess(windows.PROCESS_SET_QUOTA|windows.PROCESS_TERMINATE, false, uint32(pid))
	if err != nil {
		return err
	}
	defer windows.CloseHandle(p)
	return windows.AssignProcessToJobObject(j.h, p)
}

const (
	createNewProcessGroup = 0x00000200
	detachedProcess       = 0x00000008
)

// A child gets its own process group, so a Ctrl+Break reaches it alone,
// and shares the launcher's hidden console (AttachHiddenConsole), so no
// window opens. Ollama is detached instead: it is the user's.
func sysProcAttr(detached bool) *syscall.SysProcAttr {
	if detached {
		return &syscall.SysProcAttr{CreationFlags: detachedProcess | createNewProcessGroup, HideWindow: true}
	}
	return &syscall.SysProcAttr{CreationFlags: createNewProcessGroup, HideWindow: true}
}

// interrupt sends Ctrl+Break to the process group pid leads: Go's
// os/signal sees it as an interrupt, uvicorn as SIGBREAK, and both shut
// down gracefully.
func interrupt(pid int) error {
	return windows.GenerateConsoleCtrlEvent(windows.CTRL_BREAK_EVENT, uint32(pid))
}

var (
	kernel32          = windows.NewLazySystemDLL("kernel32.dll")
	user32            = windows.NewLazySystemDLL("user32.dll")
	procAllocConsole  = kernel32.NewProc("AllocConsole")
	procGetConsoleW   = kernel32.NewProc("GetConsoleWindow")
	procShowWindow    = user32.NewProc("ShowWindow")
	procSetCtrl       = kernel32.NewProc("SetConsoleCtrlHandler")
	procAttachConsole = kernel32.NewProc("AttachConsole")
)

// AttachHiddenConsole gives a launcher built without a console one, hidden,
// for its children to share: console control events, the only clean stop
// Windows offers a console program, travel only between processes on one
// console. The launcher itself ignores Ctrl+Break.
func AttachHiddenConsole() {
	if hwnd, _, _ := procGetConsoleW.Call(); hwnd == 0 {
		if r, _, _ := procAllocConsole.Call(); r != 0 {
			if hwnd, _, _ := procGetConsoleW.Call(); hwnd != 0 {
				const swHide = 0
				procShowWindow.Call(hwnd, swHide)
			}
		}
	}
	// A NULL handler with TRUE: this process ignores Ctrl+C.
	procSetCtrl.Call(0, 1)
}

// AttachParentConsole attaches to the console of the program that started
// this one (the self-test, run from a terminal) and points stdout and
// stderr at it. false when there is none.
func AttachParentConsole() bool {
	const attachParent = ^uintptr(0) // ATTACH_PARENT_PROCESS, (DWORD)-1
	if r, _, _ := procAttachConsole.Call(attachParent); r == 0 {
		return false
	}
	// Output redirected to a file or a pipe stays there; only a missing
	// handle (a GUI program's, unredirected) goes to the console.
	if f, err := os.OpenFile("CONOUT$", os.O_WRONLY, 0); err == nil {
		if !validHandle(os.Stdout) {
			os.Stdout = f
		}
		if !validHandle(os.Stderr) {
			os.Stderr = f
		}
	}
	procSetCtrl.Call(0, 1)
	return true
}

func validHandle(f *os.File) bool {
	if f == nil {
		return false
	}
	h := windows.Handle(f.Fd())
	if h == 0 || h == windows.InvalidHandle {
		return false
	}
	_, err := windows.GetFileType(h)
	return err == nil
}

// Alert shows a message box: for the failures that happen before there is
// a log or a status page to show them.
func Alert(title, text string) {
	t, _ := windows.UTF16PtrFromString(title)
	m, _ := windows.UTF16PtrFromString(text)
	_, _ = windows.MessageBox(0, m, t, windows.MB_OK|windows.MB_ICONWARNING)
}

// FreeBytes is the free space on the drive holding path.
func FreeBytes(path string) (uint64, error) {
	p, err := windows.UTF16PtrFromString(path)
	if err != nil {
		return 0, err
	}
	var free, total, totalFree uint64
	if err := windows.GetDiskFreeSpaceEx(p, &free, &total, &totalFree); err != nil {
		return 0, err
	}
	return free, nil
}

// Open opens a URL or a folder with its default program.
func Open(target string) error {
	verb, _ := windows.UTF16PtrFromString("open")
	t, err := windows.UTF16PtrFromString(target)
	if err != nil {
		return err
	}
	return windows.ShellExecute(0, verb, t, nil, nil, windows.SW_SHOWNORMAL)
}

// HoldMutex creates (or opens) a named mutex for this session and keeps
// it until release: the installer's sign that IntelliDocs is running.
func HoldMutex(name string) (release func()) {
	n, err := windows.UTF16PtrFromString(`Local\` + name)
	if err != nil {
		return func() {}
	}
	h, _ := windows.CreateMutex(nil, false, n)
	if h == 0 {
		return func() {}
	}
	return func() { _ = windows.CloseHandle(h) }
}

// SingleInstance holds a named mutex for this Windows user's session; ok
// is false when another launcher already holds it.
func SingleInstance(name string) (release func(), ok bool, err error) {
	n, err := windows.UTF16PtrFromString(`Local\` + name)
	if err != nil {
		return nil, false, err
	}
	h, err := windows.CreateMutex(nil, false, n)
	if err == windows.ERROR_ALREADY_EXISTS {
		_ = windows.CloseHandle(h)
		return nil, false, nil
	}
	if err != nil {
		return nil, false, err
	}
	return func() { _ = windows.CloseHandle(h) }, true, nil
}

// ShowToast shows a Windows notification under appID with Windows
// PowerShell, which reaches the WinRT notification API without cgo. The
// script goes on standard input; PowerShell starts hidden in its own
// process group, sharing the launcher's hidden console. Windows shows it
// only when a Start menu shortcut carries appID (the installer's).
func ShowToast(appID string, t Toast) error {
	ps := filepath.Join(os.Getenv("SystemRoot"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
	c := exec.Command(ps, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "-")
	c.SysProcAttr = sysProcAttr(false)
	c.Stdin = strings.NewReader(ToastScript(appID, t))
	if err := c.Start(); err != nil {
		return err
	}
	done := make(chan error, 1)
	go func() { done <- c.Wait() }()
	select {
	case err := <-done:
		return err
	case <-time.After(30 * time.Second):
		_ = c.Process.Kill()
		return <-done
	}
}

// StartInstaller runs an update's installer silently, on its own: not in
// the launcher's job, so it outlives the launcher, which exits next. /UPDATE=1
// makes it wait for the launcher to be gone and start IntelliDocs again
// (packaging/windows/intellidocs.iss). See docs/adr/0016-updates-from-the-app.md.
func StartInstaller(path, logPath string) error {
	c := exec.Command(path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1", "/LOG="+logPath)
	c.SysProcAttr = sysProcAttr(true)
	if err := c.Start(); err != nil {
		return err
	}
	return c.Process.Release()
}
