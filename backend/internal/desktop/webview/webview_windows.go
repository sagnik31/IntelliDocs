//go:build windows

// Package webview is the desktop app's own window: a Win32 window holding
// a WebView2 control (the Edge engine Windows 10 and 11 carry), built
// without cgo. See docs/adr/0014-desktop-release.md: the app opens in a
// window of its own, with its own browser profile in the data folder, and
// closing the window leaves IntelliDocs running in the tray.
//
// The window runs on a thread of its own, with its own message loop: on
// Windows each thread has its own message queue, so the tray keeps the
// main thread and its loop, and neither has to drive the other.
package webview

import (
	"errors"
	"fmt"
	"runtime"
	"strconv"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"

	"github.com/wailsapp/go-webview2/pkg/edge"
	"github.com/wailsapp/go-webview2/webviewloader"
	"golang.org/x/sys/windows"
)

// Options configure the window.
type Options struct {
	Title string
	Icon  []byte // an .ico file, for the title bar and the taskbar
	// ProfileDir is the WebView2 profile (the data folder's webview\):
	// the session cookie lives there and in no browser profile that other
	// sites or extensions share.
	ProfileDir string
	// Allowed says whether the window may show an address itself; any
	// other navigation is cancelled and handed to External.
	Allowed func(url string) bool
	// External gets the addresses the window won't show (it decides
	// whether the default browser may open them).
	External func(url string)
	// OnMessage gets what a page posts with chrome.webview.postMessage,
	// with the address of the page that posted it.
	OnMessage func(source, message string)
	// DevToolsPort, for testing an install only, turns on the developer
	// tools and Chromium's remote debugging on that loopback port.
	DevToolsPort int
	Log          func(format string, args ...any)
}

// Available is the WebView2 runtime's version, or an error when none is
// installed: the launcher then opens the default browser instead.
func Available() (string, error) {
	v, err := webviewloader.GetAvailableCoreWebView2BrowserVersionString("")
	if err != nil {
		return "", err
	}
	if v == "" {
		return "", errors.New("the WebView2 runtime is not installed")
	}
	return v, nil
}

// Window is one WebView2 window. Its methods may be called from any
// goroutine; they run on the window's own thread.
type Window struct {
	o        Options
	hwnd     uintptr
	chromium *edge.Chromium
	ready    atomic.Bool
	quitting atomic.Bool
	done     chan struct{}

	mu    sync.Mutex
	queue []func()
}

const (
	wmApp          = 0x8000 + 1
	wmSize         = 0x0005
	wmMove         = 0x0003
	wmActivate     = 0x0006
	wmClose        = 0x0010
	wmDestroy      = 0x0002
	wmSetIcon      = 0x0080
	swHide         = 0
	swShow         = 5
	swRestore      = 9
	wsOverlapped   = 0x00CF0000 // WS_OVERLAPPEDWINDOW
	cwUseDefault   = 0x80000000
	idcArrow       = 32512
	colorWindow    = 5
	asfwAny        = ^uintptr(0) // ASFW_ANY, (DWORD)-1
	dpiPerMonitor2 = ^uintptr(3) // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, -4
)

var (
	user32                  = windows.NewLazySystemDLL("user32.dll")
	kernel32                = windows.NewLazySystemDLL("kernel32.dll")
	pRegisterClassExW       = user32.NewProc("RegisterClassExW")
	pCreateWindowExW        = user32.NewProc("CreateWindowExW")
	pDefWindowProcW         = user32.NewProc("DefWindowProcW")
	pShowWindow             = user32.NewProc("ShowWindow")
	pSetForegroundWindow    = user32.NewProc("SetForegroundWindow")
	pIsIconic               = user32.NewProc("IsIconic")
	pGetMessageW            = user32.NewProc("GetMessageW")
	pTranslateMessage       = user32.NewProc("TranslateMessage")
	pDispatchMessageW       = user32.NewProc("DispatchMessageW")
	pPostMessageW           = user32.NewProc("PostMessageW")
	pPostQuitMessage        = user32.NewProc("PostQuitMessage")
	pDestroyWindow          = user32.NewProc("DestroyWindow")
	pLoadCursorW            = user32.NewProc("LoadCursorW")
	pSendMessageW           = user32.NewProc("SendMessageW")
	pCreateIconFromResource = user32.NewProc("CreateIconFromResourceEx")
	pAllowSetForeground     = user32.NewProc("AllowSetForegroundWindow")
	pSetDpiAwarenessContext = user32.NewProc("SetProcessDpiAwarenessContext")
	pGetModuleHandleW       = kernel32.NewProc("GetModuleHandleW")
)

