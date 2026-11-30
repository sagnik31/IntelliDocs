//go:build !windows

// Package webview is the desktop app's own window, which exists only on
// Windows; elsewhere New fails and the launcher opens the browser.
package webview

import "errors"

// Options configure the window (see the Windows build).
type Options struct {
	Title        string
	Icon         []byte
	ProfileDir   string
	Allowed      func(url string) bool
	External     func(url string)
	OnMessage    func(source, message string)
	DevToolsPort int
	Log          func(format string, args ...any)
}

var errUnsupported = errors.New("the app window needs Windows")

// Available always fails off Windows.
func Available() (string, error) { return "", errUnsupported }

// AllowForeground does nothing off Windows.
func AllowForeground() {}

// Window is never created off Windows.
type Window struct{}

func New(Options) (*Window, error) { return nil, errUnsupported }
func (*Window) Navigate(string)    {}
func (*Window) Raise() bool        { return false }
func (*Window) Close()             {}
