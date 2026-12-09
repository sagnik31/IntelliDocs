package desktop

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// `intellidocs.exe replay <step_id>` runs the bundled AI service's replay
// against the data folder's database as the AI service's role, on local
// Ollama, with no worker.
func TestReplayRunsTheBundledServiceAgainstTheDataFolder(t *testing.T) {
	dir := t.TempDir()
	L := Layout{AppDir: filepath.Join(dir, "app"), DataDir: filepath.Join(dir, "data")}
	none := func(string) string { return "" }
	if _, err := ReplayCmd(L, nil, none, "v1", "3f1e"); !errors.Is(err, ErrNotSetUp) {
		t.Fatalf("no data folder: %v", err)
	}
	if err := os.MkdirAll(L.DataDir, 0o700); err != nil {
		t.Fatal(err)
	}
	s, _, err := LoadOrCreateSecrets(L.SecretsFile(), time.Now())
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ReplayCmd(L, nil, none, "v1", "3f1e"); !errors.Is(err, ErrNotSetUp) {
		t.Fatalf("no port chosen yet: %v", err)
	}
	if err := SaveState(L.StateFile(), State{Ports: map[string]int{"postgres": 54329}}); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{"", " ", "--live"} {
		if _, err := ReplayCmd(L, nil, none, "v1", bad); err == nil {
			t.Errorf("step id %q accepted", bad)
		}
	}
	if _, err := ReplayCmd(L, nil, func(string) string { return "http://10.0.0.5:11434" }, "v1", "3f1e"); err == nil {
		t.Error("an Ollama off this machine was accepted")
	}

	cmd, err := ReplayCmd(L, []string{"OLLAMA_HOST=elsewhere:1", "INTELLIDOCS_WORKER=1"}, none, "v1", "3f1e")
	if err != nil {
		t.Fatal(err)
	}
	if cmd.Path != L.AIExe() || strings.Join(cmd.Args, " ") != "--replay 3f1e" || cmd.Dir != L.AIDir() {
		t.Errorf("cmd = %+v", cmd)
	}
	env := strings.Join(cmd.Env, "\n")
	for _, want := range []string{
		"INTELLIDOCS_WORKER=0", "INTELLIDOCS_MODE=desktop", "OLLAMA_HOST=http://127.0.0.1:11434",
		"DATABASE_URL=postgres://" + AIServiceRole + ":", "@127.0.0.1:54329/" + DatabaseName,
	} {
		if !strings.Contains(env, want) {
			t.Errorf("env lacks %q", want)
		}
	}
	if strings.Contains(env, s.SuperuserPassword) || strings.Contains(env, s.APIPassword) {
		t.Error("the replay got a password other than the AI service's")
	}
}
