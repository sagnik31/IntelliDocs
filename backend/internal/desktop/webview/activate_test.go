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
