# 0016. Updates from the app: on request, from the published GitHub release, signed, backed up first

- **Status:** Accepted, 2026-12-01, by the owner. Built 2026-12-01. Amended 2026-12-05: the installer is checked again just before it starts. No real update has been installed this way yet: the first signed release is needed, and the signing key is the owner's to create. Amended 2026-12-01 by the owner: a release that passed every check in the workflow is published by the workflow, not by hand ([0014](0014-desktop-release.md)).

## Context

The desktop app ([0014](0014-desktop-release.md)) is installed once, from an installer on the project's GitHub releases. A new release means finding the page again, downloading the new installer and running it by hand; the installer keeps the data folder, and the launcher upgrades the database on its next start. The person should get new releases from inside the app instead.

The app holds patient records and otherwise never goes online on its own: the models are local and nothing is sent anywhere ([0005](0005-local-models-with-fallback.md), [0008](0008-patient-data-protection.md)). Whatever it downloads and runs, it runs as the person, with the database's superuser password in reach. The installer isn't code-signed, so Windows can't say who made it.

## Decision

- **Only when asked.** Settings has **Check for updates**, which opens the launcher's status page and checks there; the status page has the same button. The app contacts GitHub at no other time: no check at start, no schedule. The request carries no patient data, no account and no identifier of this copy beyond what any web request carries.
- **From the latest published release of the project's repository.** The launcher reads the latest published release (drafts and pre-releases are never offered) from GitHub's API and offers it only when its version is newer than this copy's. A development build never updates itself.
- **Signed checksums, checked before anything runs.** The release workflow signs `SHA256SUMS` with an Ed25519 key held as a repository secret and uploads `SHA256SUMS.sig` beside it; the workflow fails rather than publish an unsigned release. The launcher carries the public key, checks the signature over the file it downloaded, takes the installer's SHA-256 from it, and checks the installer it downloaded against that. A release without a signature, with a signature that doesn't verify, or with an installer that doesn't match is refused and nothing is run. A build without a public key doesn't offer updates at all.
- **Backed up, then installed, then started again.** **Install** asks first. The launcher downloads and checks the installer into the data folder, makes a backup (as the status page's Back up now does, marked as made before an update), stops everything, and starts the installer silently. The installer waits for the launcher to be gone, replaces the program, and starts IntelliDocs again, which upgrades the database as any start does. The data folder is never touched by the installer.
- **Checked again just before it starts (2026-12-05).** The backup and the stop can take minutes after the first check, and the installer is handed over by its path, so the launcher checks it against the signed checksum once more just before starting it, and doesn't start one that changed. What is left is the moment between that check and the start. It crosses no privilege boundary: the installer runs as the person, without elevation (`PrivilegesRequired=lowest`), and the data folder and the program folder, both under `%LOCALAPPDATA%`, are writable only by the person, Administrators and SYSTEM, so anything that could swap the installer could already replace `intellidocs.exe` itself.
- **The workflow publishes (2026-12-01).** A release reaches the app once the workflow has built it, installed it and run its self-test, signed it and checked the signature, and then published it ([0014](0014-desktop-release.md)). Until then a person published each draft by hand; the drafts went unpublished and no copy was offered anything. The check still only happens when the person asks, and **Install** still asks first.

## Alternatives rejected

- **Checking at every start, or on a schedule.** The app would go online without being asked, and tell GitHub when it runs. Only on request, as the owner chose.
- **The checksum file alone.** It comes from the same release as the installer, so anyone who could replace one could replace the other. It only catches a damaged download.
- **An Authenticode certificate.** It costs money every year and doesn't tie the installer to this project's key any better for the launcher's check; SmartScreen's warning on a first install stays.
- **A manifest at an address the project hosts.** A second thing to publish and keep in step with the releases, for no gain over the release itself.
- **Handing the person the setup wizard.** More clicks, and nothing backs up first or brings the app back.

## Consequences

- The owner creates the signing key once (`go run ./cmd/releasekey keygen` in `backend/`), keeps the private key as the repository secret `INTELLIDOCS_RELEASE_KEY`, and commits the public key in `backend/internal/desktop/update_key.txt`. Losing the private key means a new key, and copies with the old public key can't update from the app: they install the next release by hand once.
- An update can't be undone from the app. The backup made first holds the data, and an older installer can still be run by hand; a database already upgraded by a newer release is refused by an older one, as a restore of a newer backup is.
- The app's only outward request is this check and its download, to `api.github.com` and GitHub's download host, through the system's proxy settings.

## What would change it

- Several people relying on the app without the owner at hand: a check at start, opt-in, would let them hear of a fix.
- Code signing becoming cheap or required by Windows: the installer would be signed as well.
- The project leaving GitHub: the launcher would read another address, signed the same way.
