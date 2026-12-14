"""
What a question over a folder, or over documents picked by hand, can read.

The documents are the folder's (filed in it, or put in a custom folder) or
the conversation's picked ones, all of the conversation's organisation
(the organisation is the caller's, checked in the SQL), live. They are
grouped by domain and by entity: the entity folder each is
filed in. A document no pack's chat reads (other, or its domain not chosen
yet) is left out and counted, as a document still processing is.

- One domain and one entity: the pack's own scope over those documents
  (its kit's load_documents), answered exactly as a question asked on the
  entity's own folder is; the "names outside the scope" are the
  organisation's other entities of that domain.
- More than one: a MixedScope, which the core's mixed kit answers
  (chat/mixed.py), each pack's tools on its own documents, every value
  named by its entity.
- None: an empty MixedScope, answered by code with the abstention.

Entity names are compared in memory only, never logged or stored
(docs/adr/0008-patient-data-protection.md).
See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar

MIXED = "mixed"

_ROWS = """
SELECT d.id::text, d.domain, f.id::text, f.kind, f.domain, f.name
  FROM documents d
  LEFT JOIN folders f ON f.id = d.folder_id
 WHERE d.org_id = %(org)s AND d.deleted_at IS NULL AND {which}
 ORDER BY d.uploaded_at, d.id
"""

# A folder's documents: filed in it, or put in it (a custom folder). The
# folder must be the organisation's and not deleted.
_FOLDER = """EXISTS (
    SELECT 1 FROM folders o
     WHERE o.id = %(owner)s AND o.org_id = %(org)s AND o.deleted_at IS NULL
       AND (d.folder_id = o.id
            OR EXISTS (SELECT 1 FROM folder_documents m
                        WHERE m.folder_id = o.id AND m.document_id = d.id)))"""

# A selection's documents, picked when the conversation began.
_SELECTION = """EXISTS (
    SELECT 1 FROM chat_conversation_documents s
      JOIN chat_conversations c ON c.id = s.conversation_id
     WHERE s.conversation_id = %(owner)s AND c.org_id = %(org)s
       AND s.document_id = d.id)"""

# Every name of the organisation's entities: each folder's
# name and the other names it was filed by.
_NAMES = """
SELECT f.id::text, f.domain, f.name FROM folders f
 WHERE f.org_id = %(org)s AND f.kind = 'entity' AND f.deleted_at IS NULL
UNION
SELECT f.id::text, f.domain, n.name FROM folder_names n
  JOIN folders f ON f.id = n.folder_id
 WHERE f.org_id = %(org)s AND f.kind = 'entity' AND f.deleted_at IS NULL
