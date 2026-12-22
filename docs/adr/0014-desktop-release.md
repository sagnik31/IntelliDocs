# 0014. The product is a Windows app that runs the whole system on one person's computer

Accepted 2026-11-29.

## Context

The people this is for already run Ollama on Windows, and their documents must stay on their machine. Running from source means a database, three services and several settings. An installed copy also holds data that a new release can't throw away. And an app on `localhost` can be reached by other programs and by hostile websites, so "one user" can't mean "no login".

## Decision

1. **One installer, everything bundled.** A launcher runs a private PostgreSQL, the AI service and the API, all on the loopback address, with no admin rights. The only thing to install first is Ollama.
2. **A window of its own.** The app opens in WebView2 with its own browser profile, and keeps working from the tray.
3. **One local user, signed in by a single-use token** from the launcher. Sessions, permissions and the audit log work as on a server.
4. **Only the evaluated models, on this machine.** The app refuses to start with any other.
5. **The database upgrades forward only.** Numbered migrations are never edited once released. A backup is made first, and a test compares the migrated schema with `schema.sql`.
6. **Updates only when asked.** The app contacts GitHub only when the person clicks. It runs an installer only after checking its signed checksum and making a backup.
7. **CI builds, tests, signs and publishes each release.** No one publishes by hand.

## Alternatives rejected

- **Electron or Tauri.** A second runtime to ship and update, for a window Windows already has.
- **The default browser.** The session would share a profile with every site and extension.
- **Docker, or the person's own PostgreSQL or Python.** Docker needs admin rights, and the others would clash with the app's versions.
- **Bundling Ollama or the models.** Gigabytes in the installer, when these users already have Ollama set up their way.
- **Dropping the server build.** It costs little to keep, and development and CI run on it.
- **No login on `localhost`.** Any local program could read the documents.
- **A migration tool.** A new dependency for what one small Go file does.
- **Checking for updates at every start.** The app would go online without being asked.
- **A checksum without a signature.** Whoever replaced the installer could replace the checksum.
- **A paid code-signing certificate.** A yearly cost that adds nothing to the app's own check.

## Consequences

- Every schema change ships as two matching parts in one commit.
- Windows SmartScreen warns once on the first install.
- Losing the signing key means one release installed by hand.
- An update can't be undone from the app, but its backup keeps the data.
- **Revisit when** macOS or Linux is needed, or several people share one install.

More: [the desktop app](../desktop.md), [changing the schema](../development.md#changing-the-schema).
