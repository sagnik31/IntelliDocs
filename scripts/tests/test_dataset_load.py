"""The dataset loader, against a fake backend (no network, no uploads)."""

import json

import httpx
import pytest

from dataset import load

PASSWORD = "a long dev password"


class FakeBackend:
    """The backend's login, upload, list and custom folder routes, in memory."""

    PAGE = 10  # documents a page of the list holds

    def __init__(self, fail_upload: int | None = None, documents=()):
        self.requests: list[httpx.Request] = []
        self.fail_upload = fail_upload
        self.uploads = 0
        self.documents = list(documents)  # as GET /documents lists them
        self.folders: dict[str, dict] = {}  # id -> name, members

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if (
            request.method != "GET"
            and request.headers.get("X-Requested-With") != "intellidocs"
        ):
            return httpx.Response(403, text="missing X-Requested-With header")
        if path == "/auth/login":
            body = json.loads(request.content)
            if body["password"] != PASSWORD:
                return httpx.Response(401, text="invalid email or password")
            return httpx.Response(
                200,
                json={"email": body["email"]},
                headers={
                    "Set-Cookie": f"intellidocs_session=session-{body['email']}; "
                    "Path=/; HttpOnly; SameSite=Strict"
                },
            )
        if (
            request.headers.get("Cookie")
            != f"intellidocs_session=session-{load.REVIEWER_EMAIL}"
        ):
            return httpx.Response(401)
        if path == "/documents" and request.method == "GET":
            return httpx.Response(200, json=self.page(request.url.params))
        if path == "/folders" and request.method == "GET":
            assert request.url.params["kind"] == "custom"
            rows = [{"id": i, "name": f["name"]} for i, f in self.folders.items()]
            return httpx.Response(200, json=rows)
        if path == "/folders":
            folder_id = f"folder-{len(self.folders) + 1}"
            self.folders[folder_id] = {**json.loads(request.content), "members": []}
            return httpx.Response(201, json={"id": folder_id})
        if path.startswith("/folders/") and request.method == "POST":
            folder_id = path.split("/")[2]
            members = self.folders[folder_id]["members"]
            ids = json.loads(request.content)["document_ids"]
            new = [i for i in ids if i not in members]
            members += new
            return httpx.Response(200, json={"folder_id": folder_id, "added": len(new)})
        if path == "/documents" and request.method == "POST":
            self.uploads += 1
            if self.uploads == self.fail_upload:
                return httpx.Response(415, text="file content does not match")
            return httpx.Response(201, json={"id": f"uuid-{self.uploads}"})
        return httpx.Response(404)

    def page(self, params) -> dict:
        at = 0
        if "before" in params:
            ids = [d["document_id"] for d in self.documents]
            at = ids.index(params["before_id"]) + 1
        rows = self.documents[at : at + self.PAGE]
        full = len(rows) == self.PAGE
        return {
            "documents": rows,
            "next_before": "2026-12-10T00:00:00Z" if full else None,
            "next_before_id": rows[-1]["document_id"] if full else None,
        }

    def writes(self) -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.method != "GET" and r.url.path != "/auth/login"
        ]


def client_for(backend) -> httpx.Client:
    return httpx.Client(
        base_url="http://backend", transport=httpx.MockTransport(backend)
    )


def test_every_document_is_uploaded_to_the_organisation_in_order():
    backend = FakeBackend()
    _, uploads = load.uploads_of()

    created = load.load(client_for(backend), PASSWORD)

    logins = [r for r in backend.requests if r.url.path == "/auth/login"]
    assert [json.loads(r.content)["email"] for r in logins] == [load.REVIEWER_EMAIL]
    # No patient or case is made: the app files each document itself.
    assert all(r.url.path in ("/auth/login", "/documents") for r in backend.requests)
    posted = [r for r in backend.requests if r.url.path == "/documents"]
    assert len(posted) == len(uploads)
    for request, upload in zip(posted, uploads):
        body = request.read()
        assert f'filename="{upload.file.name}"'.encode() in body
        assert f"Content-Type: {upload.content_type}".encode() in body
        assert upload.file.read_bytes() in body
        assert b'name="for_folder"' not in body  # no patient folder named
    assert list(created) == [u.document for u in uploads]
    assert created[uploads[0].document] == "uuid-1"
    # The medical documents first, then the invoices.
    medical, invoices = load.plan()[1], load.invoice_plan()[1]
    assert [u.document for u in uploads] == [u.document for u in medical + invoices]


@pytest.mark.parametrize("pack", ["medical", "finance"])
def test_one_dataset_alone(pack):
    backend = FakeBackend()
    created = load.load(client_for(backend), PASSWORD, pack=pack)
    want = (load.plan() if pack == "medical" else load.invoice_plan())[1]
    assert list(created) == [u.document for u in want]


def test_uploads_interleave_patients():
    # The upload order mixes patients on purpose, so uploads go to the right
    # record as the patient changes.
    _, uploads = load.plan()
    switches = sum(a.patient != b.patient for a, b in zip(uploads, uploads[1:]))
    assert switches > len({u.patient for u in uploads})


def test_a_wrong_password_stops_the_load():
    backend = FakeBackend()

    with pytest.raises(httpx.HTTPStatusError):
        load.load(client_for(backend), "not the password")

    assert backend.uploads == 0