"""

# The name a document with no entity folder goes by.
UNFILED = "Unassigned"


@dataclass(frozen=True)
class Row:
    """One document in reach, by what the resolver read of it."""

    document_id: str
    domain: str | None
    folder_id: str | None
    folder_kind: str | None
    folder_domain: str | None
    folder_name: str | None

    @property
    def entity(self) -> tuple[str | None, str]:
        """(folder id, name) of the entity it is filed under."""
        if self.folder_kind == "entity" and self.folder_domain == self.domain:
            return self.folder_id, self.folder_name
        return None, self.folder_name or UNFILED


@dataclass(frozen=True)
class Group:
    domain: str
    entity_id: str | None
    entity: str  # the folder's name
    document_ids: tuple[str, ...]


def groups_of(rows: Iterable[Row], chat_domains: Iterable[str]):
    """The rows grouped by domain and entity, first seen first, and how
    many are not read (no pack's chat reads their domain)."""
    readable = set(chat_domains)
    found: dict[tuple, list[str]] = {}
    names: dict[tuple, str] = {}
    not_read = 0
    for row in rows:
        if row.domain not in readable:
            not_read += 1
            continue
        entity_id, name = row.entity
        key = (row.domain, entity_id, None if entity_id else row.document_id.lower())
        found.setdefault(key, []).append(row.document_id.lower())
        names[key] = name
    groups = [
        Group(domain, entity_id, names[key], tuple(ids))
        for key, ids in found.items()
        for domain, entity_id, _ in [key]
    ]
    return groups, not_read


def _words(text: str) -> str:
    """`text` as lower-case words split by single spaces, padded with one."""
    return " " + " ".join(re.findall(r"[^\W_]+", (text or "").casefold())) + " "


def names(text: str, name: str) -> bool:
    """Whether `text` names `name` as whole words, case and spacing aside."""
    words = _words(name)
    return bool(words.strip()) and words in _words(text)


def others_of(own: Iterable[str], every: Iterable[str]) -> tuple[str, ...]:
    """The names to look for: every name not empty and not part of one of
    `own` (so a name within an in-scope name never trips the rule)."""
    mine = [_words(n) for n in own]
    kept = {
        n for n in every if _words(n).strip() and not any(_words(n) in m for m in mine)
    }
    return tuple(sorted(kept))


@dataclass(frozen=True)
class Part:
    """One pack's documents in a mixed scope, and its own scope over them."""

    domain: str
    kit: Any
    scope: Any


@dataclass(frozen=True)
class MixedScope:
    domain: ClassVar[str] = MIXED
    parts: tuple[Part, ...]
    # Document id -> the name of its entity.
    entities: dict[str, str] = field(repr=False)
    left_out: int
    open_document_id: str | None = None
    # The organisation's other names, for the names rule only; never sent.
    others: tuple[str, ...] = field(default=(), repr=False)

    # Identity is private to deterministic calculations. Unknown identities
    # never establish a relationship between two documents.
    entity_ids: dict[str, str] = field(default_factory=dict, repr=False)

    def entity_of(self, document_id: str | None) -> str | None:
        return self.entities.get((document_id or "").lower())

    @property
    def entity_names(self) -> list[str]:
        return list(dict.fromkeys(self.entities.values()))


def _rows(conn, org_id: str, owner_kind: str, owner_id: str) -> list[Row]:
    which = {"folder": _FOLDER, "selection": _SELECTION}[owner_kind]
    with conn.cursor() as cur:
        cur.execute(_ROWS.format(which=which), {"org": org_id, "owner": owner_id})
        return [Row(*r) for r in cur.fetchall()]


def _org_names(conn, org_id: str) -> list[tuple[str, str, str]]:
    with conn.cursor() as cur:
        cur.execute(_NAMES, {"org": org_id})
        return cur.fetchall()


def load(
    conn,
    org_id: str,
    owner_kind: str,
    owner_id: str,
    open_document_id: str | None,
):
    """The scope of a folder's or a selection's conversation (see above)."""
    import domains

    rows = _rows(conn, org_id, owner_kind, owner_id)
    chats = {name: pack.chat for name, pack in domains.packs().items()}
    groups, not_read = groups_of(rows, chats)
    every = _org_names(conn, org_id)
    in_scope = {g.entity_id for g in groups if g.entity_id}
    own = [name for fid, _, name in every if fid in in_scope] + [
        g.entity for g in groups
    ]
    if len(groups) == 1:
        (g,) = groups
        # The pack's own rule looks for the organisation's other entities
        # of its domain, as on the entity's own folder.
        others = others_of(
            own,
            [name for fid, d, name in every if d == g.domain and fid not in in_scope],
        )
        scope = chats[g.domain].load_documents(
            conn, owner_id, org_id, list(g.document_ids), open_document_id, others
        )
        return replace(scope, left_out=scope.left_out + not_read)
    open_id = open_document_id.lower() if open_document_id else None
    parts, entities, left_out = [], {}, not_read
    by_domain: dict[str, list[str]] = {}
    for g in groups:
        by_domain.setdefault(g.domain, []).extend(g.document_ids)
        entities.update(dict.fromkeys(g.document_ids, g.entity))
    # The packs in the registry's order, so the prompt and tools are stable.
    for name, kit in chats.items():
        ids = by_domain.get(name)
        if not ids:
            continue
        part_open = open_id if open_id in ids else None
        scope = kit.load_documents(conn, owner_id, org_id, ids, part_open)
        left_out += scope.left_out
        parts.append(Part(name, kit, scope))
    others = others_of(own, [name for fid, _, name in every if fid not in in_scope])
    return MixedScope(
        parts=tuple(parts),
        entities=entities,
        entity_ids={
            doc: g.entity_id for g in groups if g.entity_id for doc in g.document_ids
        },
        left_out=left_out,
        open_document_id=open_id,
        others=others,
    )
