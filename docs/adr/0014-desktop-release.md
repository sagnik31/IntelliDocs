# 0014. A Windows desktop release: the whole stack on the user's machine, one local user, real schema migrations

- **Status:** Accepted, 2026-11-29, by the owner. This decision ends the "no migrations" rule of [0008](0008-patient-data-protection.md): the database schema now changes through numbered migration files, and `db/schema.sql` stays the full current schema beside them. Being built.

## Context

Med-Sum runs from a checkout: Postgres set up by hand, two `.env.local` files, a Go API, a Python service, a Vite dev server and Ollama, each started on its own ([setup](../setup.md)). That is fine for development and no use to someone who wants to try it on their own documents. The people it is meant for already run Ollama on Windows, and documents must never leave their machine ([0005](0005-local-models-with-fallback.md)).

A desktop install also changes two things the repository took for granted. Its database holds the user's data, so a new release can't drop and reload the schema the way a development reset does. And a web app on `localhost` is reachable by any local process, another Windows user, or a website through DNS rebinding, so "one user, no login prompt" can't mean "no authentication".

## Decision

- **Package the current medical app as it is**, for Windows only, for people who already run Ollama. Nothing in the launcher, the packaging or the release depends on the domain.
- **One per-user installer, built with Inno Setup**, needing no admin rights. The program goes in `%LOCALAPPDATA%\Programs\Med-Sum\`, the data in `%LOCALAPPDATA%\Med-Sum\` (the database, uploads, logs, backups and the generated secrets). It adds a Start menu entry and opens the default browser; there is no Tauri or Electron shell. A reinstall or upgrade leaves the data folder alone, and the uninstaller keeps it unless the user asks to delete it.
- **Everything runs on the user's machine, from bundled parts.** A launcher (`medsum.exe`) starts a bundled PostgreSQL 18 (one 18.x minor pinned per release, its archive checked against a committed SHA-256), the AI service frozen with Python 3.10 from the pinned `requirements.txt`, and the Go API, each bound to `127.0.0.1`. It never uses, needs or clashes with a Postgres, a Python or environment variables already on the machine: each child starts from an absolute path with a clean environment, and the bundled Postgres has its own port and data folder.
- **Only the two evaluated models, on the user's own Ollama.** `qwen3.5:4b` and `gemma4:e2b`, the ADR 0005 allow-list unchanged. Desktop mode always runs both on local Ollama: the launcher sets the providers itself, never declares the deployment synthetic, and the AI service refuses to start in desktop mode with any other provider, whatever the environment says. Ollama is used as it is set up; if it is installed but not running the launcher starts it; a missing model is pulled only when the user clicks. Ollama is never installed by the app. The evaluated model digests ship with the release, and a local digest that differs is shown as "not the evaluated build", never blocked.
- **A single local user, signed in by a launch token.** First run creates one organisation and one owner account holding both roles (`clinician` and `admin`), with a random password nobody sees. In desktop mode (`MEDSUM_MODE=desktop`) password login and setup links are off; the launcher gets a single-use launch token that expires within a minute and opens the browser with it in the URL fragment, and the page exchanges it for the normal session cookie. Sessions, their idle timeout, the CSRF checks and the audit log work as they do now ([0010](0010-staff-access-and-security.md)). The API answers only requests whose `Host` is its own loopback address and port, and allows only that origin.
- **It works out of the box.** Install, open, and it works, with the user's Ollama as the only prerequisite: no `.env` file, `psql`, `medsumctl`, pip or npm. Every failure (Ollama missing, a model missing, a port or the data folder unusable, a migration refused) shows a page that says what to do, or a tray message if the API never started.
- **Real schema migrations.** Schema changes ship as numbered, forward-only files in `db/migrations/` (`NNNN_<name>.sql`), never edited once released. `0001_baseline.sql` is `db/schema.sql` as of the first release. `db/schema.sql` stays the full current schema, which fresh development and test databases load. A `schema_migrations` table records each applied file's version, name and SHA-256. `medsumctl migrate` applies each pending file in its own transaction and then re-runs the two role scripts, so new tables get their grants. It refuses to change anything when an applied file's hash differs from the shipped one, or when the database is newer than the app (no downgrades). A test applies every migration to one database and loads `schema.sql` into another and compares their catalogs, so the two paths can't drift. Before migrating, the launcher writes a `pg_dump` backup and keeps the last three.
- **Releases are built in CI**, on a `v*` tag, by hand or once a week, on Windows, and uploaded with their SHA-256 sums to a draft GitHub release that the owner publishes. A self-test of the installed build runs in the same job. The installer is unsigned.

## Chosen during implementation

These details were chosen while building the decision above. They are not the owner's decisions and can change without amending it.

- **The browser is opened at `http://127.0.0.1:<port>/`**, not `localhost`. `localhost` may resolve to `::1` first, where another program could listen on the same port; the loopback address has one meaning. Both Chromium and Firefox treat `127.0.0.1` as a secure context, so the session cookie stays `Secure`.
- **The launch token is minted by the API itself**, on an internal route that exists only in desktop mode and takes the internal token, and kept in the API's memory as a hash. It is not stored in the database, so it needs no table and dies with the API.
- **Ports.** Preferred fixed ports outside the usual development ones (Postgres `54329`, AI service `59000`, API `58080`); when one is taken the launcher picks a free one and keeps the choice in the data folder.
- **The fix pages and model downloads are the launcher's own status page**, on a loopback port of its own, so they show even when the API never started. Only the browser the launcher opens holds its cookie (a random key per run, `SameSite=Strict`), its buttons also need the CSRF header, it checks `Host`, and it runs only its own script.
- **Folders.** The program installs per user to `%LOCALAPPDATA%\Programs\Med-Sum` and the data lives in `%LOCALAPPDATA%\Med-Sum`. The installer never writes the data folder, and the uninstaller deletes it only when asked (a silent uninstall needs `/DELETEDATA=1`). The launcher holds a mutex the installer waits on, so the program is never replaced while it runs.
- **The bundled PostgreSQL** is one pinned 18.x from EnterpriseDB's binaries, checked against a committed SHA-256, keeping only `bin`, `lib` and `share`. The cluster uses the built-in `C.UTF-8` locale, so it sorts the same on every Windows language.
- **Versions are dates**, `v<year>.<month>.<day>` in UTC without leading zeros, so each is still a valid semantic version, with `.2`, `.3`... for another release on a day that already has a published one. The weekly build runs on Saturdays at 00:30 UTC (06:00 IST) and skips a commit that already has a release or tag, so it makes a draft only when `main` has moved. A dated name says how old a build is at a glance, which a hand-picked number doesn't, and nothing outside the project depends on the numbering.
- **The installer ships the synthetic dataset's documents** as samples to try, reachable from the tray.

