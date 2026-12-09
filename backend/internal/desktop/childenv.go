package desktop

import (
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// keptVariables are the only variables of the user's environment a child
// gets: what Windows programs need to run at all (the system folders, the
// temp folder, the profile). Everything else, PATH, PYTHON*, PG*, INTELLIDOCS_*,
// OLLAMA_*, proxies, API keys, is dropped, and the launcher sets what each
// child needs, so nothing on the machine can change how IntelliDocs runs.
// Compared ignoring case, as Windows does.
var keptVariables = []string{
	"SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT",
	"TEMP", "TMP", "USERPROFILE", "USERNAME", "USERDOMAIN", "COMPUTERNAME",
	"HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "APPDATA", "ProgramData",
	"ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "CommonProgramFiles",
	"NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER", "OS",
}

// ChildEnv is the environment for a child: the kept variables from base,
// a PATH of pathDirs then the Windows system folders, and set.
func ChildEnv(base []string, pathDirs []string, set map[string]string) []string {
	keep := map[string]bool{}
	for _, k := range keptVariables {
		keep[strings.ToUpper(k)] = true
	}
	out := map[string]string{} // upper-case name -> "Name=value"
	sysRoot := ""
	for _, kv := range base {
		name, value, ok := strings.Cut(kv, "=")
		if !ok || name == "" {
			continue
		}
		up := strings.ToUpper(name)
		if keep[up] {
			out[up] = name + "=" + value
			if up == "SYSTEMROOT" {
				sysRoot = value
			}
		}
	}
	path := append([]string{}, pathDirs...)
	if sysRoot != "" {
		path = append(path, filepath.Join(sysRoot, "System32"), sysRoot, filepath.Join(sysRoot, "System32", "Wbem"))
	}
	out["PATH"] = "PATH=" + strings.Join(path, string(os.PathListSeparator))
	for k, v := range set {
		out[strings.ToUpper(k)] = k + "=" + v
	}
	env := make([]string, 0, len(out))
	for _, kv := range out {
		env = append(env, kv)
	}
	sort.Strings(env)
	return env
}

// ClearWebViewEnv removes the WEBVIEW2_* variables from the launcher's own
// environment, which the window's engine would otherwise read (extra
// browser arguments, another runtime or profile folder): the user's
// environment never changes the app (ADR 0014).
func ClearWebViewEnv() {
	for _, kv := range os.Environ() {
		k, _, _ := strings.Cut(kv, "=")
		if strings.HasPrefix(strings.ToUpper(k), "WEBVIEW2_") {
			_ = os.Unsetenv(k)
		}
	}
}
