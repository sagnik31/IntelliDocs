package desktop

import (
	"context"
	"net"
	"sync"
	"testing"
	"time"
)

// closedPort is a local port nothing listens on: a health check there
// never answers.
func closedPort(t *testing.T) int {
	t.Helper()
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := ln.Addr().(*net.TCPAddr).Port
	ln.Close()
	return port
}

// Quit while a service is still starting (its health check not yet
// answering) stops it at once, and the next service is never started.
func TestQuitWhileAServiceIsStartingStopsIt(t *testing.T) {
	var mu sync.Mutex
	var procs []*fakeProcess
	r := &fakeRunner{onStart: func(Cmd) *fakeProcess {
		mu.Lock()
		defer mu.Unlock()
		p := newFakeProcess()
		procs = append(procs, p)
		return p
	}}
	l := testLauncher(t, r, nil)
	l.o.HealthTimeout = time.Minute
	l.state.Ports["ai"], l.state.Ports["api"] = closedPort(t), closedPort(t)
	l.ollamaURL = "http://127.0.0.1:11434"

	started := make(chan error, 1)
	go func() { started <- l.startServices() }()
	for deadline := time.Now().Add(5 * time.Second); len(r.startedCmds()) == 0; time.Sleep(10 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatal("the AI service was never started")
		}
	}

	stopped := make(chan struct{})
	go func() { l.Stop(context.Background()); close(stopped) }()
	select {
	case <-stopped:
	case <-time.After(l.o.StopGrace + 5*time.Second):
		mu.Lock()
		for _, p := range procs {
			_ = p.Stop(0) // let the test end
		}
		mu.Unlock()
		t.Fatal("Stop didn't return while a service was starting")
	}
	select {
	case <-started:
	case <-time.After(5 * time.Second):
		t.Fatal("startup carried on after Stop")
	}
	mu.Lock()
	defer mu.Unlock()
	if len(procs) != 1 || !procs[0].wasStopped() {
		t.Errorf("%d processes started, the first stopped: %v; want only the AI service, stopped", len(procs),
			len(procs) > 0 && procs[0].wasStopped())
	}
	if st := l.Status(); st.Phase != "stopped" {
		t.Errorf("phase = %s, want stopped", st.Phase)
	}
}