type wndClassEx struct {
	Size       uint32
	Style      uint32
	WndProc    uintptr
	ClsExtra   int32
	WndExtra   int32
	Instance   uintptr
	Icon       uintptr
	Cursor     uintptr
	Background uintptr
	MenuName   *uint16
	ClassName  *uint16
	IconSm     uintptr
}

type msg struct {
	Hwnd    uintptr
	Message uint32
	WParam  uintptr
	LParam  uintptr
	Time    uint32
	X, Y    int32
	private uint32
}

// current is the process's one window, for the window procedure.
var current atomic.Pointer[Window]

// AllowForeground lets the process that runs the window come to the front:
// a second start of IntelliDocs calls it before asking the running one to
// show its window, since Windows lets only the process the user last
// used take the foreground.
func AllowForeground() { pAllowSetForeground.Call(asfwAny) }

// New creates the window, hidden, and returns once its WebView2 is ready.
func New(o Options) (*Window, error) {
	if _, err := Available(); err != nil {
		return nil, err
	}
	if o.Log == nil {
		o.Log = func(string, ...any) {}
	}
	if current.Load() != nil {
		return nil, errors.New("the window already exists")
	}
	w := &Window{o: o, done: make(chan struct{})}
	current.Store(w)
	ready := make(chan error, 1)
	go w.run(ready)
	select {
	case err := <-ready:
		if err != nil {
			current.Store(nil)
			return nil, err
		}
		return w, nil
	case <-time.After(60 * time.Second):
		return nil, errors.New("the WebView2 window didn't start within a minute")
	}
}

func (w *Window) run(ready chan<- error) {
	runtime.LockOSThread() // never unlocked: the thread ends with the window
	defer close(w.done)
	_ = windows.CoInitializeEx(0, windows.COINIT_APARTMENTTHREADED)
	// Sharp text on a scaled display; without it Windows stretches a
	// 96-dpi bitmap of the page.
	pSetDpiAwarenessContext.Call(dpiPerMonitor2)

	inst, _, _ := pGetModuleHandleW.Call(0)
	class, _ := windows.UTF16PtrFromString("IntelliDocsWindow")
	title, _ := windows.UTF16PtrFromString(w.o.Title)
	cursor, _, _ := pLoadCursorW.Call(0, idcArrow)
	big, small := w.icon(32), w.icon(16)
	wc := wndClassEx{WndProc: windows.NewCallback(wndProc), Instance: inst, Cursor: cursor,
		Background: colorWindow + 1, ClassName: class, Icon: big, IconSm: small}
	wc.Size = uint32(unsafe.Sizeof(wc))
	if r, _, err := pRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc))); r == 0 {
		ready <- fmt.Errorf("register the window class: %v", err)
		return
	}
	hwnd, _, err := pCreateWindowExW.Call(0, uintptr(unsafe.Pointer(class)), uintptr(unsafe.Pointer(title)),
		wsOverlapped, cwUseDefault, cwUseDefault, 1280, 880, 0, 0, inst, 0)
	if hwnd == 0 {
		ready <- fmt.Errorf("create the window: %v", err)
		return
	}
	w.hwnd = hwnd
	if big != 0 {
		pSendMessageW.Call(hwnd, wmSetIcon, 1, big)
	}
	if small != 0 {
		pSendMessageW.Call(hwnd, wmSetIcon, 0, small)
	}

	c := edge.NewChromium()
	c.DataPath = w.o.ProfileDir
	// The library exits the process after an error it reports; this only
	// gets it into the log first. New checks the runtime beforehand, so
	// the usual failure (no runtime) never gets this far. Once the window
	// is up, it calls WebView2 itself for what can fail at run time
	// (focus, navigate) and logs the error instead: an exit there would
	// take the database and the services down with the window.
	c.SetErrorCallback(func(err error) { w.o.Log("webview: %v", err) })
	if w.o.DevToolsPort > 0 {
		c.Debug = true
		c.AdditionalBrowserArgs = []string{"--remote-debugging-port=" + strconv.Itoa(w.o.DevToolsPort)}
	}
	c.MessageCallback = func(message string, _ *edge.ICoreWebView2, args *edge.ICoreWebView2WebMessageReceivedEventArgs) {
		source, _ := args.GetSource()
		if w.o.OnMessage != nil {
			go w.o.OnMessage(source, message)
		}
	}
	c.Embed(hwnd)
	w.chromium = c
	w.configure()
	if err := w.watchNavigation(); err != nil {
		ready <- err
		return
	}
	w.ready.Store(true)
	c.Resize()
	ready <- nil

	var m msg
	for {
		r, _, _ := pGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
		if int32(r) <= 0 {
			return
		}
		pTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
		pDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
	}
}

