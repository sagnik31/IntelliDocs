package desktop

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"os"
	"strconv"
	"time"
)

// OwnerEmail is the desktop owner account's address. It is never mailed:
// .invalid is reserved for names that resolve nowhere.
const OwnerEmail = "owner@desktop.invalid"

// Secrets are generated on the first run and kept in the data folder,
// readable by this Windows user only (the folder is in their profile).
// Nobody types them: the launcher passes each to the process that needs it.
type Secrets struct {
	InternalToken     string `json:"internal_token"`      // between the API and the AI service
	SuperuserPassword string `json:"superuser_password"`  // the bundled Postgres's postgres role
	APIPassword       string `json:"api_password"`        // intellidocs_api
	AIServicePassword string `json:"ai_service_password"` // intellidocs_ai
	OwnerEmail        string `json:"owner_email"`
	CreatedAtRFC3339  string `json:"created_at"`
}

func randomSecret() (string, error) {
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		return "", err
	}
	return hex.EncodeToString(b), nil
}

// LoadSecrets reads secrets.json. A damaged file is an error.
func LoadSecrets(path string) (Secrets, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return Secrets{}, err
	}
	var s Secrets
	if err := json.Unmarshal(data, &s); err != nil {
		return Secrets{}, Failure(FixDataFolder, fmt.Errorf("%s is damaged: %w", path, err))
	}
	if s.InternalToken == "" || s.SuperuserPassword == "" || s.APIPassword == "" || s.AIServicePassword == "" {
		return Secrets{}, Failuref(FixDataFolder, "%s is missing a secret", path)
	}
	if s.OwnerEmail == "" {
		s.OwnerEmail = OwnerEmail
	}
	return s, nil
}

// LoadOrCreateSecrets reads secrets.json, or writes a new one. A file that
// can't be read is an error, never silently replaced: the database's
// passwords are in it.
func LoadOrCreateSecrets(path string, now time.Time) (Secrets, bool, error) {
	s, err := LoadSecrets(path)
	if err == nil {
		return s, false, nil
	}
	if !errors.Is(err, os.ErrNotExist) {
		return Secrets{}, false, Failure(FixDataFolder, err)
	}
	s = Secrets{OwnerEmail: OwnerEmail, CreatedAtRFC3339: now.UTC().Format(time.RFC3339)}
	for _, p := range []*string{&s.InternalToken, &s.SuperuserPassword, &s.APIPassword, &s.AIServicePassword} {
		if *p, err = randomSecret(); err != nil {
			return Secrets{}, false, err
		}
	}
	if err := writeJSONAtomic(path, s); err != nil {
		return Secrets{}, false, Failure(FixDataFolder, err)
	}
	return s, true, nil
}

// writeJSONAtomic writes v to path through a temporary file, so a crash
// leaves the old file or the new one, never half of either.
func writeJSONAtomic(path string, v any) error {
	data, err := json.MarshalIndent(v, "", "  ")
	if err != nil {
		return err
	}
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, path)
}

// State is what the launcher remembers between runs.
type State struct {
	Ports   map[string]int `json:"ports"`   // by part: postgres, ai, api
	Version string         `json:"version"` // the release that last ran
	// The running launcher's status page, so a second launch (the Start
	// menu again) can open it rather than start another stack.
	StatusPort int    `json:"status_port,omitempty"`
	StatusKey  string `json:"status_key,omitempty"`
}

func LoadState(path string) State {
	var s State
	if data, err := os.ReadFile(path); err == nil {
		_ = json.Unmarshal(data, &s)
	}
	if s.Ports == nil {
		s.Ports = map[string]int{}
	}
	return s
}

func SaveState(path string, s State) error { return writeJSONAtomic(path, s) }

// Preferred ports, away from the usual development ones (5432, 8080, 9000,
// 5173) and from Ollama's 11434.
var PreferredPorts = map[string]int{"postgres": 54329, "ai": 59000, "api": 58080}

// portFree reports whether 127.0.0.1:port can be listened on now.
func portFree(port int) bool {
	l, err := net.Listen("tcp", net.JoinHostPort("127.0.0.1", strconv.Itoa(port)))
	if err != nil {
		return false
	}
	_ = l.Close()
	return true
}

// freePort is a port the system picks.
func freePort() (int, error) {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return 0, err
	}
	defer l.Close()
	return l.Addr().(*net.TCPAddr).Port, nil
}

// ChoosePorts gives each part the port it had last time, else its
// preferred one, else one the system picks, and records the choice. Two
// parts never share one.
func ChoosePorts(st *State, free func(int) bool) error {
	if free == nil {
		free = portFree
	}
	taken := map[int]bool{}
	for _, part := range []string{"postgres", "ai", "api"} {
		chosen := 0
		for _, p := range []int{st.Ports[part], PreferredPorts[part]} {
			if p > 0 && !taken[p] && free(p) {
				chosen = p
				break
			}
		}
		for tries := 0; chosen == 0 && tries < 20; tries++ {
			p, err := freePort()
			if err != nil {
				return Failure(FixPort, err)
			}
			if !taken[p] {
				chosen = p
			}
		}
		if chosen == 0 {
			return Failuref(FixPort, "no free port for %s", part)
		}
		taken[chosen] = true
		st.Ports[part] = chosen
	}
	return nil
}
