package desktop

import (
	"context"
	"errors"
	"sync"
	"time"
)

// fakeRunner records what it is asked to run; onStart decides what each
// started child does.
type fakeRunner struct {
	mu      sync.Mutex
	ran     []Cmd
	started []Cmd
	adopted []int
	runErr  error
	onStart func(c Cmd) *fakeProcess
	onRun   func(c Cmd) error // when set, decides what Run does
}

func (r *fakeRunner) Run(_ context.Context, c Cmd) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.ran = append(r.ran, c)
	if r.onRun != nil {
		return r.onRun(c)
	}
	return r.runErr
}

func (r *fakeRunner) ranCmds() []Cmd {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]Cmd(nil), r.ran...)
}

func (r *fakeRunner) Start(c Cmd) (Process, error) {
	r.mu.Lock()
	r.started = append(r.started, c)
	on := r.onStart
	r.mu.Unlock()
	if on == nil {
		return newFakeProcess(), nil
	}
	p := on(c)
	if p == nil {
		return nil, errors.New("cannot start")
	}
	return p, nil
}

func (r *fakeRunner) Adopt(pid int) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.adopted = append(r.adopted, pid)
	return nil
}

func (r *fakeRunner) startedCmds() []Cmd {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]Cmd(nil), r.started...)
}

// fakeProcess runs until exit or Stop.
type fakeProcess struct {
	once    sync.Once
	done    chan struct{}
	err     error
	stopped bool
	mu      sync.Mutex
}

func newFakeProcess() *fakeProcess { return &fakeProcess{done: make(chan struct{})} }

func (p *fakeProcess) Pid() int              { return 4242 }
func (p *fakeProcess) Done() <-chan struct{} { return p.done }
func (p *fakeProcess) Err() error {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.err
}

func (p *fakeProcess) exit(err error) {
	p.once.Do(func() {
		p.mu.Lock()
		p.err = err
		p.mu.Unlock()
		close(p.done)
	})
}

func (p *fakeProcess) Stop(time.Duration) error {
	p.mu.Lock()
	p.stopped = true
	p.mu.Unlock()
	p.exit(nil)
	return nil
}

func (p *fakeProcess) wasStopped() bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.stopped
}
