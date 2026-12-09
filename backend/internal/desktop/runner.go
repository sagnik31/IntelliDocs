package desktop

import (
	"context"
	"errors"
	"io"
	"os"
	"os/exec"
	"sync"
	"time"
)

// Cmd is a program to run.
type Cmd struct {
	Path string
	Args []string
	Env  []string
	Dir  string
	// Log receives the program's output; nil discards it.
	Log io.Writer
	// Detached: the user's own program (Ollama), which must outlive IntelliDocs:
	// not in the job, no shared console, its own environment.
	Detached bool
}

// Process is a started child.
type Process interface {
	Pid() int
	// Done is closed when the process has exited; Err then says how.
	Done() <-chan struct{}
	Err() error
	// Stop asks the process to exit (Ctrl+Break, which the API and uvicorn
	// both shut down gracefully on) and kills it after grace.
	Stop(grace time.Duration) error
}

// Runner runs commands and starts children. The real one (OSRunner) puts
// every child that isn't Detached in a job object that dies with the
// launcher; tests use a fake.
type Runner interface {
	Run(ctx context.Context, c Cmd) error
	Start(c Cmd) (Process, error)
	// Adopt puts an already running process (Postgres, which pg_ctl starts)
	// in the job, so it dies with the launcher too.
	Adopt(pid int) error
}

// OSRunner is the real Runner.
type OSRunner struct {
	job jobHandle
}

// NewOSRunner creates the job object children are put in. On a system
// without job objects it still runs children, without the guarantee.
func NewOSRunner() *OSRunner {
	return &OSRunner{job: newJob()}
}

func (r *OSRunner) command(ctx context.Context, c Cmd) *exec.Cmd {
	var cmd *exec.Cmd
	if ctx != nil {
		cmd = exec.CommandContext(ctx, c.Path, c.Args...)
	} else {
		cmd = exec.Command(c.Path, c.Args...)
	}
	cmd.Env = c.Env
	cmd.Dir = c.Dir
	if c.Log != nil {
		cmd.Stdout, cmd.Stderr = c.Log, c.Log
	}
	cmd.SysProcAttr = sysProcAttr(c.Detached)
	return cmd
}

func (r *OSRunner) Run(ctx context.Context, c Cmd) error {
	cmd := r.command(ctx, c)
	if err := cmd.Start(); err != nil {
		return err
	}
	r.job.assign(cmd.Process.Pid)
	return cmd.Wait()
}

func (r *OSRunner) Start(c Cmd) (Process, error) {
	cmd := r.command(nil, c)
	if err := cmd.Start(); err != nil {
		return nil, err
	}
	if !c.Detached {
		r.job.assign(cmd.Process.Pid)
	}
	p := &osProcess{cmd: cmd, done: make(chan struct{})}
	go func() {
		err := cmd.Wait()
		p.mu.Lock()
		p.err = err
		p.mu.Unlock()
		close(p.done)
	}()
	return p, nil
}

func (r *OSRunner) Adopt(pid int) error { return r.job.assign(pid) }

type osProcess struct {
	cmd  *exec.Cmd
	done chan struct{}
	mu   sync.Mutex
	err  error
}

func (p *osProcess) Pid() int              { return p.cmd.Process.Pid }
func (p *osProcess) Done() <-chan struct{} { return p.done }
func (p *osProcess) Err() error {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.err
}

func (p *osProcess) Stop(grace time.Duration) error {
	select {
	case <-p.done:
		return nil
	default:
	}
	if err := interrupt(p.cmd.Process.Pid); err != nil {
		_ = p.cmd.Process.Kill()
	}
	select {
	case <-p.done:
		return nil
	case <-time.After(grace):
		_ = p.cmd.Process.Kill()
		<-p.done
		return errors.New("did not stop in time; killed")
	}
}

// openLog opens a log file for appending.
func openLog(path string) (*os.File, error) {
	return os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
}
