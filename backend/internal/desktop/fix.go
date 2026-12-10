package desktop

import (
	"errors"
	"fmt"
	"strings"
)

// FixKind names a failure the user can do something about. Each has a
// page (Fixes) that says what happened and what to do; no failure is a
// console window that closes.
type FixKind string

const (
	FixBrokenInstall    FixKind = "broken_install"
	FixDataFolder       FixKind = "data_folder"
	FixLowDisk          FixKind = "low_disk"
	FixPort             FixKind = "port"
	FixDatabase         FixKind = "database"
	FixMigrationRefused FixKind = "migration_refused"
	FixMigrationFailed  FixKind = "migration_failed"
	FixService          FixKind = "service"
	FixOllamaNotLocal   FixKind = "ollama_not_local"
	FixOllamaMissing    FixKind = "ollama_missing"
	FixOllamaNotRunning FixKind = "ollama_not_running"
	FixModelsMissing    FixKind = "models_missing"
	FixPullFailed       FixKind = "pull_failed"
	FixRestoreFailed    FixKind = "restore_failed"
)

// Fix is what a page shows for a failure.
type Fix struct {
	Kind  FixKind
	Title string
	What  string   // what happened, in a sentence
	Steps []string // what to do, in order
}

// FixError is a failure with its kind; Detail is for the log and the
// page's "details" line, never patient data (the launcher sees none).
type FixError struct {
	Kind   FixKind
	Detail string
	Err    error
}

func (e *FixError) Error() string {
	if e.Err != nil {
		return fmt.Sprintf("%s: %v", e.Kind, e.Err)
	}
	return string(e.Kind) + ": " + e.Detail
}

func (e *FixError) Unwrap() error { return e.Err }

// Failure wraps err as a failure of kind.
func Failure(kind FixKind, err error) error {
	return &FixError{Kind: kind, Err: err}
}

// Failuref is a failure of kind with a detail line.
func Failuref(kind FixKind, format string, args ...any) error {
	return &FixError{Kind: kind, Detail: fmt.Sprintf(format, args...)}
}

// KindOf is the fix kind of err, FixService when it has none.
func KindOf(err error) FixKind {
	var fe *FixError
	if errors.As(err, &fe) {
		return fe.Kind
	}
	return FixService
}

