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

# Every case that existed before packs is a patient: the medical pack.
DEFAULT = MEDICAL

_PACKS: dict[str, DomainPack] | None = None


def packs() -> dict[str, DomainPack]:
    """Every pack, by name. Imported on first use: packs import the core."""
    global _PACKS
    if _PACKS is None:
        from domains.medical.pack import PACK as medical

        _PACKS = {medical.name: medical}
    return _PACKS


def names() -> list[str]:
    return list(packs())


def get(name: str | None) -> DomainPack:
    """The pack of that name (the medical pack for None); KeyError if unknown."""
    return packs()[name or DEFAULT]


def of_state(state) -> DomainPack:
    """The pack of a graph state's document (its case's)."""
    return get(state.get("domain"))


__all__ = ["Case", "DomainPack", "MEDICAL", "get", "names", "of_state", "packs"]
