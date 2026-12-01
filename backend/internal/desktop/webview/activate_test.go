package webview

import "testing"

func TestFocusOnActivate(t *testing.T) {
	const minimized = 1 << 16
	for _, c := range []struct {
		wparam uintptr
		want   bool
	}{
		{0, false},             // WA_INACTIVE
		{1, true},              // WA_ACTIVE
		{2, true},              // WA_CLICKACTIVE
		{1 | minimized, false}, // activated while minimized
		{0 | minimized, false},
	} {
		if got := focusOnActivate(c.wparam); got != c.want {
			t.Errorf("focusOnActivate(%#x) = %v, want %v", c.wparam, got, c.want)
		}
	}
}

func TestVisibleAfterSize(t *testing.T) {
	// SIZE_RESTORED, SIZE_MINIMIZED, SIZE_MAXIMIZED
	for wparam, want := range map[uintptr]bool{0: true, 1: false, 2: true} {
		if got := visibleAfterSize(wparam); got != want {
			t.Errorf("visibleAfterSize(%d) = %v, want %v", wparam, got, want)
		}
	}
}
