"""
The folders filing reads and writes in the AI service: the folder that
holds a filing key, an organisation's system folders (Unassigned and Other
documents) and a new entity folder named as printed. The API changes
folders a person acts on; filing only adds. A folder's name and its keys are
case data: they never reach a log, a span or the decision trail. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

Every function takes an open psycopg connection and runs inside the
caller's transaction, so a run's filing commits with its record, under its
claim.
"""

from __future__ import annotations

SYSTEM_NAMES = {"unassigned": "Unassigned", "other": "Other documents"}
MAX_NAME = 200


def display_name(name: str) -> str:
    """A printed name as a folder shows it: spaces collapsed, at most 200
    characters, trimmed (the schema's rule for folder names)."""
    return " ".join(str(name).split())[:MAX_NAME].strip()


def folder_of_key(conn, org_id: str, domain: str, key: str) -> str | None:
    """The live folder of the organisation that files `key` in `domain`."""
    row = conn.execute(
        "SELECT n.folder_id FROM folder_names n JOIN folders f ON f.id = n.folder_id"
        " WHERE n.org_id = %s AND n.domain = %s AND n.key = %s"
        " AND f.deleted_at IS NULL",
        (org_id, domain, key),
    ).fetchone()
    return str(row[0]) if row else None


def system_folder(conn, org_id: str, key: str) -> str:
    """The organisation's system folder `key` (unassigned, other), made the
    first time it is needed. Two runs making it at once make one."""
    if key not in SYSTEM_NAMES:
        raise ValueError(f"not a system folder: {key!r}")
    conn.execute(
        "INSERT INTO folders (org_id, kind, system_key, name)"
        " VALUES (%s, 'system', %s, %s)"
        " ON CONFLICT (org_id, system_key) WHERE system_key IS NOT NULL DO NOTHING",
        (org_id, key, SYSTEM_NAMES[key]),
    )
    row = conn.execute(
        "SELECT id FROM folders WHERE org_id = %s AND system_key = %s",
        (org_id, key),
    ).fetchone()
    return str(row[0])


class _KeyTaken(Exception):
    pass


def create_entity_folder(
    conn, org_id: str, domain: str, name: str, key: str
) -> tuple[str, bool]:
    """
    The entity folder that files `key` in `domain`: an existing one, or a
    new one named `name` (as printed) with `key` as its first filing name.
    Returns its id and whether it was made here. Two runs filing the same
    new key at once make one folder: the second waits on the first's key,
    undoes its own folder and returns the first's.
    """
    existing = folder_of_key(conn, org_id, domain, key)
    if existing is not None:
        return existing, False
    shown = display_name(name) or key[:MAX_NAME]
    try:
        with conn.transaction():
            (folder_id,) = conn.execute(
                "INSERT INTO folders (org_id, kind, domain, name)"
                " VALUES (%s, 'entity', %s, %s) RETURNING id",
                (org_id, domain, shown),
            ).fetchone()
            added = conn.execute(
                "INSERT INTO folder_names (folder_id, org_id, domain, key, name)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING key",
                (folder_id, org_id, domain, key, shown),
            ).fetchone()
            if added is None:
                raise _KeyTaken
    except _KeyTaken:
        holder = folder_of_key(conn, org_id, domain, key)
        if holder is None:
            # Only a deleted folder holds it: deleting a folder takes its
            # names with it, so this is a broken row, not a race.
            raise RuntimeError("a filing key is held by a deleted folder") from None
        return holder, False
    return str(folder_id), True
