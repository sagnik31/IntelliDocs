package desktop

import (
	"os"
	"os/signal"
	"testing"
	"time"
)

// TestHelperChild is the child the runner tests start: it waits for an
// interrupt (or is killed) and says which it got.
func TestHelperChild(t *testing.T) {
	if os.Getenv("INTELLIDOCS_DESKTOP_HELPER_CHILD") != "1" {
		t.Skip("only runs as a child")
	}
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, os.Interrupt)
	select {
	case <-ch:
		os.Exit(0)
	case <-time.After(time.Minute):
		os.Exit(9)
	}
}

func TestOSRunnerStopEndsARealChild(t *testing.T) {
	r := NewOSRunner()
	p, err := r.Start(Cmd{Path: os.Args[0], Args: []string{"-test.run=^TestHelperChild$"},
		Env: append(os.Environ(), "INTELLIDOCS_DESKTOP_HELPER_CHILD=1")})
	if err != nil {
		t.Fatal(err)
	}
	time.Sleep(300 * time.Millisecond) // let it install its handler
	start := time.Now()
	// Ctrl+Break where there is a console to carry it; killed after the
	// grace period where there isn't. Either way it ends.
	_ = p.Stop(3 * time.Second)
	select {
	case <-p.Done():
	case <-time.After(10 * time.Second):
		t.Fatal("the child is still running")
	}
	if time.Since(start) > 8*time.Second {
		t.Fatalf("stopping took %s", time.Since(start))
	}
	if err := p.Stop(time.Second); err != nil {
		t.Fatalf("stopping an ended child: %v", err)
	}
}
