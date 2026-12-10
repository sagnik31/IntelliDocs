"""
The AI service's least-privilege role (db/ai_service_role.sql): the
service's own database work succeeds as that role, and what it has no
business with is refused.

The tests log in as a throwaway role built from the same file under
another name, so they never touch an intellidocs_ai role (or its password) that
already exists on this server. They skip when the test connection can't
create roles.
"""

import uuid
from urllib.parse import quote, urlsplit, urlunsplit

import psycopg
import pytest
from psycopg import sql

import document_jobs as jobs
import insights_service as service
import llm
import reset_db
from chat import scope as chat_scope
from db_rows import add_patient
from test_document_jobs import add_document, insight_row, replies_for
from test_service_jobs import add_processed, add_user, summary_row

ROLE = "intellidocs_ai"


def role_sql(name: str) -> str:
    """db/ai_service_role.sql, granting to `name` instead of intellidocs_ai."""
    return reset_db.AI_SERVICE_ROLE_FILE.read_text(encoding="utf-8").replace(ROLE, name)


def _as(url: str, user: str, password: str) -> str:
    parts = urlsplit(url)
    netloc = f"{quote(user)}:{quote(password)}@{parts.hostname}"
    if parts.port:
        netloc += f":{parts.port}"
    return urlunsplit(parts._replace(netloc=netloc))


@pytest.fixture
def role(db, database_url):
    """A role with intellidocs_ai's grants; yields (name, its DATABASE_URL)."""
    name = f"intellidocs_ai_test_{uuid.uuid4().hex[:8]}"
    password = uuid.uuid4().hex
    with db.cursor() as cur:
        cur.execute("SELECT rolsuper OR rolcreaterole FROM pg_roles"
                    " WHERE rolname = current_user")  # fmt: skip
        if not cur.fetchone()[0]:
            pytest.skip("the test connection can't create roles")
        cur.execute(role_sql(name))
        cur.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                sql.Identifier(name), sql.Literal(password)
            )
        )
    try:
        yield name, _as(database_url, name, password)
    finally:
        with db.cursor() as cur:
            cur.execute(f"DROP OWNED BY {name}")
            cur.execute(f"DROP ROLE {name}")


@pytest.fixture
def as_role(role, monkeypatch):
    """The service connects as the role; yields a connection as the role."""
    name, url = role
    monkeypatch.setenv("DATABASE_URL", url)
    with psycopg.connect(url, autocommit=True) as conn:
        yield conn


def test_the_role_file_creates_a_role_that_is_not_privileged(db, role):
    name, _ = role
    with db.cursor() as cur:
        cur.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin"
                    " FROM pg_roles WHERE rolname = %s", (name,))  # fmt: skip
        assert cur.fetchone() == (False, False, False, True)


def test_a_document_job_runs_as_the_role(db, as_role, model_client):
    doc = add_document(db)
    jobs.enqueue(as_role, doc)
    job = jobs.claim_next(as_role, "A")
    replies_for(model_client)

    jobs.process(job, "A")

    status, html, error = insight_row(db, doc)
    assert (status, error) == ("checks_passed", None)
    # The role wrote the run's checkpoints as it went (a refused write fails
    # the job), and deleted them when the run ended.
    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM langgraph.checkpoints")
        assert cur.fetchone()[0] == 0


def test_the_role_adds_an_audit_sample_and_reads_the_review_counts(
    db, as_role, model_client, monkeypatch
):
    monkeypatch.setattr(jobs, "AUDIT_SAMPLE_RATE", 1.0)
    doc = add_document(db)
    jobs.enqueue(as_role, doc)
    job = jobs.claim_next(as_role, "A")
    replies_for(model_client)

    jobs.process(job, "A")

    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM audit_samples WHERE document_id = %s", (doc,))
        assert cur.fetchone() == (1,)
    as_role.execute("SELECT * FROM review_signal_precision").fetchall()
    as_role.execute("SELECT * FROM audit_sample_outcomes").fetchall()