## Alternatives rejected

- **Tauri or Electron.** A second UI runtime to build and update, for a window the default browser already gives.
- **Docker or WSL.** Neither is on a typical Windows machine, and both need admin rights to install.
- **Using a system Postgres or Python when present.** Their versions, settings and passwords are the user's, and a clash would be the app's fault. Bundling costs size, not setup.
- **No login at all on `localhost`.** Any local process or a rebinding website could read patient data.
- **Moving the old database aside on upgrade, or dropping it.** The user's patients, documents and reviews would be gone or stranded.
- **A migration tool (golang-migrate, Atlas, Alembic).** A new dependency for a runner of a few dozen lines, and one more format to read; the catalog test is what keeps the two schema paths honest.
- **Installing Ollama or bundling the models.** Gigabytes in the installer, and the user's Ollama is already set up the way they want.

## Consequences

- The development workflow changes: a schema change edits `db/schema.sql` **and** adds a migration in the same commit, and the catalog test fails when one is missing. `python -m reset_db --yes` still loads `schema.sql` for development.
- The desktop build holds the user's own documents on their own machine. The repository's rule of synthetic data only is unchanged; the first-run notice says the app is a research demo, not a medical device, that every document needs a human sign-off, and to try it with the synthetic samples.
- Model tags can move, and Ollama can't pin a digest, so a user may run a model build the evals never saw. The app says so and doesn't block it ([limitations](../limitations.md)).
- No auto-update, code signing, encryption at rest (the docs point to BitLocker), macOS or Linux, other models or several users in v1. The installer is unsigned, so Windows SmartScreen asks once.
- A hard kill of the launcher is already safe: job leases are taken over on the next start and orphaned uploads are listed by the existing check.

## What would change it

Users without Ollama, which would mean bundling a runtime; several people on one install, which would bring back password login; a need for macOS or Linux; a migration that can't be written as SQL alone.
