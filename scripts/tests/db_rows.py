"""Rows the database tests need before they can add documents."""

import uuid


def add_account(db, email: str = "clinician@hospital.test") -> str:
    """A staff account (staff_users row) in the test organisation; returns its id."""
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO organizations (name) VALUES ('Test Hospital') "
            "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id"
        )
        (org,) = cur.fetchone()
        cur.execute(
            "INSERT INTO staff_users (org_id, email, full_name) VALUES (%s, %s, %s) "
            "RETURNING id",
            (org, email, "Dr Test"),
        )
        return str(cur.fetchone()[0])


def _org_and_staff(cur, email: str):
    cur.execute(
        "INSERT INTO organizations (name) VALUES ('Test Hospital') "
        "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id"
    )
    (org,) = cur.fetchone()
    cur.execute(
        "INSERT INTO staff_users (org_id, email, full_name) VALUES (%s, %s, %s) "
        "ON CONFLICT (email) DO UPDATE SET email = EXCLUDED.email RETURNING id",
        (org, email, "Dr Test"),
    )
    (staff,) = cur.fetchone()
    return org, staff


def add_patient(
    db,
    email: str = "clinician@hospital.test",
    *,
    name: str = "Test Patient",
    mrn: str | None = None,
) -> str:
    """
    A patient's folder (a medical entity folder) in the test organisation,
    created by the staff account with that email (made on first use);
    returns the folder's id. Each call is a new patient, with a fresh MRN
    unless one is given.
    """
    with db.cursor() as cur:
        org, staff = _org_and_staff(cur, email)
        cur.execute(
            "INSERT INTO folders (org_id, kind, domain, name, mrn, created_by)"
            " VALUES (%s, 'entity', 'medical', %s, %s, %s) RETURNING id",
            (org, name, mrn or f"MRN-{uuid.uuid4().hex[:12]}", staff),
        )
        return str(cur.fetchone()[0])


def add_case(
    db, email: str = "clinician@hospital.test", *, domain: str = "finance"
) -> str:
    """
    An entity folder of another domain pack (a vendor's folder of invoices)
    in the test organisation, created by the staff account with that email;
    returns its id. See docs/adr/0018-domain-packs.md.
    """
    with db.cursor() as cur:
        org, staff = _org_and_staff(cur, email)
        cur.execute(
            "INSERT INTO folders (org_id, kind, domain, name, created_by)"
            " VALUES (%s, 'entity', %s, %s, %s) RETURNING id",
            (org, domain, f"Vendor {uuid.uuid4().hex[:8]}", staff),
        )
        return str(cur.fetchone()[0])


def add_document(db, folder_id: str, path: str = "/x", **columns) -> str:
    """
    A document filed in the folder: of its organisation and domain.
    `columns` sets more of its columns (uploaded_by, sha256, ...).
    Returns its id.
    """
    values = {"original_name": "a", "content_type": "application/pdf",
              "storage_path": path, **columns}  # fmt: skip
    names = ", ".join(["org_id", "domain", "folder_id", *values])
    marks = ", ".join("%s" for _ in values)
    with db.cursor() as cur:
        cur.execute(
            f"INSERT INTO documents ({names})"
            f" SELECT f.org_id, f.domain, f.id, {marks}"
            " FROM folders f WHERE f.id = %s RETURNING id",
            (*values.values(), folder_id),
        )
        return str(cur.fetchone()[0])


def add_case_document(db, case_id: str, path: str = "/x") -> str:
    """A document of the folder; returns its id."""
    return add_document(db, case_id, path)
