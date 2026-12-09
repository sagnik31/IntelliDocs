// Package desktop is the Windows desktop launcher's logic: it lays out the
// data folder, starts the bundled PostgreSQL, the AI service and the API
// on this machine, checks the user's Ollama, and stops them again. The
// executable in cmd/desktop adds the tray, the single-instance lock and
// the browser. See docs/adr/0014-desktop-release.md.
//
// Everything that touches the operating system goes through a Runner (for
// commands and child processes) or an HTTP client, so the tests drive it
// with fakes.
package desktop

import (
	"os"
	"path/filepath"
)

// Layout is where the program and its data are.
//
//	AppDir (%LOCALAPPDATA%\Programs\IntelliDocs)
//	  intellidocs.exe, intellidocs-api.exe, intellidocsctl.exe
//	  ai-service\intellidocs-ai.exe, with prompt\, schemas\, routing\ and evaluated-models.json
//	  pgsql\bin\ (initdb, pg_ctl, pg_dump, pg_restore, postgres)
//	  web\ (the built frontend)
//	  db\ (migrations\, api_role.sql, ai_service_role.sql)
//	DataDir (%LOCALAPPDATA%\IntelliDocs)
//	  pgdata\, uploads\, logs\, backups\, webview\, secrets.json, state.json
type Layout struct {
	AppDir  string
	DataDir string
}

func (l Layout) APIExe() string     { return filepath.Join(l.AppDir, "intellidocs-api.exe") }
func (l Layout) AIDir() string      { return filepath.Join(l.AppDir, "ai-service") }
func (l Layout) AIExe() string      { return filepath.Join(l.AIDir(), "intellidocs-ai.exe") }
func (l Layout) PGBin() string      { return filepath.Join(l.AppDir, "pgsql", "bin") }
func (l Layout) WebDir() string     { return filepath.Join(l.AppDir, "web") }
func (l Layout) DBDir() string      { return filepath.Join(l.AppDir, "db") }
func (l Layout) SamplesDir() string { return filepath.Join(l.AppDir, "samples") }

func (l Layout) PGData() string      { return filepath.Join(l.DataDir, "pgdata") }
func (l Layout) Uploads() string     { return filepath.Join(l.DataDir, "uploads") }
func (l Layout) Logs() string        { return filepath.Join(l.DataDir, "logs") }
func (l Layout) Backups() string     { return filepath.Join(l.DataDir, "backups") }
func (l Layout) Updates() string     { return filepath.Join(l.DataDir, "updates") }
func (l Layout) SecretsFile() string { return filepath.Join(l.DataDir, "secrets.json") }
func (l Layout) StateFile() string   { return filepath.Join(l.DataDir, "state.json") }

// WebViewProfile is the app window's own browser profile.
func (l Layout) WebViewProfile() string { return filepath.Join(l.DataDir, "webview") }
func (l Layout) Log(name string) string {
	return filepath.Join(l.Logs(), name)
}

// pgTool is a PostgreSQL program in the bundle.
func (l Layout) pgTool(name string) string { return filepath.Join(l.PGBin(), name+".exe") }

// DefaultLayout is the installed one: the program beside this executable,
// the data in %LOCALAPPDATA%\IntelliDocs.
func DefaultLayout() (Layout, error) {
	exe, err := os.Executable()
	if err != nil {
		return Layout{}, err
	}
	local, err := os.UserCacheDir() // %LOCALAPPDATA% on Windows
	if err != nil {
		return Layout{}, err
	}
	return Layout{AppDir: filepath.Dir(exe), DataDir: filepath.Join(local, "IntelliDocs")}, nil
}

// PrepareDataDir creates the data folder and its parts and checks that a
// file can be written there; any failure is a FixDataFolder.
func (l Layout) PrepareDataDir() error {
	for _, d := range []string{l.DataDir, l.Uploads(), l.Logs(), l.Backups()} {
		if err := os.MkdirAll(d, 0o700); err != nil {
			return Failure(FixDataFolder, err)
		}
	}
	probe := filepath.Join(l.DataDir, ".write-test")
	if err := os.WriteFile(probe, []byte("ok"), 0o600); err != nil {
		return Failure(FixDataFolder, err)
	}
	_ = os.Remove(probe)
	return nil
}

// Missing lists the program's parts that aren't where they should be: a
// broken install, which reinstalling fixes.
func (l Layout) Missing() []string {
	var missing []string
	for _, p := range []string{l.APIExe(), l.AIExe(), l.pgTool("initdb"), l.pgTool("pg_ctl"), l.pgTool("pg_dump"), l.pgTool("pg_restore"),
		filepath.Join(l.WebDir(), "index.html"), filepath.Join(l.DBDir(), "migrations"),
		filepath.Join(l.DBDir(), "api_role.sql"), filepath.Join(l.DBDir(), "ai_service_role.sql")} {
		if _, err := os.Stat(p); err != nil {
			missing = append(missing, p)
		}
	}
	return missing
}
