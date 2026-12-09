"""
Shared fixtures for the AI service tests.

- No test reaches Ollama: every test gets a fake model client, which fails
  the test on any call it was not told to expect.
- Tests marked `db` run against a throwaway database (intellidocs_test_py),
  created from db/schema.sql at the start of the session and dropped at
  the end. The development database (intellidocs) is never touched.
"""

import io
import re
import logging
import os
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
import pytest

import llm
from pipeline import route
import model_health
import reset_db
from observability import JsonFormatter
from pipeline import checkpoints

TEST_DB_NAME = "intellidocs_test_py"
# Any database on the server will do; it is only used to create and drop the test one.
ADMIN_URL = os.environ.get(
    "INTELLIDOCS_TEST_ADMIN_URL",
    "postgres://postgres:postgres@localhost:5432/postgres",
)


# -------------------------------------------------------------------
# Model client
# -------------------------------------------------------------------
class FakeModelClient:
    """
    Stands in for ollama.Client.

    `replies[model]` is a list consumed in order. Each reply is the reply
    text (finishes normally), a (text, done_reason) pair, a (text,
    done_reason, fields) triple whose fields (token counts, durations) go
    on the final chunk, a ToolReply (tool calls, sent on the last chunk as
    Ollama does), or an exception to raise. Every call is recorded in
    `calls`, with its `tools` when it offered any. `list()` answers from `digests` (model -> digest), or raises
    `list_error` if it is set.

    `embeddings` answers embedding requests (llm.embed) in order: each is a
    function of the texts giving their vectors, or an exception to raise.
    Each request's texts are recorded in `embed_calls`; one nobody expected
    fails the test.
    """

    def __init__(self):
        self.replies: dict[str, list] = {}
        self.calls: list[dict] = []
        self.embeddings: list = []
        self.embed_calls: list[list[str]] = []
        self.digests: dict[str, str] = {}
        self.list_error: BaseException | None = None
        self.list_calls = 0

    def list(self):
        self.list_calls += 1
        if self.list_error is not None:
            raise self.list_error
        models = [SimpleNamespace(model=m, digest=d) for m, d in self.digests.items()]
        return SimpleNamespace(models=models)

    def chat(self, *, model, messages, stream, think, options, format=None, **kw):
        call = {
            "model": model,
            "messages": list(messages),  # as sent, not as later appended to
            "stream": stream,
            "think": think,
            "options": options,
            "format": format,
        }
        if kw.keys() - {"tools"}:
            raise AssertionError(f"unexpected chat arguments {sorted(kw)}")
        if "tools" in kw:
            call["tools"] = kw["tools"]
        self.calls.append(call)
        queue = self.replies.get(model)
        if not queue:
            raise AssertionError(f"unexpected call to model {model!r}")
        reply = queue.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, ToolReply):
            return _stream_chunks(
                reply.text, reply.done_reason, reply.fields, reply.tool_calls
            )
        if not isinstance(reply, tuple):
            reply = (reply, "stop")
        text, done_reason, *fields = reply
        return _stream_chunks(text, done_reason, fields[0] if fields else {})

    def embed(self, *, model, input, truncate=True, **kw):
        self.embed_calls.append(list(input))
        if not self.embeddings:
            raise AssertionError(f"unexpected embedding request to {model!r}")
        answer = self.embeddings.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return SimpleNamespace(
            embeddings=answer(list(input)),
            total_duration=1_000_000,
            load_duration=0,
            prompt_eval_count=sum(len(t) // 4 for t in input),
        )


class ToolReply:
    """
    A fake reply with tool calls: `calls` are (name, arguments) pairs, the
    arguments as the model would send them (a dict, or anything else to
    test a malformed call).
    """

    def __init__(self, *calls, text="", done_reason="stop", fields=None):
        self.tool_calls = [
            SimpleNamespace(function=SimpleNamespace(name=n, arguments=a))
            for n, a in calls
        ]
        self.text = text
        self.done_reason = done_reason
        self.fields = fields or {}


def _stream_chunks(text: str, done_reason: str, fields: dict, tool_calls=None):
    """Yield `text` a few characters at a time, like a streamed reply."""
    pieces = [text[i : i + 5] for i in range(0, len(text), 5)] or [""]
    for piece in pieces[:-1]:
        yield SimpleNamespace(
            message=SimpleNamespace(content=piece, tool_calls=None),
            done=False,
            done_reason=None,
        )
    yield SimpleNamespace(
        message=SimpleNamespace(content=pieces[-1], tool_calls=tool_calls),
        done=True,
        done_reason=done_reason,
        **fields,
    )


@pytest.fixture(autouse=True)
def no_job_worker(monkeypatch):
    """The service starts no job worker in tests; job tests run one themselves."""
    monkeypatch.setenv("INTELLIDOCS_WORKER", "0")


@pytest.fixture(autouse=True)
def fresh_model_health():
    """Every test starts with every model's circuit breaker closed."""
    model_health.reset()
    yield
    model_health.reset()


@pytest.fixture(autouse=True)
def eval_progress_dir(tmp_path, monkeypatch):
    """Eval runs keep their progress under the test's own directory."""
    from evals import progress

    monkeypatch.setattr(progress, "RESULTS_DIR", tmp_path / "progress-results")


@pytest.fixture(autouse=True)
def model_client(monkeypatch) -> FakeModelClient:
    fake = FakeModelClient()
    monkeypatch.setattr(llm, "_client", fake)
    monkeypatch.setattr(llm, "_digests", {})
    # The router's example vectors are kept per process: none carry over.
    monkeypatch.setattr(route, "_VECTORS", {})
    return fake


# -------------------------------------------------------------------
# Logs
# -------------------------------------------------------------------
@pytest.fixture
def json_log():
    """Everything logged during the test, formatted as the service will."""
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield out
    root.removeHandler(handler)
    root.setLevel(old_level)


@pytest.fixture
def root_logger():
    """Put the root logger back as it was after configure_logging."""
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield root
    for handler in list(root.handlers):
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


# -------------------------------------------------------------------
# Throwaway database
# -------------------------------------------------------------------
def pytest_collection_modifyitems(items):
    """Mark every test that uses the database, so `-m "not db"` skips them."""
    for item in items:
        if {"db", "database_url"} & set(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.db)


def _url_with_database(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path="/" + name))


