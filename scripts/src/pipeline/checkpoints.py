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

import importlib
import sys

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row
from pydantic import BaseModel

import domains
import settings

from pipeline.state import checkpoint_types

CHECKPOINT_SCHEMA = "langgraph"

# Where the state's medical classes were before the medical code moved into
# its pack (docs/adr/0018-domain-packs.md). A checkpoint names each class
# by its module, so a run saved by an earlier build and resumed by this one
# names these: the reader maps each old name to the module it moved to.
LEGACY_MODULES = {
    "record.document": "domains.medical.record.document",
    "record.printed": "domains.medical.record.printed",
    "validators.findings": "domains.medical.validators.findings",
    "validators.patient": "domains.medical.validators.patient",
    # The finance pack was named invoices before (docs/adr/0018-domain-packs.md).
    "domains.invoices.record": "domains.finance.record",
    "domains.invoices.validators": "domains.finance.validators",
}
# Classes that moved on into the core: (old module, class) -> new module.
LEGACY_CORE = {
    ("record.document", "PageTranscription"): "record.pages",
    ("validators.findings", "Severity"): "record.findings",
}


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


def legacy_types(current: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """
    The state's types under their module names before the move
    (LEGACY_MODULES, LEGACY_CORE), each old module name made to resolve to
    the module the class is in now (which also exports a class that moved
    on to the core). Only module names are mapped, never their packages,
    so no code can import an old path.
    """
    moved = {new: old for old, new in LEGACY_MODULES.items()}
    found = []
    for module, name in current:
        old = moved.get(module)
        if old is not None:
            found.append((old, name))
    for (old, name), new in LEGACY_CORE.items():
        if (new, name) in current:
            found.append((old, name))
    for old, _ in found:
        sys.modules.setdefault(old, importlib.import_module(LEGACY_MODULES[old]))
    return found


class _Serializer(JsonPlusSerializer):
    """
    LangGraph's serializer, with a record saved under a pack's earlier
    name (domains.LEGACY_NAMES) given the pack's name now, so a resumed
    run stores what the pack reads.
    """

    def loads_typed(self, data):
        return renamed(super().loads_typed(data))


def renamed(value):
    """
    `value` with every model saved under a legacy `domain` built again
    under the pack's name now. Such a model failed its own validation when
    it was read (the old name is not its domain), so it came back
    unvalidated, its nested models as plain data; building it again
    validates them.
    """
    if isinstance(value, BaseModel):
        old = getattr(value, "domain", None)
        if isinstance(old, str) and old in domains.LEGACY_NAMES:
            return type(value)(**{**dict(value), "domain": domains.LEGACY_NAMES[old]})
        return value
    if isinstance(value, dict):
        return {k: renamed(v) for k, v in value.items()}
    if isinstance(value, list):
        return [renamed(v) for v in value]
    return value


def serializer() -> JsonPlusSerializer:
    """LangGraph's serializer, restoring only the state's own types."""
    current = checkpoint_types()
    return _Serializer(
        allowed_msgpack_modules=sorted({*current, *legacy_types(current)})
    )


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