def test_the_role_records_a_decision_and_its_audit_row(db, as_role):
    from observability.decisions import Decision, Evidence, record_decision

    doc = add_document(db)
    decision = Decision(
        document_id=doc,
        kind="route",
        outcome="other",
        decided_by="rule",
        evidence=Evidence(rules=("core.no_rule",)),
    )
    record_decision(as_role, decision)
    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM decisions WHERE document_id = %s", (doc,))
        assert cur.fetchone() == (1,)
        cur.execute("SELECT action FROM audit_events WHERE target_id = %s", (str(doc),))
        assert cur.fetchall() == [("document_routed",)]


def test_the_role_files_into_folders(db, as_role):
    from record import folders

    add_document(db)
    (org,) = db.execute("SELECT id FROM organizations LIMIT 1").fetchone()
    with as_role.transaction():
        unassigned = folders.system_folder(as_role, str(org), "unassigned")
        made, new = folders.create_entity_folder(
            as_role, str(org), "finance", "Acme", "acme"
        )
    assert new
    assert folders.folder_of_key(as_role, str(org), "finance", "acme") == made
    as_role.execute("SELECT * FROM folder_documents").fetchall()
    doc = db.execute(
        "INSERT INTO documents (org_id, original_name, content_type, storage_path)"
        " VALUES (%s, 'a.pdf', 'application/pdf', '/tmp/a.pdf') RETURNING id",
        (org,),
    ).fetchone()[0]
    as_role.execute(
        "UPDATE documents SET domain = 'finance', folder_id = %s, placed = false,"
        " updated_at = now() WHERE id = %s",
        (unassigned, doc),
    )


def test_the_patient_summary_runs_as_the_role(db, as_role, model_client):
    user = add_user(db)
    add_processed(db, user, "d09", "2024-09-06 10:00+05:30")
    model_client.replies[llm.PRIMARY_MODEL] = ["The latest report flags TSH."]

    claim = service.claim_summary(service.folder_owner("medical"), user)
    service.run_summary(service.folder_owner("medical"), user, claim)

    html, status, error = summary_row(db, user)
    assert (status, error) == ("completed", None)


def test_the_chat_reads_its_own_organisations_folders_as_the_role(db, as_role):
    me = add_patient(db, name="Arjun Menon")
    add_patient(db, name="Kabir Sethi")
    gone = add_patient(db, name="Meera Iyer")
    with db.cursor() as cur:
        cur.execute("UPDATE folders SET deleted_at = now() WHERE id = %s", (gone,))
        cur.execute(
            "INSERT INTO organizations (name) VALUES ('Other Hospital') RETURNING id"
        )
        (org,) = cur.fetchone()
        cur.execute(
            "INSERT INTO folders (org_id, kind, domain, name)"
            " VALUES (%s, 'entity', 'medical', 'Rohan Kulkarni')",
            (org,),
        )
    (own_org,) = db.execute(
        "SELECT org_id FROM folders WHERE id = %s", (me,)
    ).fetchone()
    names = {n for _, _, n in chat_scope._org_names(as_role, str(own_org))}
    assert names == {"Arjun Menon", "Kabir Sethi"}


def test_the_checkpoint_setup_runs_as_the_role(as_role, role):
    from pipeline import checkpoints

    checkpoints.setup(role[1])


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT password_hash FROM staff_users",
        "SELECT email FROM staff_users",
        "SELECT * FROM sessions",
        "SELECT * FROM one_time_tokens",
        "SELECT * FROM audit_events",
        "SELECT * FROM organizations",
        "UPDATE staff_users SET full_name = 'x'",
        "UPDATE documents SET deleted_at = now()",
        "UPDATE documents SET storage_path = '/elsewhere'",
        "INSERT INTO documents (org_id, original_name, content_type, storage_path)"
        " SELECT org_id, 'a', 'b', 'c' FROM folders LIMIT 1",
        "DELETE FROM documents",
        "DELETE FROM pipeline_runs",
        "TRUNCATE jobs",
        "DROP TABLE jobs",
        "ALTER TABLE insights ADD COLUMN x int",
        "CREATE TABLE public.extra (id int)",
        "SELECT * FROM record_reviews",
        "SELECT * FROM audit_samples",
        "UPDATE audit_samples SET completed_at = now()",
        "DELETE FROM audit_samples",
        "INSERT INTO chat_conversations (folder_id, org_id)"
        " SELECT id, org_id FROM folders LIMIT 1",
        "UPDATE chat_conversations SET deleted_at = now()",
        "INSERT INTO chat_turns (conversation_id, seq, question)"
        " SELECT id, 1, 'x' FROM chat_conversations LIMIT 1",
        "UPDATE chat_turns SET question = 'x'",
        "UPDATE chat_turns SET delivered_at = now()",
        "DELETE FROM chat_turns",
        "DELETE FROM chat_model_calls",
        "UPDATE decisions SET outcome = 'mixed'",
        "DELETE FROM decisions",
        "UPDATE folders SET name = 'x'",
        "DELETE FROM folders",
        "UPDATE folder_names SET folder_id = folder_id",
        "DELETE FROM folder_names",
        "INSERT INTO folder_documents (folder_id, document_id)"
        " SELECT gen_random_uuid(), id FROM documents LIMIT 1",
        "UPDATE documents SET hint_folder_id = NULL",
        "UPDATE documents SET org_id = org_id",
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
    ],
)
def test_what_the_service_has_no_business_with_is_refused(db, as_role, statement):
    add_document(db)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role.execute(statement)


