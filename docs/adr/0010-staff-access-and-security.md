# 0010. Accounts are issued, sessions live on the server, and every query is scoped to its organisation

Accepted 2026-11-08.

## Context

The first version logged in with a phone number and a code nothing checked, kept a long-lived token where any script could read it, and left each query to filter by user. The app runs locally with no paid services, so there is no text message, email or hosted identity provider to lean on.

## Decision

1. **An admin creates each account.** There is no sign-up. The person gets a single-use link and sets their own password, so the admin never knows it.
2. **Sessions are rows in the database.** The browser holds a random value in a cookie no script can read. Disabling an account or changing its password ends its sessions at once.
3. **Handlers ask for a permission, never a role.** One pure function answers, tested over every role and permission.
4. **The organisation is checked in the SQL of every query.** Another organisation's record answers "not found", so ids can't be probed.
5. **Reviewers see documents; admins don't.** Admins manage accounts and read runs, metrics and the audit log, with no document content.
6. **Every read and change of case data is audited** in an append-only table that holds ids, never content. A read whose audit row can't be written is refused.
7. **The browser never calls the AI service.** Only the Go API does, after its checks, with a shared secret. A request that changes something needs a header another site can't send.

## Alternatives rejected

- **Phone codes, a hosted identity provider, or a second factor.** Each needs a paid or outside service.
- **JWTs.** Readable by script or hard to revoke. With one API and a database, a stateless token buys nothing.
- **A CSRF token.** More state, for protection the header and the cookie's settings already give.
- **A policy engine.** A short list of permissions doesn't need one.
- **Organisation checks in handlers.** One forgotten check would leak another organisation's records.
- **Only the uploader may delete a document.** Someone off shift would leave a misfiled document in place. The audit row names who deleted it.
- **Application logs as the audit trail.** Logs can be changed.

## Consequences

- When the audit log fails, access stops rather than going unrecorded.
- Setup links are handed over in person, since there is no email.
- Every reviewer of an organisation sees all its folders.
- The desktop app keeps all of this behind a single local user ([0014](0014-desktop-release.md)).
- **Revisit when** an organisation deploys it: its own identity provider, a second factor, and limits by department.

More: [accounts and login](../how-it-works.md#accounts-and-login), [threat model](../data-and-threats.md), [routes](../api.md).
