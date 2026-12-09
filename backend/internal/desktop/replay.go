package desktop

import (
	"errors"
	"fmt"
	"os"
	"strings"
)

// aiServiceEnv is the AI service's environment: the data folder's
// database as the AI service's role, the internal token, desktop mode and
// the user's local Ollama. The launcher's service and `intellidocs.exe replay`
// use the same.
func aiServiceEnv(L Layout, environ []string, pg *Postgres, s Secrets, version, ollamaURL, worker string) []string {
	return ChildEnv(environ, []string{L.AIDir()}, map[string]string{
		"DATABASE_URL":             pg.URL(AIServiceRole, s.AIServicePassword, DatabaseName),
		"INTERNAL_API_TOKEN":       s.InternalToken,
		"INTELLIDOCS_MODE":         "desktop",
		"INTELLIDOCS_RESOURCE_DIR": L.AIDir(),
		"INTELLIDOCS_LOG_FILE":     L.Log("ai-service.jsonl"),
		"INTELLIDOCS_CODE_VERSION": version,
		"INTELLIDOCS_WORKER":       worker,
		// Local Ollama only, whatever the user's environment says; the
		// service refuses to start in desktop mode otherwise. Never
		// INTELLIDOCS_SYNTHETIC_DEPLOYMENT: these are the user's own documents.
		"OLLAMA_HOST":                   ollamaURL,
		"INTELLIDOCS_PRIMARY_PROVIDER":  "ollama",
		"INTELLIDOCS_FALLBACK_PROVIDER": "ollama",
		"INTELLIDOCS_ROUTER_MODEL":      RouterModel,
		"PYTHONUTF8":                    "1",
		"PYTHONIOENCODING":              "utf-8",
	})
}

// ErrNotSetUp means the data folder has no IntelliDocs database to replay from.
var ErrNotSetUp = errors.New("IntelliDocs has not been set up in this data folder")

// ReplayCmd is `intellidocs.exe replay <step_id>`: the bundled AI service's
// replay of a stored step (the same code as `python -m pipeline.replay`),
// against the data folder's database, so no Python, packages or checkout
// are needed. IntelliDocs must be running, for its database. It prints the
// comparison, document content included, to the console it was started
// from, and writes nothing to the database. Unlike the trace screen's
// Replay button it doesn't wait for the worker's turn: it is the
// developer's command. See docs/adr/0006-durable-traceable-runs.md.
func ReplayCmd(L Layout, environ []string, getenv func(string) string, version, stepID string) (Cmd, error) {
	if strings.TrimSpace(stepID) == "" || strings.HasPrefix(stepID, "-") {
		return Cmd{}, fmt.Errorf("replay needs a step id")
	}
	s, err := LoadSecrets(L.SecretsFile())
	if errors.Is(err, os.ErrNotExist) {
		return Cmd{}, ErrNotSetUp
	}
	if err != nil {
		return Cmd{}, err
	}
	st := LoadState(L.StateFile())
	port := st.Ports["postgres"]
	if port == 0 {
		return Cmd{}, ErrNotSetUp
	}
	ollamaURL, err := OllamaURL(getenv("OLLAMA_HOST"))
	if err != nil {
		return Cmd{}, err
	}
	pg := &Postgres{L: L, Port: port}
	return Cmd{
		Path: L.AIExe(),
		Args: []string{"--replay", stepID},
		Env:  aiServiceEnv(L, environ, pg, s, version, ollamaURL, "0"),
		Dir:  L.AIDir(),
	}, nil
}
