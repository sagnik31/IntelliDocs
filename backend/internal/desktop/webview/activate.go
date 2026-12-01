package webview

// focusOnActivate says whether a WM_ACTIVATE with this wParam should move
// the keyboard focus into the page: only when the window is being
// activated (the low word is WA_ACTIVE or WA_CLICKACTIVE) and isn't
// minimized (the high word is zero). WebView2 refuses to take the focus
// while it isn't showing, as during the window's first ShowWindow.
func focusOnActivate(wparam uintptr) bool {
	return wparam&0xFFFF != 0 && (wparam>>16)&0xFFFF == 0
}

// visibleAfterSize says whether the WebView should be visible after a
// WM_SIZE with this wParam: hidden while the window is minimized
// (SIZE_MINIMIZED), visible otherwise.
func visibleAfterSize(wparam uintptr) bool {
	const sizeMinimized = 1
	return wparam != sizeMinimized
}