def _unavailable(reason: str):
    if os.environ.get("INTELLIDOCS_REQUIRE_DB") == "1":
        pytest.fail(f"Database tests required but {reason}")
    pytest.skip(reason)


# The throwaway roles test_ai_service_role.py makes (an AI role, and an API
# role for the reset test). The Go tests' API roles have 12 hex digits, so
# two suites running at once never drop each other's.
LEFTOVER_ROLE = re.compile(r"^intellidocs_(ai|api)_test_[0-9a-f]{8}$")


def _drop_leftover_roles(admin) -> None:
    """
    Drop the throwaway roles a killed test run left behind: a run stopped
    before its fixture's teardown never drops its role, and roles outlive
    the test database. Called once that database is dropped, so such a role
    owns nothing; one that still does (in use elsewhere) is left.
    """
    with admin.cursor() as cur:
        cur.execute(
            "SELECT rolname FROM pg_roles WHERE rolname ~ '^intellidocs_(ai|api)_test_'"
        )
        names = [r[0] for r in cur.fetchall() if LEFTOVER_ROLE.match(r[0])]
        for name in names:
            try:
                cur.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))
            except psycopg.Error:
                pass


@pytest.fixture(scope="session")
def database_url():
    try:
        admin = psycopg.connect(ADMIN_URL, connect_timeout=5, autocommit=True)
    except psycopg.OperationalError as e:
        _unavailable(f"Postgres is unreachable: {e}")

    def drop():
        with admin.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)")

    drop()
    _drop_leftover_roles(admin)
    with admin.cursor() as cur:
        cur.execute(f"CREATE DATABASE {TEST_DB_NAME}")
    url = _url_with_database(ADMIN_URL, TEST_DB_NAME)
    try:
        with psycopg.connect(url) as conn:  # commits and closes
            reset_db.load_schema(conn)
        checkpoints.setup(url)
        yield url
    finally:
        drop()
        admin.close()


@pytest.fixture
def db(database_url, monkeypatch):
    """
    An autocommit connection to an empty test database. The service under
    test connects to the same database through DATABASE_URL.
    """
    monkeypatch.setenv("DATABASE_URL", database_url)
    conn = psycopg.connect(database_url, autocommit=True)
    with conn.cursor() as cur:
        cur.execute(
            "TRUNCATE organizations, staff_users, documents, insights, prompts CASCADE"
        )
        cur.execute(
            "TRUNCATE langgraph.checkpoints, langgraph.checkpoint_blobs,"
            " langgraph.checkpoint_writes"
        )
    yield conn
    conn.close()