// configure turns off what a single-app window doesn't need: the status
// bar, host objects, autofill and saved passwords, and the developer
// tools unless an install is being tested.
func (w *Window) configure() {
	c := w.chromium
	if s, err := c.GetSettings(); err == nil {
		_ = s.PutAreDevToolsEnabled(w.o.DevToolsPort > 0)
		_ = s.PutIsStatusBarEnabled(false)
		_ = s.PutAreHostObjectsAllowed(false)
		_ = s.PutIsZoomControlEnabled(true)
		if s4 := s.GetICoreWebView2Settings4(); s4 != nil {
			_ = s4.PutIsGeneralAutofillEnabled(false)
			_ = s4.PutIsPasswordAutosaveEnabled(false)
		}
	}
	// The library fixes the scale at 100%; follow the monitor's instead.
	if c3 := c.GetController().GetICoreWebView2Controller3(); c3 != nil {
		_ = c3.PutShouldDetectMonitorScaleChanges(true)
	}
}

func (w *Window) icon(size int) uintptr {
	img, got, err := IconImage(w.o.Icon, size)
	if err != nil || len(img) == 0 {
		return 0
	}
	h, _, _ := pCreateIconFromResource.Call(uintptr(unsafe.Pointer(&img[0])), uintptr(len(img)), 1, 0x00030000,
		uintptr(got), uintptr(got), 0)
	return h
}

func wndProc(hwnd, message, wparam, lparam uintptr) uintptr {
	w := current.Load()
	if w == nil || hwnd != w.hwnd {
		r, _, _ := pDefWindowProcW.Call(hwnd, message, wparam, lparam)
		return r
	}
	switch message {
	case wmApp:
		w.drain()
		return 0
	case wmSize:
		if w.ready.Load() {
			w.setVisible(visibleAfterSize(wparam))
			w.chromium.Resize()
		}
	case wmMove:
		if w.ready.Load() {
			_ = w.chromium.NotifyParentWindowPositionChanged()
		}
	case wmActivate:
		if focusOnActivate(wparam) && w.ready.Load() {
			w.focus()
		}
	case wmClose:
		if !w.quitting.Load() {
			// Closing the window leaves IntelliDocs running in the tray.
			pShowWindow.Call(hwnd, swHide)
			return 0
		}
		pDestroyWindow.Call(hwnd)
		return 0
	case wmDestroy:
		pPostQuitMessage.Call(0)
		return 0
	}
	r, _, _ := pDefWindowProcW.Call(hwnd, message, wparam, lparam)
	return r
}

// post runs f on the window's thread.
func (w *Window) post(f func()) {
	w.mu.Lock()
	w.queue = append(w.queue, f)
	w.mu.Unlock()
	pPostMessageW.Call(w.hwnd, wmApp, 0, 0)
}

func (w *Window) drain() {
	w.mu.Lock()
	q := w.queue
	w.queue = nil
	w.mu.Unlock()
	for _, f := range q {
		f()
	}
}

func (w *Window) show() {
	if r, _, _ := pIsIconic.Call(w.hwnd); r != 0 {
		pShowWindow.Call(w.hwnd, swRestore)
	} else {
		pShowWindow.Call(w.hwnd, swShow)
	}
	pSetForegroundWindow.Call(w.hwnd)
	// The WM_ACTIVATE of a first ShowWindow comes before the page is
	// showing, so focus it again now that it is.
	if w.ready.Load() {
		w.setVisible(true)
		w.focus()
	}
}

// setVisible shows or hides the WebView inside the window. WebView2 draws
// nothing until its host says it is visible: without this the window,
// created hidden, showed only its white background over a loaded page.
// Hiding it while minimized lets WebView2 stop drawing, as it asks hosts
// to.
func (w *Window) setVisible(visible bool) {
	if err := w.chromium.GetController().PutIsVisible(visible); err != nil {
		w.o.Log("webview: visible %v: %v", visible, err)
	}
}

// focus moves the keyboard focus into the page. WebView2 refuses while
// it isn't showing (E_INVALIDARG), which only means there is nothing to
// focus yet; the library's Focus would exit the process instead.
func (w *Window) focus() {
	if err := w.chromium.GetController().MoveFocus(edge.COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC); err != nil {
		w.o.Log("webview: focus: %v", err)
	}
}

