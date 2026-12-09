"""
Load the synthetic datasets through the backend's normal upload route: log
in as the development clinician and upload every document to the
organisation (POST /documents, with no patient folder named), so the app
routes and files each one itself, as it does a person's upload. The medical
documents go in the manifest's upload order, then the invoices. Run from
scripts/src:

    python -m dataset.load            # show what would be uploaded
    python -m dataset.load --yes      # upload both datasets
    python -m dataset.load --pack finance [--yes]   # one dataset only

Uploading starts processing on the AI service at once, so --yes means
model runs (minutes per page on a CPU, or none with offline replies:
INTELLIDOCS_OFFLINE_REPLIES=1, docs/setup.md) and writes to whatever
database the backend uses. A second load uploads every file again, each
kept as a copy of the first. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

The clinician account comes from `intellidocsctl seed-dev` (backend/cmd/intellidocsctl),
with the password in INTELLIDOCS_DEV_PASSWORD.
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


def uploads_of(
    pack: str = "all", dataset_dir: Path | None = None
) -> tuple[dict, list[Upload]]:
    """Who each upload belongs to in its dataset (for the listing), and the
    uploads in order: the medical documents, the invoices, or both."""
    owners, uploads = {}, []
    if pack in ("medical", "all"):
        o, u = plan(dataset_dir or DATASET_DIR)
        owners.update(o)
        uploads += u
    if pack in ("finance", "all"):
        o, u = invoice_plan(dataset_dir or invoice_dataset.DATASET_DIR)
        owners.update(o)
        uploads += u
    return owners, uploads


def load(
    client: httpx.Client,
    password: str,
    dataset_dir: Path | None = None,
    pack: str = "all",
) -> dict[str, str]:
    """Upload everything; returns dataset id -> the backend's document id."""
    _, uploads = uploads_of(pack, dataset_dir)
    session = log_in(client, CLINICIAN_EMAIL, password)
    headers = {**CSRF_HEADERS, "Cookie": f"{SESSION_COOKIE}={session}"}
    created: dict[str, str] = {}
    for upload in uploads:
        response = client.post(
            "/documents",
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
    parser.add_argument("--pack", choices=("all", "medical", "finance"), default="all")
    args = parser.parse_args(argv)

    owners, uploads = uploads_of(args.pack)
    for upload in uploads:
        name = owners[upload.patient]["name"]
        print(f"{upload.document}  {name:<15}  {upload.file.name}")
    if not args.yes:
        print(
            "\nNothing uploaded. Uploading starts model runs on the AI service "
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
