# 0008. Case data is protected where it must live, masked where it leaves, and removed with its document

Accepted 2026-11-07.

## Context

The app exists to show names, values and amounts, so its main tables hold them on purpose. But early versions also left them in places with no business holding them: error messages, telemetry rows, and checkpoints that outlived a deleted document. Services also fell back to a superuser database account when a setting was missing.

## Decision

1. **The repository holds synthetic documents only.** Development, tests and evals never use a real one.
2. **Every column and log field has a data class,** clinical, personal, secret, telemetry or safe. A test fails when one has none, and only the last two may be logged.
3. **Protect the stores, mask the telemetry.** Tables that need case data are guarded by access rules, not redacted. Findings, errors and logs are masked where they are written.
4. **Data goes with its document.** Checkpoints are deleted in the transaction that ends their run. A step doesn't copy content another table already keeps.
5. **Deleting in the app hides; a purge at the database erases.** A hidden document leaves every list, page, tool and answer at once, while what was uploaded and who deleted it stay accountable.
6. **An export leaves the app's protection.** The app says so before saving, and audits it with counts only.
7. **Fail closed, with least privilege.** A missing database or token setting stops a service from starting. Each service has its own database role, with only the rights it uses.

## Alternatives rejected

- **Redacting before the database.** Showing this data is the point of the app.
- **A model that finds names in free text.** Weak on Indian names, and the run already knows the names that matter.
- **Cleaning up checkpoints on a schedule.** Content would outlive its document until the next pass.
- **Hard deletion from the app.** A mistaken delete couldn't be undone, and the audit trail would point at nothing.
- **Documented defaults, or one shared database role.** The first fails open. The second gives a service rights it never needs.
- **Refusing a duplicate upload.** A second copy can be deliberate, so it is flagged and the person decides.
- **Exporting deleted documents.** They were deleted so that they would stop appearing.

## Consequences

- Telemetry can be shared without exposing anyone. A test runs the medical dataset and finds no patient's name, ID or date of birth in any log line.
- Deleting in the app frees no disk space.
- A name the run never saw, written in free text, isn't masked.
- A new column needs a data class, and a new query needs a grant.
- **Revisit when** the app is shared by an organisation holding real records, which would bring encryption at rest and a purge from the app.

More: [where document data goes](../data-and-threats.md), [database roles](../setup.md#database-roles).