def test_a_refused_upload_stops_the_load():
    backend = FakeBackend(fail_upload=2)

    with pytest.raises(httpx.HTTPStatusError):
        load.load(client_for(backend), PASSWORD)

    assert backend.uploads == 2


def test_without_yes_nothing_is_sent(monkeypatch, capsys):
    def no_client(*args, **kwargs):
        raise AssertionError("a client was created")

    monkeypatch.setattr(load.httpx, "Client", no_client)

    load.main([])

    out = capsys.readouterr().out
    assert "Nothing uploaded" in out
    assert "d04" in out.splitlines()[0]


def test_yes_needs_the_dev_password(monkeypatch):
    monkeypatch.delenv("INTELLIDOCS_DEV_PASSWORD", raising=False)
    monkeypatch.setattr(
        load.httpx, "Client", lambda *a, **k: pytest.fail("a client was created")
    )

    with pytest.raises(SystemExit, match="INTELLIDOCS_DEV_PASSWORD"):
        load.main(["--yes"])


# -------------------------------------------------------------------
# --folders: the invoice dataset's folders, from the invoices in the app
# -------------------------------------------------------------------
def a_document(upload, n=1, duplicate_of=None) -> dict:
    return {
        "document_id": f"{upload.document}-{n}",
        "original_name": upload.file.name,
        "duplicate_of": duplicate_of,
    }


def loaded() -> list[dict]:
    """Both datasets' documents, one each: more than one page of the list."""
    return [a_document(u) for u in load.uploads_of()[1]]


def members(backend) -> dict[str, list[str]]:
    return {f["name"]: f["members"] for f in backend.folders.values()}


def wanted() -> dict[str, list[str]]:
    folders, uploads = load.invoice_plan()
    return {
        f["name"]: [f"{u.document}-1" for u in uploads if u.patient == key]
        for key, f in folders.items()
    }


def test_the_invoice_folders_are_made_and_a_second_run_changes_nothing():
    backend = FakeBackend(documents=loaded())
    assert len(backend.documents) > 2 * backend.PAGE  # every page is read
    lines = load.make_folders(client_for(backend), PASSWORD, write=True)
    assert members(backend) == wanted()
    assert sorted(map(len, wanted().values())) == [2, 12]
    assert lines[0].startswith("made ") and "12 of its 12" in lines[0]
    assert backend.uploads == 0

    lines = load.make_folders(client_for(backend), PASSWORD, write=True)
    assert members(backend) == wanted()
    assert lines[0].startswith("reused ") and "0 of its 12" in lines[0]


def test_a_dry_run_says_what_it_would_do_and_writes_nothing():
    backend = FakeBackend(documents=loaded())
    lines = load.make_folders(client_for(backend), PASSWORD, write=False)
    assert all(line.startswith("would make ") for line in lines)
    assert backend.writes() == []


def test_exact_copies_are_ignored():
    _, uploads = load.invoice_plan()
    copies = [a_document(u, 2, duplicate_of=f"{u.document}-1") for u in uploads]
    backend = FakeBackend(documents=copies + loaded())
    load.make_folders(client_for(backend), PASSWORD, write=True)
    assert members(backend) == wanted()


def test_a_missing_or_doubled_invoice_stops_before_anything_is_written():
    _, uploads = load.invoice_plan()
    documents = [d for d in loaded() if d["document_id"] not in ("i05-1", "i09-1")]
    # Two files of one name, neither a copy of the other.
    documents.append(a_document(next(u for u in uploads if u.document == "i02"), 2))
    backend = FakeBackend(documents=documents)
    with pytest.raises(load.FoldersRefused) as e:
        load.make_folders(client_for(backend), PASSWORD, write=True)
    assert "not in the app: i05, i09" in str(e.value)
    assert "there more than once: i02" in str(e.value)
    assert backend.writes() == []


def test_two_folders_of_one_name_stop_before_anything_is_written():
    backend = FakeBackend(documents=loaded())
    for i in ("a", "b"):
        backend.folders[i] = {"name": "Household receipts", "members": []}
    with pytest.raises(load.FoldersRefused, match="more than one custom folder"):
        load.make_folders(client_for(backend), PASSWORD, write=True)
    assert backend.writes() == []


def run_main(monkeypatch, backend, *argv):
    monkeypatch.setenv("INTELLIDOCS_DEV_PASSWORD", PASSWORD)
    client = client_for(backend)
    with monkeypatch.context() as m:
        m.setattr(load.httpx, "Client", lambda **_: client)
        load.main(["--folders", *argv])


def test_the_folders_command(monkeypatch, capsys):
    backend = FakeBackend(documents=loaded())
    run_main(monkeypatch, backend)
    assert "Nothing written" in capsys.readouterr().out
    assert backend.folders == {}
    run_main(monkeypatch, backend, "--yes")
    assert "made " in capsys.readouterr().out
    assert members(backend) == wanted()


def test_the_folders_command_fails_naming_what_is_missing(monkeypatch):
    with pytest.raises(SystemExit, match="Nothing written.*i01"):
        run_main(monkeypatch, FakeBackend(), "--yes")


def test_the_medical_dataset_has_no_folders(capsys):
    with pytest.raises(SystemExit) as e:
        load.main(["--folders", "--pack", "medical"])
    assert e.value.code == 2
    assert "the medical set has none" in capsys.readouterr().err
