"""
LangGraph checkpoints: the graph's state after each node, saved by
langgraph-checkpoint-postgres so that a run that crashed can resume from
its last finished node.

The checkpoint tables live in a schema of their own (CHECKPOINT_SCHEMA) in
the service's database, apart from the application's tables in public.
db/schema.sql only creates that schema; the package creates and migrates
its own tables in it (setup()), and reset_db empties it with the rest.

The saved state is the graph's state, which holds document content, so
checkpoints are patient data like pipeline_steps: database only. Restoring
it is limited to the types the state can hold (pipeline.state), so a
checkpoint can't make the service build any other class.
"""

from collections.abc import Iterator
from contextlib import contextmanager


import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row

import settings

from pipeline.state import checkpoint_types

CHECKPOINT_SCHEMA = "langgraph"


def database_url() -> str:
    """DATABASE_URL (settings.database_url), read at call time."""
    return settings.database_url()


def connect(url: str | None = None) -> psycopg.Connection:
    """
    A connection as PostgresSaver needs it (autocommit, dict rows, no
    prepared statements), whose search path is the checkpoint schema
    alone, so the saver's unqualified table names resolve there and
    nowhere else.
    """
    return psycopg.connect(
        url or database_url(),
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={CHECKPOINT_SCHEMA}",
    )


def serializer() -> JsonPlusSerializer:
    """LangGraph's serializer, restoring only the state's own types."""
    return JsonPlusSerializer(allowed_msgpack_modules=sorted(set(checkpoint_types())))


class ClaimedSaver(PostgresSaver):
    """
    A saver whose writes check the run's job claim (`claim`, as Run.claim)
    in their own transaction, so a worker that lost its job can't leave a
    checkpoint the new owner would resume from. Without a claim it is the
    package's saver. See docs/adr/0006-durable-traceable-runs.md.
    """

    claim = None

    @contextmanager
    def _cursor(self, *, pipeline: bool = False):
        # The package asks for a pipeline exactly when it writes.
        if self.claim is None or not pipeline:
            with super()._cursor(pipeline=pipeline) as cur:
                yield cur
            return
        with (
            self.lock,
            self.conn.transaction(),
            self.conn.cursor(binary=True, row_factory=dict_row) as cur,
        ):
            self.claim.check(cur)
            yield cur


@contextmanager
def open_checkpointer(url: str | None = None) -> Iterator[ClaimedSaver]:
    """A checkpointer on its own connection, closed when the block ends."""
    with connect(url) as conn:
        yield ClaimedSaver(conn, serde=serializer())


def setup(url: str | None = None) -> None:
    """
    Create the checkpoint tables, or migrate them to the installed
    package's version. Safe to run again. The schema must exist (it is
    created by db/schema.sql).
    """
    with open_checkpointer(url) as saver:
        saver.setup()
