# Windows desktop app

IntelliDocs for one person on one Windows computer: an installer that sets up its own database and runs the whole app locally, on the Ollama you already have. Nothing to configure and no password to choose: the launcher signs you in. The decision and its trade-offs are in [ADR 0014](adr/0014-desktop-release.md).

It is the same research demo as the server build, **not a medical device**: a document that passes every check has not been read by a person and may still hold a wrong value, and one with flagged values needs a person to review them and sign it off. A release is a build of the code. It is not the exact setup the evals measured, and the Settings page says which models differ from the evaluated ones.

## Requirements

| | |
|---|---|
| Windows | 10 or 11, 64-bit. No administrator rights needed |
| Memory | 16 GB recommended; the models run on the CPU unless Ollama finds a GPU |
| Disk | about 1 GB for the program, 2 GB free for the data at first run, and about 8 GB for the three models (in Ollama's own folder; the router model is 45 MB of it) |
| [Ollama](https://ollama.com/download) | 0.30.9+, installed for your Windows account. IntelliDocs uses `qwen3.5:4b`, `gemma4:e2b` and `all-minilm` through it |

Ollama is not bundled: it is your own install, with your own settings and model folder. IntelliDocs starts it if it is installed but not running, and uses `OLLAMA_HOST` when you have set it, but only when it names this computer. An Ollama elsewhere is refused, so no document is sent to another machine to be read ([ADR 0005](adr/0005-local-models-with-fallback.md)). The launcher never reads IntelliDocs's other settings from the environment: whatever `INTELLIDOCS_*` variables are set, the desktop app always runs its models (the two that read documents, and `all-minilm`, which routes the ones the rules can't place) on local Ollama.

## Install

1. Download `IntelliDocs-Setup-<version>.exe` and `SHA256SUMS` from the [releases page](https://github.com/sagnik31/intellidocs/releases).
2. Check the download against `SHA256SUMS`:

   ```powershell
   Get-FileHash .\IntelliDocs-Setup-2026.12.19.1.exe -Algorithm SHA256
   ```

   The hash must be the one in `SHA256SUMS`.
3. Run the installer. **SmartScreen** shows "Windows protected your PC" because the installer isn't code-signed: choose **More info**, check that the file name is right, then **Run anyway**. Checking the hash above is what stands in for the signature.
4. Setup installs to `%LOCALAPPDATA%\Programs\IntelliDocs` and adds a Start menu entry, plus a desktop shortcut and start-at-sign-in if you tick them.

A silent install is `IntelliDocs-Setup-<version>.exe /VERYSILENT /CURRENTUSER`.

## First run

Start **IntelliDocs** from the Start menu. The first start takes a minute or two: it creates the database, sets it up, and makes your account. If that first start is cut short after the account was made, the next start finishes setting it up. Then it checks Ollama:

- **All three models there:** the app opens in its own window, signed in.
- **A model missing:** the status page opens with a **Download** button for each. IntelliDocs downloads a model only when you click it, through your Ollama, and shows the progress. `all-minilm`, the small router model, only places documents the rules can't.
- **Ollama not installed, or not answering:** the status page says so and what to do; **Check again** retries.

The app has a window of its own: Microsoft Edge WebView2, the engine Windows 10 and 11 carry, with its own browser profile in the data folder (`webview\`), so your session lives there and in no browser that other sites or extensions share. The status page (model downloads, fixes) shows in the same window. Links within the app stay in it; any other link opens in your default browser. If the WebView2 runtime is missing (only on an older Windows 10), setup installs it for your account with Microsoft's own installer, which needs the internet; if that fails, IntelliDocs opens in your default browser instead.

**Closing the window doesn't stop IntelliDocs**: it keeps running in the tray, so documents keep being read. The tray icon has **Open IntelliDocs** (shows the window again), **Status and setup**, **Open data folder**, **Open sample documents** (synthetic documents to try), and **Quit IntelliDocs**, which stops the app and its database (the status page has a Quit button too). Starting IntelliDocs again while it runs brings its window forward.

**A notification when a document is done.** While IntelliDocs runs, a Windows notification says when documents finish, fail or need a review, with how many of each (a document a person stopped is not announced), once for each time a document is processed (a document processed again is announced again, even when it ends as before); it names no patient and no document, since Windows keeps notifications in a history of its own outside the data folder. Clicking it opens the document (or the list, for several) in the window. Windows shows them only for the Start menu entry setup made, so a copy started from elsewhere shows none; turn them off in **Settings › System › Notifications › IntelliDocs**. Setup registers the `intellidocs:` address the click opens, which only ever opens a page of the app ([ADR 0014](adr/0014-desktop-release.md)).

The app is the server build with a few things changed: one account (yours, with both the reviewer and admin roles), no passwords or setup links, no Staff page, Account page or **Log out**, no sign-out when idle (the Windows lock screen guards an unattended computer; a session still ends 12 hours after it started, and the window signs in again by itself), and a **Settings** page with the version, the data folder, the models' digests and a way to the backups on the status page. Uploading (several files at once), reading, reviewing and signing off, the documents list, deleting, printing and exporting work as described in [How it works](how-it-works.md).

When something fails (a port taken, a damaged data folder, an upgrade that can't run), the status page names it, says what to do, and points to the log.

## Your data

Everything is in `%LOCALAPPDATA%\IntelliDocs`, and the app sends none of it anywhere. The few times it goes online, and what for, are under [What goes online](data-and-threats.md#what-goes-online):

| | |
|---|---|
| `pgdata\` | the database (a PostgreSQL 18 cluster that only listens on 127.0.0.1, on its own port) |
| `uploads\` | the documents you uploaded |
| `backups\` | your backups (`manual-<time>\`, each a database dump, a copy of `uploads\` and a `backup.json`), and the database dumps taken before each upgrade |
| `updates\` | an update's installer while it is checked and installed; emptied at the next start |
| `webview\` | the app window's browser profile: its cookies (your session) and cache |
| `logs\` | the launcher's, the database's and each service's logs, spans and metrics. They hold ids, counts and field names, never a document's values or a patient's name ([ADR 0008](adr/0008-patient-data-protection.md)) |
| `secrets.json` | the generated database passwords and the token between the services. Like the rest of your profile, only your Windows account (and an administrator) can read it. Keep it with `pgdata\` |
| `state.json` | the ports and the last version that ran |

Nothing is encrypted at rest beyond what Windows does for your profile; use BitLocker for that. To move IntelliDocs to another computer or Windows account, quit it and copy the whole folder. The database names each original by its path, so on every start (and after a restore) IntelliDocs points each document whose file is in this folder's `uploads\` at it there; only the count is logged. A backup made on another computer restores the same way.

**Deleting erases nothing.** Deleting a document hides it everywhere in the app (lists, searches, pages, the summary, the tools and the chat; a deleted folder's conversations are hidden too, and an answer citing a deleted document says so on its chip) but keeps its rows in `pgdata\` and its files in `uploads\`, with who deleted it and when; it frees no disk space, and the app can't bring it back yet ([ADR 0008](adr/0008-patient-data-protection.md)). To remove a document's data for good, delete it in the app first (which takes it out of its folder's summary), then purge it at the database as its owner (the `postgres` user, whose password is in `secrets.json`) with two statements. `DELETE FROM chat_turns WHERE documents_read ? '<id>';` removes every chat question that read it, with its answer and model calls. `DELETE FROM documents WHERE id = '<id>';` removes the document and, by cascade, its record, runs, steps, model calls, reviews, decisions and jobs. `intellidocsctl orphan-uploads` then lists the upload files no row names, to delete by hand. Their audit trail stays, with ids only.

## Upgrades and backups

**From the app:** **Settings › Check for updates** (or **Check for updates** on the status page) asks GitHub for the latest published release. The app contacts GitHub at no other time. When a newer release is out, the status page offers **Install IntelliDocs <version>**, with a link to what's new. Installing it:

1. downloads `SHA256SUMS`, `SHA256SUMS.sig` and the installer into the data folder's `updates\`. A download that sends nothing for a minute, or takes more than 30 minutes in all, is given up and its partial file deleted, so a stalled connection never holds up a backup or restore,
2. checks the signature with the project's public key, which IntelliDocs carries, and then checks the installer against the signed checksum. Anything that fails a check is deleted and never run.
3. backs up everything, as **Back up now** does. The backup is listed as "made before an update".
4. closes IntelliDocs, checks the installer against the signed checksum once more (one that changed since is not run), and runs it silently. The installer replaces the program and starts IntelliDocs again, which upgrades the database as below.

A development build, or a build made without the public key, doesn't offer updates. An update can't be undone from the app: the backup made first holds your data, and an older installer can still be run by hand ([ADR 0014](adr/0014-desktop-release.md)).

**By hand:** install a newer release over the old one. The installer doesn't touch the data folder. Quit IntelliDocs first; setup asks you to if it's running.

On its next start IntelliDocs compares the database with the release:

- **Nothing to change:** it starts.
- **An upgrade to make:** it first backs up the database to `backups\<date>-v<old version>.dump` (keeping the last three), then applies the release's migrations, each in its own transaction. A migration that fails changes nothing, and the status page says so.
- **A database from a newer release, or one changed by hand:** it refuses to start rather than guess. Install the newer release again.
- **A database from a release before IntelliDocs' fresh start:** the migrations began again from one baseline when the old patient and case model was retired ([ADR 0019](adr/0019-intellidocs-routing-filing-and-folders.md)), so such a database has a different first migration and is refused, with a message that says so. It can't be upgraded: keep a backup of it and start with a new data folder.

**Back up and restore** from the status page (the tray's **Status and setup**). **Back up now** writes `backups\manual-<time>\`: a dump of the database, a copy of every uploaded file, and `backup.json` (when, which release, the database's migration), written last, so a folder without it is an unfinished backup and is never offered. Backups are kept until you delete their folders. **Restore** beside a backup stops the server and the AI service, backs up what is there now (listed as "made before a restore"), replaces the database (in one transaction) and the uploads with the backup's, upgrades the database when the backup is from an older release, and starts them again. The app window can't be used until it finishes. A backup from a newer release is refused: install that release first. Before anything changes, the restore checks the backup: its uploads folder must hold as many files as were copied, and its database dump must read through (`pg_restore --list`); a backup that fails either is refused. If the database is empty (left so by a crash during an earlier restore), there is nothing to back up first and the restore goes ahead. If a restore fails after the database was emptied, IntelliDocs puts back the backup it made first by itself and says so; if that fails too, the status page names that backup, to restore by hand. Copy a backup folder elsewhere (another drive) to keep it if the computer is lost; it holds patient records, so keep it where they may be kept ([ADR 0014](adr/0014-desktop-release.md)).

The dumps taken before an upgrade are not offered on the status page. To restore one, quit IntelliDocs, then from `%LOCALAPPDATA%\Programs\IntelliDocs\pgsql\bin`, with the cluster started by `pg_ctl` and `superuser_password` from `secrets.json` as `PGPASSWORD`, run `pg_restore -h 127.0.0.1 -p <the postgres port in state.json> -U postgres -d intellidocs --clean --if-exists <the .dump>`. Then stop the cluster and start IntelliDocs.

### Replaying a step

The trace of a document (Full trace, on its page) has a **Replay** button on each step that can be replayed. From a console, `intellidocs.exe replay <step_id>` does the same with the bundled AI service against this data folder's database (add `--data-dir` for another folder), so no Python or source checkout is needed. IntelliDocs must be running, for its database. The command prints the stored and replayed replies, which are document content, to the console; it writes nothing, and unlike the button it doesn't wait for the worker, so run it when no document is being read ([ADR 0006](adr/0006-durable-traceable-runs.md)).

## Uninstall

Uninstall from **Settings › Apps** (or the Start menu). The uninstaller removes the program and asks whether to delete the data folder too, with **No** as the default. A silent uninstall (`unins000.exe /VERYSILENT`) keeps the data unless `/DELETEDATA=1` is given. Reinstalling picks up a kept data folder where it left off.

## Limitations

The desktop app has every [limitation](limitations.md) of IntelliDocs, and these of its own:

- **Not code-signed.** SmartScreen warns on the installer, and the SHA-256 is the check.
- **Windows only, x64 only.** No macOS or Linux build.
- **One person.** One account per Windows user; there is no sharing between accounts, and no staff management.
- **Updates only when you ask.** Nothing checks on its own. **Check for updates** in Settings finds a newer release, and **Install** on the status page installs it after you confirm, once its signature and checksum pass ([Upgrades and backups](#upgrades-and-backups)).
- **Signing out of Windows ends IntelliDocs abruptly.** The database recovers on the next start (PostgreSQL's own crash recovery), and a document being read is read again, but quitting from the tray first is cleaner.
- **A restore replaces everything.** It can't merge a backup with what is there; the backup it makes first is the way back. Backups and exports aren't encrypted, and the app never deletes a backup: delete old backup folders yourself.
- **Notifications need the installed app.** Windows shows them only for the Start menu shortcut's app id, so a development run logs them instead; a click opens the page through the `intellidocs:` link the installer registers.
- **The models are yours, so they may differ from the evaluated ones.** Ollama can update a model under the same name. The Settings page compares each model's digest with the one the evals measured, and says which differ.
- **Slow on a CPU.** A document takes minutes without a GPU. A question waits for the model too, and goes before the next document's model call ([ADR 0017](adr/0017-questions-on-a-patients-records.md)).
- **The chat has been measured on synthetic records only.** It answers only from the records, with a citation for every value, and met its eval's targets on 67 questions about synthetic patients ([Limitations](limitations.md)).

## Building the installer

The sidebar and browser tab share [favicon.svg](../frontend/public/favicon.svg). After changing it, run `python packaging/windows/make_icon.py` from the repository root with the scripts virtual environment active. Commit the resulting `backend/cmd/desktop/icon.ico` with the SVG. The window, tray, packaged launcher, shortcuts and installer all use that ICO.

The installer is built on Windows by [`packaging/windows/build.ps1`](../packaging/windows/build.ps1) from a checkout. It needs Go, Node.js, Python 3.10 and Inno Setup 6, and downloads the PostgreSQL binaries itself:

```powershell
.\packaging\windows\build.ps1 -Version 2026.12.19.1 -Python <path to python 3.10> -SelfTest
```

It builds the React app; the API (`intellidocs-api.exe`), `intellidocsctl.exe` and the launcher (`intellidocs.exe`); and the AI service, frozen with PyInstaller ([`intellidocs-ai.spec`](../packaging/windows/intellidocs-ai.spec)) from the pinned `scripts/requirements.txt` and [`build-requirements.txt`](../packaging/windows/build-requirements.txt). It adds the PostgreSQL 18 binaries ([`fetch-postgres.ps1`](../packaging/windows/fetch-postgres.ps1): one pinned release from EnterpriseDB, checked against a committed SHA-256), the migrations and role scripts, the synthetic sample documents, and `evaluated-models.json` (the digests the latest end-to-end eval ran on). [`collect_licences.py`](../packaging/windows/collect_licences.py) puts the licence text of every bundled Go, Python and npm package in `licenses\`, listed in `INDEX.txt`, with the texts in [`packaging/windows/licenses/`](../packaging/windows/licenses) that no package carries; PostgreSQL's own go in `pgsql\`. The build stops when a package, or PostgreSQL, has no licence file. It runs the frozen service's import check and, with `-SelfTest`, `intellidocs.exe --selftest`. Then it compiles [`intellidocs.iss`](../packaging/windows/intellidocs.iss) into `dist\windows\IntelliDocs-Setup-<version>.exe` and writes `SHA256SUMS`.

`intellidocs.exe --selftest` starts the database, the AI service (without its document worker) and the API in a temporary data folder, checks that the API answers and that a launch token it mints signs the owner in, stops everything, and deletes the folder. It calls no model and doesn't touch Ollama.

`intellidocs.exe --selftest --upgrade-from <fixture.sql>` does the same, but first loads an upgrade fixture from `db/upgrade-fixtures/`: synthetic data as an earlier release left it, at that release's migration. It then starts as an installed copy would after an update. It must back up the database and apply every later migration (a fixture at the newest migration has none to apply, and no backup is taken), and then the API, signed in with a launch token, must list exactly the fixture's folders, each with its count of documents, and its documents with their status ([development](development.md#changing-the-schema)). `build.ps1 -SelfTest` and the release workflow run it for every fixture, the workflow on the installed build, so a release whose migrations would lose or break an installed copy's data is never published.

The [Release workflow](../.github/workflows/release.yml) runs the build every Saturday at 00:47 UTC (06:17 IST), or by hand (**Actions › Release › Run workflow**). A release is named for its UTC date and a number for the day, `v<year>.<month>.<day>.<n>`: the day's first release is `.1`, then `.2`, `.3` and so on (`v2026.12.1.1`; `v2026.12.1.5` is followed by `v2026.12.1.6`). Nobody names a version: the run has no version box and a pushed tag starts nothing. Every run is a new release, and one is never overwritten. The weekly run builds `main`'s latest commit and skips when that commit already has a release (draft or published) or a `v*` tag, so a quiet week makes no new release. GitHub turns scheduled runs off after 60 days without activity in the repository; **Actions › Release** turns them back on. The workflow also installs the result silently, runs the installed self-test, and uninstalls it, then signs `SHA256SUMS`, checks the signature, and **publishes** a release with the installer, `SHA256SUMS` and `SHA256SUMS.sig`. Installed copies are offered it the next time someone checks for updates. A run that fails any step publishes nothing.

**The release key** is set up once. In `backend/`, run `go run ./cmd/releasekey keygen <a file outside the repository>`. That writes the private key to the file and prints the public key. Put the public key, as the one line that isn't a comment, in [`backend/internal/desktop/update_key.txt`](../backend/internal/desktop/update_key.txt) and commit it. Store the private key's text as the repository secret `INTELLIDOCS_RELEASE_KEY` (**Settings › Secrets and variables › Actions**), and keep the file somewhere safe or delete it. Without the secret, the workflow stops before uploading anything. It also checks the signature against the committed public key. Copies built before the public key was committed can't update from the app: install the next release by hand once. A new key means the same for copies that carry the old one.

The launcher has flags for testing an install. They are never read from the environment: `--data-dir <folder>` and `--app-dir <folder>` move the data and program folders, `--no-browser` writes the addresses to `logs\launcher.log` instead of opening a window, `--open <path>` shows that page of the app (a second start passes it to the running one), `--devtools-port <port>` turns on the window's developer tools and Chromium's remote debugging on that loopback port (never use it on a computer holding real documents: anything on the computer could then read the window), and `--ollama-exe <path|none>` says which Ollama to start (`none`: none). The launcher ignores `WEBVIEW2_*` environment variables.
