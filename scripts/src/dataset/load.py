"""
Load the synthetic datasets through the backend's normal upload route: log
in as the development reviewer and upload every document to the
organisation (POST /documents, with no patient folder named), so the app
routes and files each one itself, as it does a person's upload. The medical
documents go in the manifest's upload order, then the invoices. Run from
scripts/src:

    python -m dataset.load            # show what would be uploaded
    python -m dataset.load --yes      # upload both datasets
    python -m dataset.load --pack finance [--yes]   # one dataset only
    python -m dataset.load --folders [--yes]        # the invoice folders

Uploading starts processing on the AI service at once, so --yes means
model runs (minutes per page on a CPU, or none with offline replies:
INTELLIDOCS_OFFLINE_REPLIES=1, docs/setup.md) and writes to whatever
database the backend uses. A second load uploads every file again, each
kept as a copy of the first.

--folders uploads nothing: from the invoices already in the app it makes
the invoice dataset's folders as custom folders, each holding its
invoices, which the MCP client eval reads (evals/finance_mcp_eval.py).
Without --yes it reads the app's lists and says what it would do. It stops
before writing anything unless every invoice is there exactly once, exact
copies aside; run twice, it changes nothing more. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

The reviewer account comes from `intellidocsctl seed-dev` (backend/cmd/intellidocsctl),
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
# The account intellidocsctl seed-dev creates (devReviewerEmail).
REVIEWER_EMAIL = "dev-reviewer@intellidocs.test"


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
    session = log_in(client, REVIEWER_EMAIL, password)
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


class FoldersRefused(RuntimeError):
    """The app doesn't hold what the invoice folders need; nothing written."""


@dataclass
class FolderPlan:
    name: str
    folder_id: str | None  # None: to be made
    documents: list[str]  # the backend's ids of its invoices, in order


def _get(client: httpx.Client, headers: dict, path: str, **params):
    response = client.get(path, headers=headers, params=params)
    response.raise_for_status()
    return response.json()


def _post(client: httpx.Client, headers: dict, path: str, body: dict) -> dict:
    response = client.post(path, headers=headers, json=body)
    response.raise_for_status()
    return response.json()


def live_documents(client: httpx.Client, headers: dict) -> list[dict]:
    """The organisation's live documents, every page of the list."""
    out, cursor = [], {}
    while True:
        page = _get(client, headers, "/documents", **cursor)
        out += page["documents"]
        if page.get("next_before") is None:
            return out
        cursor = {"before": page["next_before"], "before_id": page["next_before_id"]}


def plan_folders(
    client: httpx.Client, headers: dict, dataset_dir: Path | None = None
) -> list[FolderPlan]:
    """Each folder of the invoice manifest, with the app's own ids. Reads only."""
    folders, uploads = invoice_plan(dataset_dir or invoice_dataset.DATASET_DIR)
    by_name: dict[str, list[str]] = {}
    for d in live_documents(client, headers):
        if not d.get("duplicate_of"):  # an exact copy of an earlier upload
            by_name.setdefault(d["original_name"], []).append(d["document_id"])
    found = {u.document: by_name.get(u.file.name, []) for u in uploads}
    problems = []
    for words, ids in (
        ("not in the app", [i for i, f in found.items() if not f]),
        ("there more than once", [i for i, f in found.items() if len(f) > 1]),
    ):
        if ids:
            problems.append(f"{words}: {', '.join(ids)}")
    existing: dict[str, list[str]] = {}
    for f in _get(client, headers, "/folders", kind="custom"):
        existing.setdefault(f["name"], []).append(f["id"])
    for f in folders.values():
        if len(existing.get(f["name"], [])) > 1:
            problems.append(f'more than one custom folder named "{f["name"]}"')
    if problems:
        raise FoldersRefused("; ".join(problems))
    return [
        FolderPlan(
            f["name"],
            next(iter(existing.get(f["name"], [])), None),
            [found[u.document][0] for u in uploads if u.patient == key],
        )
        for key, f in folders.items()
    ]


def make_folders(
    client: httpx.Client,
    password: str,
    write: bool,
    dataset_dir: Path | None = None,
) -> list[str]:
    """Make the invoice folders, or only say how (write=False); one line each."""
    session = log_in(client, REVIEWER_EMAIL, password)
    headers = {**CSRF_HEADERS, "Cookie": f"{SESSION_COOKIE}={session}"}
    lines = []
    for p in plan_folders(client, headers, dataset_dir):
        made = p.folder_id is None
        n = len(p.documents)
        if not write:
            verb = "would make" if made else "would reuse"
            lines.append(f'{verb} "{p.name}" and put its {n} invoices in it')
            continue
        folder_id = (
            p.folder_id or _post(client, headers, "/folders", {"name": p.name})["id"]
        )
        added = _post(
            client,
            headers,
            f"/folders/{folder_id}/documents",
            {"document_ids": p.documents},
        )["added"]
        verb = "made" if made else "reused"
        lines.append(f'{verb} "{p.name}": {added} of its {n} invoices added')
    return lines


def folders_main(base_url: str, yes: bool) -> None:
    password = dev_password()
    with httpx.Client(base_url=base_url, timeout=60) as client:
        try:
            lines = make_folders(client, password, write=yes)
        except FoldersRefused as e:
            sys.exit(
                f"Nothing written. The invoices must each be in the app once "
                f"(python -m dataset.load --pack finance --yes): {e}"
            )
    print("\n".join(lines))
    if not yes:
        print("\nNothing written; pass --yes to go ahead.")


def dev_password() -> str:
    password = os.environ.get("INTELLIDOCS_DEV_PASSWORD")
    if not password:
        sys.exit(
            "INTELLIDOCS_DEV_PASSWORD is not set (the password intellidocsctl seed-dev used)"
        )
    return password


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8080")
    parser.add_argument("--yes", action="store_true", help="really write")
    parser.add_argument("--pack", choices=("all", "medical", "finance"), default="all")
    parser.add_argument(
        "--folders",
        action="store_true",
        help="upload nothing; make the invoice dataset's folders from the "
        "invoices already in the app",
    )
    args = parser.parse_args(argv)
    if args.folders:
        if args.pack == "medical":
            parser.error("--folders is for the invoices: the medical set has none")
        folders_main(args.base_url, args.yes)
        return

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
    password = dev_password()
    with httpx.Client(base_url=args.base_url, timeout=60) as client:
        for doc_id, backend_id in load(client, password, pack=args.pack).items():
            print(f"uploaded {doc_id} as {backend_id}")


if __name__ == "__main__":
    main()