def test_a_reset_grants_the_role_again(db, database_url, role, monkeypatch, tmp_path):
    name, url = role
    role_file = tmp_path / "role.sql"
    role_file.write_text(role_sql(name), encoding="utf-8")
    monkeypatch.setattr(reset_db, "AI_SERVICE_ROLE_FILE", role_file)
    monkeypatch.setattr(reset_db, "AI_SERVICE_ROLE", name)

    assert name in reset_db.reset_database(database_url)

    with psycopg.connect(url, autocommit=True) as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone() == (0,)


def test_a_reset_without_the_roles_grants_nothing(database_url, monkeypatch):
    monkeypatch.setattr(reset_db, "AI_SERVICE_ROLE", "intellidocs_no_such_role")
    monkeypatch.setattr(reset_db, "API_ROLE", "intellidocs_no_such_api_role")

    assert reset_db.reset_database(database_url) == []


def test_a_reset_grants_the_api_role_again(db, database_url, monkeypatch, tmp_path):
    name = f"intellidocs_api_test_{uuid.uuid4().hex[:8]}"
    role_file = tmp_path / "api_role.sql"
    role_file.write_text(
        reset_db.API_ROLE_FILE.read_text(encoding="utf-8").replace(
            "intellidocs_api", name
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(reset_db, "API_ROLE_FILE", role_file)
    monkeypatch.setattr(reset_db, "API_ROLE", name)
    with db.cursor() as cur:
        cur.execute("SELECT rolsuper OR rolcreaterole FROM pg_roles"
                    " WHERE rolname = current_user")  # fmt: skip
        if not cur.fetchone()[0]:
            pytest.skip("the test connection can't create roles")
        cur.execute(role_file.read_text(encoding="utf-8"))
    try:
        assert name in reset_db.reset_database(database_url)
        with db.cursor() as cur:
            cur.execute(
                "SELECT has_table_privilege(%s, 'audit_events', 'INSERT'),"
                " has_table_privilege(%s, 'audit_events', 'DELETE')",
                (name, name),
            )
            assert cur.fetchone() == (True, False)
    finally:
        with db.cursor() as cur:
            cur.execute(f"DROP OWNED BY {name}")
            cur.execute(f"DROP ROLE {name}")


def test_a_killed_run_s_leftover_role_is_dropped_at_the_next_start(db):
    import conftest

    name = f"intellidocs_ai_test_{uuid.uuid4().hex[:8]}"
    with db.cursor() as cur:
        cur.execute("SELECT rolsuper OR rolcreaterole FROM pg_roles"
                    " WHERE rolname = current_user")  # fmt: skip
        if not cur.fetchone()[0]:
            pytest.skip("the test connection can't create roles")
        cur.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(name)))
        conftest._drop_leftover_roles(db)
        cur.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (name,))
        assert cur.fetchone() == (0,)
        # A role of another name is never touched.
        assert not conftest.LEFTOVER_ROLE.match("intellidocs_ai")
        assert not conftest.LEFTOVER_ROLE.match("intellidocs_ai_test_x")
        # Nor are the Go tests' roles, which may be in use by a run beside this.
        assert not conftest.LEFTOVER_ROLE.match("intellidocs_api_test_0123456789ab")