// FixFor is the page for err. logs is the logs folder, named in the steps.
func FixFor(err error, l Layout) Fix {
	logs := l.Logs()
	backups := l.Backups()
	switch KindOf(err) {
	case FixBrokenInstall:
		return Fix{FixBrokenInstall, "IntelliDocs's files are incomplete",
			"Some of the program's files are missing, so it can't start.",
			[]string{"Run the IntelliDocs installer again. Your data folder is kept."}}
	case FixDataFolder:
		return Fix{FixDataFolder, "The data folder can't be used",
			"IntelliDocs couldn't create or write to its data folder, " + l.DataDir + ".",
			[]string{"Check that the drive is connected and not full, and that you can create files in that folder.",
				"If another program (an antivirus or a sync tool) locks it, allow IntelliDocs or pause that program.",
				"Then open IntelliDocs again from the Start menu."}}
	case FixLowDisk:
		return Fix{FixLowDisk, "Not enough free disk space",
			"IntelliDocs needs at least 2 GB free on the drive that holds " + l.DataDir + " to set up its database.",
			[]string{"Free some space on that drive (Settings > System > Storage).", "Then open IntelliDocs again from the Start menu."}}
	case FixPort:
		return Fix{FixPort, "No network port is free",
			"IntelliDocs talks to its own parts over ports on this computer only, and none it tried could be used.",
			[]string{"Restart the computer, which frees ports held by programs that have stopped.",
				"Then open IntelliDocs again from the Start menu."}}
	case FixDatabase:
		return Fix{FixDatabase, "The database didn't start",
			"IntelliDocs's own PostgreSQL database couldn't be started or reached.",
			[]string{"Open the logs folder (" + logs + ") and look at postgres.log for the reason.",
				"If the computer was switched off while IntelliDocs ran, opening it again usually recovers the database.",
				"If it still fails, restore a backup: see \"Upgrades and backups\" in IntelliDocs's documentation."}}
	case FixMigrationRefused:
		return Fix{FixMigrationRefused, "This database belongs to another version of IntelliDocs",
			"The database was set up or upgraded by a different release than this one (a newer one, or a changed file), so IntelliDocs stopped without changing it.",
			[]string{"Install the newest IntelliDocs release: an older release can't open a newer database.",
				"If the database is from a release before IntelliDocs' fresh start, this release can't upgrade it: keep a backup and start with a new data folder.",
				"Or restore a backup made before the upgrade, from " + backups + ": see \"Upgrades and backups\" in IntelliDocs's documentation."}}
	case FixMigrationFailed:
		return Fix{FixMigrationFailed, "The database upgrade failed",
			"Upgrading the database to this release failed. The step that failed was undone, and a backup was written first.",
			[]string{"Look at launcher.log in " + logs + " for the step that failed.",
				"To go back, restore the newest backup in " + backups + " and reinstall the release you had: see \"Upgrades and backups\" in IntelliDocs's documentation."}}
	case FixOllamaNotLocal:
		return Fix{FixOllamaNotLocal, "Ollama is set to another computer",
			"The OLLAMA_HOST setting points to a computer other than this one. IntelliDocs only sends documents to models on this computer.",
			[]string{"Remove the OLLAMA_HOST environment variable, or set it to an address on this computer (127.0.0.1:11434).",
				"Then quit IntelliDocs from its tray icon and open it again."}}
	case FixOllamaMissing:
		return Fix{FixOllamaMissing, "Ollama is not installed",
			"IntelliDocs reads documents with models that run in Ollama, on this computer. Ollama wasn't found.",
			[]string{"Install Ollama from https://ollama.com/download (IntelliDocs never installs it for you).",
				"Start Ollama, then choose \"Check again\" here."}}
	case FixOllamaNotRunning:
		return Fix{FixOllamaNotRunning, "Ollama isn't answering",
			"Ollama is installed but didn't answer, even after IntelliDocs tried to start it.",
			[]string{"Start Ollama from the Start menu and wait until its icon shows in the tray.",
				"Then choose \"Check again\" here."}}
	case FixModelsMissing:
		return Fix{FixModelsMissing, "A model is missing",
			"IntelliDocs uses three models in Ollama, and Ollama doesn't have them all yet.",
			[]string{"Choose \"Download\" beside each missing model. The reading models are a few gigabytes each, the router model about 45 MB; IntelliDocs downloads nothing until you choose it.",
				"Or run `ollama pull <model>` yourself, then choose \"Check again\"."}}
	case FixRestoreFailed:
		return Fix{FixRestoreFailed, "The restore failed",
			"Restoring a backup failed part way. Before it started, IntelliDocs backed up the records that were there; the details below name that backup.",
			[]string{"Look at launcher.log and postgres-tools.log in " + logs + " for the step that failed.",
				"Then restore the backup named below to go back to the records you had, or try the restore again."}}
	case FixPullFailed:
		return Fix{FixPullFailed, "The model download failed",
			"Ollama couldn't download a model.",
			[]string{"Check the internet connection and the free disk space, then choose \"Download\" again."}}
	default:
		return Fix{FixService, "A part of IntelliDocs stopped",
			"One of IntelliDocs's parts (its AI service or its server) didn't start or stopped.",
			[]string{"Open the logs folder (" + logs + "): ai-service.log and api.log say why.",
				"Quit IntelliDocs from its tray icon and open it again."}}
	}
}

// detailOf is err's message for the page's details line.
func detailOf(err error) string {
	if err == nil {
		return ""
	}
	// The page already names the kind in its title: the details line is
	// what went wrong, without the kind again.
	var fe *FixError
	if errors.As(err, &fe) {
		if fe.Detail != "" {
			return strings.TrimSpace(fe.Detail)
		}
		if fe.Err != nil {
			return strings.TrimSpace(fe.Err.Error())
		}
	}
	return strings.TrimSpace(err.Error())
}
