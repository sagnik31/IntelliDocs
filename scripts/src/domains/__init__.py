"""
The domain packs, in a fixed registry. See docs/adr/0018-domain-packs.md.

A pack is added by adding its package and a line here, in a commit: there
are no entry points, no packs found at run time and none read from
configuration, so what can run is what the repository holds and its tests
cover. A case's pack is chosen when the case is created; a document uses
its case's pack.
"""

from domains.base import Case, DomainPack

MEDICAL = "medical"
FINANCE = "finance"

# Every case that existed before packs is a patient: the medical pack.
DEFAULT = MEDICAL
# A pack's earlier names: the finance pack was released as invoices. Only a
# run saved under the old name, resumed after the upgrade, still names it;
# stored data is renamed by the database migration.
LEGACY_NAMES = {"invoices": FINANCE}

_PACKS: dict[str, DomainPack] | None = None


def packs() -> dict[str, DomainPack]:
    """Every pack, by name. Imported on first use: packs import the core."""
    global _PACKS
    if _PACKS is None:
        from domains.finance.pack import PACK as finance
        from domains.medical.pack import PACK as medical

        _PACKS = {medical.name: medical, finance.name: finance}
    return _PACKS


def names() -> list[str]:
    return list(packs())


def get(name: str | None) -> DomainPack:
    """The pack of that name (the medical pack for None); KeyError if unknown."""
    return packs()[name or DEFAULT]


def of_record(data) -> DomainPack:
    """
    The pack of a stored record's JSON: its `domain`, which a medical
    record (stored before packs) doesn't name.
    """
    return get(data.get("domain"))


def of_loaded(record) -> DomainPack:
    """
    The pack of a loaded record: its `domain`, which a medical record (whose
    JSON has never carried one) doesn't name.
    """
    return get(getattr(record, "domain", None) or MEDICAL)


def load_record(data):
    """A stored record from its JSON, through its pack, corrections applied."""
    return of_record(data).load_record(data)


def of_state(state) -> DomainPack:
    """The pack of a graph state's document (its case's)."""
    name = state.get("domain")
    return get(LEGACY_NAMES.get(name, name))


__all__ = [
    "Case",
    "DomainPack",
    "FINANCE",
    "LEGACY_NAMES",
    "MEDICAL",
    "get",
    "load_record",
    "names",
    "of_loaded",
    "of_record",
    "of_state",
    "packs",
]