// navigate shows url, on the window's thread, logging a failure rather
// than exiting the process as the library's Navigate does.
func (w *Window) navigate(url string) {
	core, err := w.chromium.GetController().GetCoreWebView2()
	if err == nil {
		err = core.Navigate(url)
	}
	if err != nil {
		w.o.Log("webview: navigate: %v", err)
	}
}

// Navigate shows url and brings the window forward.
func (w *Window) Navigate(url string) {
	w.post(func() {
		w.navigate(url)
		w.show()
	})
}

// Raise brings the window forward as it is.
func (w *Window) Raise() bool {
	w.post(w.show)
	return true
}

// Close destroys the window (at Quit) and waits, briefly, for its thread.
func (w *Window) Close() {
	w.quitting.Store(true)
	pPostMessageW.Call(w.hwnd, wmClose, 0, 0)
	select {
	case <-w.done:
	case <-time.After(5 * time.Second):
	}
}

// Navigation: two handlers the library doesn't offer, as COM objects
// built in Go. NavigationStarting cancels any top-level navigation the
// window may not show; NewWindowRequested never lets a page open a
// window of its own: the app's addresses open here, others go to
// External.

type comObject struct{ vtbl *[64]uintptr }

func (o *comObject) call(index int, args ...uintptr) uintptr {
	all := append([]uintptr{uintptr(unsafe.Pointer(o))}, args...)
	r, _, _ := syscall.SyscallN(o.vtbl[index], all...)
	return r
}

// uri reads an event's Uri (each args interface has it first, at index 3
// after IUnknown's three methods).
func (o *comObject) uri() string {
	var p *uint16
	if hr := o.call(3, uintptr(unsafe.Pointer(&p))); hr != 0 || p == nil {
		return ""
	}
	defer windows.CoTaskMemFree(unsafe.Pointer(p))
	return windows.UTF16PtrToString(p)
}

type handlerVtbl struct{ QueryInterface, AddRef, Release, Invoke uintptr }

type handler struct {
	vtbl   *handlerVtbl
	invoke func(sender, args *comObject) uintptr
}

var theHandlerVtbl = &handlerVtbl{
	QueryInterface: windows.NewCallback(func(this *handler, _ uintptr, out **handler) uintptr {
		*out = this
		return 0
	}),
	AddRef:  windows.NewCallback(func(*handler) uintptr { return 1 }),
	Release: windows.NewCallback(func(*handler) uintptr { return 1 }),
	Invoke: windows.NewCallback(func(this *handler, sender, args *comObject) uintptr {
		return this.invoke(sender, args)
	}),
}

// handlers stay referenced for the life of the process: WebView2 holds
// their addresses.
var handlers []*handler

// The ICoreWebView2 methods used, by vtable index (IUnknown's three, then
// the interface's in declaration order), and the event arguments'.
const (
	addNavigationStarting  = 3 + 4
	addNewWindowRequested  = 3 + 41
	navStartingPutCancel   = 3 + 5
	newWindowPutHandled    = 3 + 3
	comTrue                = 1
	navigationStartingName = "NavigationStarting"
)

func (w *Window) watchNavigation() error {
	core, err := w.chromium.GetController().GetCoreWebView2()
	if err != nil {
		return fmt.Errorf("webview: %v", err)
	}
	wv := (*comObject)(unsafe.Pointer(core))
	nav := &handler{vtbl: theHandlerVtbl, invoke: func(_, args *comObject) uintptr {
		u := args.uri()
		if !w.allowed(u) {
			args.call(navStartingPutCancel, comTrue)
			w.external(u)
		}
		return 0
	}}
	win := &handler{vtbl: theHandlerVtbl, invoke: func(_, args *comObject) uintptr {
		u := args.uri()
		args.call(newWindowPutHandled, comTrue)
		if w.allowed(u) {
			w.post(func() { w.navigate(u) })
		} else {
			w.external(u)
		}
		return 0
	}}
	handlers = append(handlers, nav, win)
	var token int64
	if hr := wv.call(addNavigationStarting, uintptr(unsafe.Pointer(nav)), uintptr(unsafe.Pointer(&token))); hr != 0 {
		return fmt.Errorf("webview: add %s: %#x", navigationStartingName, hr)
	}
	if hr := wv.call(addNewWindowRequested, uintptr(unsafe.Pointer(win)), uintptr(unsafe.Pointer(&token))); hr != 0 {
		return fmt.Errorf("webview: add NewWindowRequested: %#x", hr)
	}
	return nil
}

func (w *Window) allowed(u string) bool { return w.o.Allowed == nil || w.o.Allowed(u) }

func (w *Window) external(u string) {
	if w.o.External != nil && u != "" {
		go w.o.External(u)
	}
}
