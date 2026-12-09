"""
Load the synthetic dataset through the backend's normal routes: log in as
the development clinician, create each synthetic patient's record (or find
it by MRN, if an earlier load made it), then upload the documents to their
patients in the manifest's upload order. Run from scripts/src:

    python -m dataset.load            # show what would be uploaded
    python -m dataset.load --yes      # upload
    python -m dataset.load --pack finance [--yes]

`--pack finance` loads the synthetic invoices instead
(scripts/evals/finance/dataset/): each of its folders is created (or
found by name, if an earlier load made it) and its invoices uploaded to
it. See docs/adr/0018-domain-packs.md.

Uploading starts processing on the AI service at once, so --yes means
live model runs (minutes per page on a CPU) and writes to whatever
database the backend uses.

The clinician account comes from `intellidocsctl seed-dev` (backend/cmd/intellidocsctl),
with the password in INTELLIDOCS_DEV_PASSWORD. Patients are records, not
accounts: a clinician creates them and uploads their documents.
"""

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

from dataset import invoices as invoice_dataset
from dataset.build import DATASET_DIR

SESSION_COOKIE = "intellidocs_session"
# The backend refuses state-changing requests without it (CSRF check).
CSRF_HEADERS = {"X-Requested-With": "intellidocs"}
# The account intellidocsctl seed-dev creates (devClinicianEmail).
CLINICIAN_EMAIL = "dev-clinician@intellidocs.test"


@dataclass
class Upload:
    document: str  # dataset document id, e.g. d04
    patient: str
    file: Path
    content_type: str


def plan(dataset_dir: Path = DATASET_DIR) -> tuple[dict, list[Upload]]:
    """The patients by key, and the uploads in order."""
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    patients = {p["key"]: p for p in manifest["patients"]}
    documents = {d["id"]: d for d in manifest["documents"]}
    uploads = []
    for doc_id in manifest["upload_order"]:
        doc = documents[doc_id]
        uploads.append(
            Upload(
                doc_id, doc["patient"], dataset_dir / doc["file"], doc["content_type"]
            )
        )
    return patients, uploads


def log_in(client: httpx.Client, email: str, password: str) -> str:
    """Log in and return the session cookie's value."""
    response = client.post(
        "/auth/login",
        json={"email": email, "password": password},
        headers=CSRF_HEADERS,
    )
    response.raise_for_status()
    session = response.cookies.get(SESSION_COOKIE)
    if not session:
        raise RuntimeError(f"logging in as {email} set no session cookie")
    # The session is sent explicitly with each request.
    client.cookies.clear()
    return session


def patient_record(client: httpx.Client, headers: dict, patient: dict) -> str:
    """
    The backend id of a dataset patient: created with the manifest's
    details, or, when the MRN is already taken (an earlier load), the
    existing record with that MRN.
    """
    response = client.post(
        "/patients",
        headers=headers,
        json={
            "mrn": patient["mrn"],
            "full_name": patient["name"],
            "date_of_birth": patient["date_of_birth"],
            "sex": patient["sex"],
        },
    )
    if response.status_code != 409:
        response.raise_for_status()
        return response.json()["id"]
    found = client.get("/patients", headers=headers, params={"q": patient["mrn"]})
    found.raise_for_status()
    for row in found.json():
        if row["mrn"] == patient["mrn"]:
            return row["id"]
    raise RuntimeError(f"MRN {patient['mrn']} is taken but no patient has it")


def invoice_plan(
    dataset_dir: Path = invoice_dataset.DATASET_DIR,
) -> tuple[dict, list[Upload]]:
    """The invoice folders by key, and the uploads in the manifest's order
    (Upload.patient holds the folder's key)."""
    manifest = json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))
    folders = {f["key"]: f for f in manifest["folders"]}
    uploads = [
        Upload(d["id"], d["folder"], dataset_dir / d["file"], d["content_type"])
        for d in manifest["documents"]
    ]
    return folders, uploads


def folder_record(client: httpx.Client, headers: dict, folder: dict) -> str:
    """The backend id of a dataset folder: an existing invoice folder with
    the same name (an earlier load), or a new one."""
    found = client.get("/cases", headers=headers, params={"domain": "finance"})
    found.raise_for_status()
    for row in found.json():
        if row["name"] == folder["name"]:
            return row["id"]
    response = client.post(
        "/cases", headers=headers, json={"domain": "finance", "name": folder["name"]}
    )
    response.raise_for_status()
    return response.json()["id"]


def load(
    client: httpx.Client,
    password: str,
    dataset_dir: Path | None = None,
    pack: str = "medical",
) -> dict[str, str]:
    """Upload everything; returns dataset id -> the backend's document id."""
    invoices = pack == "finance"
    if invoices:
        owners, uploads = invoice_plan(dataset_dir or invoice_dataset.DATASET_DIR)
    else:
        owners, uploads = plan(dataset_dir or DATASET_DIR)
    session = log_in(client, CLINICIAN_EMAIL, password)
    headers = {**CSRF_HEADERS, "Cookie": f"{SESSION_COOKIE}={session}"}
    record_of = folder_record if invoices else patient_record
    records = {key: record_of(client, headers, o) for key, o in owners.items()}
    route = "/cases" if invoices else "/patients"
    created: dict[str, str] = {}
    for upload in uploads:
        response = client.post(
            f"{route}/{records[upload.patient]}/documents",
            headers=headers,
            files={
                "file": (
                    upload.file.name,
                    upload.file.read_bytes(),
                    upload.content_type,
                )
            },
        )
        response.raise_for_status()
        created[upload.document] = response.json()["id"]
    return created


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8080")
    parser.add_argument("--yes", action="store_true", help="really upload")
    parser.add_argument("--pack", choices=("medical", "finance"), default="medical")
    args = parser.parse_args(argv)

    owners, uploads = invoice_plan() if args.pack == "finance" else plan()
    for upload in uploads:
        name = owners[upload.patient]["name"]
        print(f"{upload.document}  {name:<15}  {upload.file.name}")
    if not args.yes:
        print(
            "\nNothing uploaded. Uploading starts live model runs on the AI service "
            "and writes to the backend's database; pass --yes to go ahead."
        )
        return
    password = os.environ.get("INTELLIDOCS_DEV_PASSWORD")
    if not password:
        sys.exit(
            "INTELLIDOCS_DEV_PASSWORD is not set (the password intellidocsctl seed-dev used)"
        )
    with httpx.Client(base_url=args.base_url, timeout=60) as client:
        for doc_id, backend_id in load(client, password, pack=args.pack).items():
            print(f"uploaded {doc_id} as {backend_id}")


if __name__ == "__main__":
    main()
