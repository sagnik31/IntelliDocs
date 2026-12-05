"""
The patient-match check's ID key must agree with the unique index on
patients' MRNs (db/schema.sql, patients_org_id_mrn_key_idx): two numbers the
database keeps as two patients must never compare equal in the check, or one
patient's document would pass as the other's.
"""

import pytest

from domains.medical.validators.patient import _id_key

# Synthetic MRNs that differ only in ways the two normalisations could treat
# differently: case folding, Unicode case mapping and whitespace kinds.
TRICKY = [
    "MR-ß",
    "MR-SS",
    "mr-ss",
    "MR-ẞ",
    "Mr 12",
    "MR12",
    "MR\t12",
    "MR 12",
    "MR 12",
    "MR　 12",
    "MR\x1c12",
    "İD-1",
    "ID-1",
    "id-1",
    "ǅ-7",
    "ǆ-7",
    "ΜΡ-Σ",
    "μρ-σ",
    "μρ-ς",
    "ÉA-3",
    "éa-3",
]


def test_case_folding_does_not_merge_numbers_the_database_keeps_apart():
    assert _id_key("MR-ß") != _id_key("MR-SS")
    assert _id_key("mr 123") == _id_key("MR123")
    assert _id_key("MR\t1 2 3") == _id_key("mr123")


def _db_keys(conn, collation: str) -> dict[str, str]:
    rows = conn.execute(
        "SELECT x, lower(regexp_replace(x COLLATE " + collation + r", '\s', '', 'g'))"
        " FROM unnest(%s::text[]) AS x",
        [TRICKY],
    ).fetchall()
    return dict(rows)


def test_the_key_is_the_desktop_indexs_key(db):
    """
    The desktop cluster is initialised with the builtin C.UTF-8 locale, so its
    index lowercases with Unicode's simple mappings; pg_c_utf8 is that
    collation in any database.
    """
    has = db.execute(
        "SELECT 1 FROM pg_collation WHERE collname = 'pg_c_utf8'"
    ).fetchone()
    if not has:
        pytest.skip("pg_c_utf8 needs PostgreSQL 17 or later")
    want = _db_keys(db, "pg_c_utf8")
    assert {m: _id_key(m) for m in TRICKY} == want


def test_ascii_and_spacing_agree_under_the_databases_own_locale(db):
    """
    A development cluster may use a libc locale, whose case mapping of
    non-ASCII letters varies by platform; ASCII case and the common spaces
    must still agree.
    """
    plain = ["Mr 12", "MR12", "MR\t12", "MR 12", "MR-SS", "mr-ss", "ID-1"]
    rows = db.execute(
        r"SELECT x, lower(regexp_replace(x, '\s', '', 'g')) FROM unnest(%s::text[]) x",
        [plain],
    ).fetchall()
    assert {m: _id_key(m) for m in plain} == dict(rows)
