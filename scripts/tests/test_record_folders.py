"""The folders filing reads and writes (record/folders.py)."""

import threading

import psycopg
import pytest

from record import folders

pytestmark = pytest.mark.db


def an_org(db) -> str:
    return str(
        db.execute(
            "INSERT INTO organizations (name) VALUES ('Test Hospital')"
            " ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id"
        ).fetchone()[0]
    )


def test_a_display_name_follows_the_schema_s_rule():
    assert folders.display_name("  Asha   Rao \n") == "Asha Rao"
    assert len(folders.display_name("x" * 300)) == 200
    assert folders.display_name("   ") == ""


def test_a_system_folder_is_made_once(db):
    org = an_org(db)
    first = folders.system_folder(db, org, "unassigned")
    assert folders.system_folder(db, org, "unassigned") == first
    other = folders.system_folder(db, org, "other")
    assert other != first
    rows = db.execute(
        "SELECT system_key, name, kind FROM folders WHERE org_id = %s ORDER BY 1",
        (org,),
    ).fetchall()
    assert rows == [
        ("other", "Other documents", "system"),
        ("unassigned", "Unassigned", "system"),
    ]
    with pytest.raises(ValueError):
        folders.system_folder(db, org, "custom")


def test_an_entity_folder_is_found_by_its_key_in_its_domain(db):
    org = an_org(db)
    folder, made = folders.create_entity_folder(
        db, org, "medical", "  Asha  Rao ", "asha rao"
    )
    assert made
    assert folders.folder_of_key(db, org, "medical", "asha rao") == folder
    assert folders.folder_of_key(db, org, "finance", "asha rao") is None
    again, made = folders.create_entity_folder(
        db, org, "medical", "ASHA RAO", "asha rao"
    )
    assert (again, made) == (folder, False)
    name, kind, domain = db.execute(
        "SELECT name, kind, domain FROM folders WHERE id = %s", (folder,)
    ).fetchone()
    assert (name, kind, domain) == ("Asha Rao", "entity", "medical")
    # A deleted folder files nothing.
    db.execute("UPDATE folders SET deleted_at = now() WHERE id = %s", (folder,))
    assert folders.folder_of_key(db, org, "medical", "asha rao") is None


def test_two_runs_filing_the_same_new_key_make_one_folder(db, database_url):
    org = an_org(db)
    first = psycopg.connect(database_url)
    second = psycopg.connect(database_url)
    try:
        # The first run makes the folder and holds its transaction open.
        made_first, _ = folders.create_entity_folder(
            first, org, "finance", "Acme Traders", "acme traders"
        )
        result = {}

        def other_run():
            result["got"] = folders.create_entity_folder(
                second, org, "finance", "ACME TRADERS", "acme traders"
            )
            second.commit()

        t = threading.Thread(target=other_run)
        t.start()
        t.join(timeout=1.0)
        assert t.is_alive(), "the second run should wait on the first's key"
        first.commit()
        t.join(timeout=10)
        assert result["got"] == (made_first, False)
        count = db.execute(
            "SELECT count(*) FROM folders WHERE org_id = %s AND kind = 'entity'",
            (org,),
        ).fetchone()[0]
        assert count == 1
    finally:
        first.close()
        second.close()
