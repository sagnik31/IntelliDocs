"""
The MCP server (intellidocs_mcp) against a fake Go API, through the SDK's own
in-process client: each tool's schema, citations on every answer, a
request for another organisation's data refused, one audited API request
per call, and a login again when the session ends. No database, no model.

The fake API answers as the Go API does (org scope as 404, one audit row
per read it answers, 401 before any row when the session is gone); the Go
side of that is checked in backend/internal/httpapi/tool_audit_test.go.
"""

import json
import re
from pathlib import Path

import anyio
import httpx
import pytest
from mcp import Client

from intellidocs_mcp import api as mcp_api
from intellidocs_mcp import server as mcp_server
from intellidocs_mcp import tools as mcp_tools
from intellidocs_mcp.api import ApiClient, Credentials
from observability.logs import LOG_FIELDS
from domains.medical.record.review import apply_review
from domains.finance import chat as invoice_chat
from test_invoice_pack import key as invoice_key
from test_review import flagged_record, req

PATIENT = "11111111-1111-4111-8111-111111111111"  # a patient's folder
DOC = "33333333-3333-4333-8333-333333333333"
THEIR_DOC = "44444444-4444-4444-8444-444444444444"
FOLDER = "55555555-5555-4555-8555-555555555555"
THEIR_FOLDER = "66666666-6666-4666-8666-666666666666"
INVOICE = "77777777-7777-4777-8777-777777777777"
INVOICE2 = "88888888-8888-4888-8888-888888888888"
COPY = "99999999-9999-4999-8999-999999999999"
PENDING = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
EMAIL, PASSWORD = "mcp@hospital.test", "a-test-password-only"


class FakeApi:
    """The Go API's answers to the routes the server reads, for one org."""

    def __init__(self, record):
        self.record = record
        self.tokens = 0
        self.live = set()
        self.requests = []  # (path, tool label) of every request
        self.audit = []  # one per read answered, as the API writes them
        self.environment = "dev"  # the API's INTELLIDOCS_ENV
        self.invoices = {
            INVOICE: invoice(INVOICE, "i01"),
            INVOICE2: invoice(INVOICE2, "i02"),
        }

    def expire(self):
        self.live.clear()

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((path, request.headers.get(mcp_api.TOOL_HEADER)))
        if path == "/auth/login":
            body = json.loads(request.content)
            if request.headers.get("X-Requested-With") != "intellidocs":
                return httpx.Response(403)
            if (body["email"], body["password"]) != (EMAIL, PASSWORD):
                return httpx.Response(401, text="wrong email or password")
            self.tokens += 1
            token = f"token-{self.tokens}"
            self.live.add(token)
            return httpx.Response(
                200,
                json={"email": EMAIL},
                headers={
                    "Set-Cookie": f"{mcp_api.SESSION_COOKIE}={token}; Path=/; HttpOnly; Secure"
                },
            )
        cookie = request.headers.get("Cookie", "")
        if cookie.removeprefix(f"{mcp_api.SESSION_COOKIE}=") not in self.live:
            return httpx.Response(401, text="please log in")  # no audit row
        answer = self._read(path, request.url.params)
        self.audit.append(
            {"path": path, "tool": request.headers.get(mcp_api.TOOL_HEADER)}
        )
        return answer

    def _read(self, path, params) -> httpx.Response:
        if path == "/environment":
            return httpx.Response(200, json={"environment": self.environment})
        if path == "/folders":
            rows = [
                {"id": PATIENT, "kind": "entity", "domain": "medical",
                 "name": "Asha Rao", "documents": 1, "attention": 1},
                {"id": FOLDER, "kind": "custom", "domain": None,
                 "name": "Q1 bills", "documents": 5, "attention": 1},
            ]  # fmt: skip
            kind = params.get("kind")
            return httpx.Response(
                200, json=[r for r in rows if kind in (None, r["kind"])]
            )
        if path in (f"/folders/{PATIENT}/documents", "/documents"):
            return listing([entry(DOC, "medical", "cbc.pdf",
                                  "2025-03-04T09:00:00Z", "needs_review",
                                  folder=PATIENT)])  # fmt: skip
        if path == f"/folders/{FOLDER}/documents":
            # Newest first, as the API lists them; a custom folder's, holding
            # a medical report besides the invoices.
            return listing(
                [
                    entry(PENDING, "finance", "d.pdf", "2025-04-04T09:00:00Z", "processing"),
                    entry(COPY, "finance", "a-again.pdf", "2025-04-03T09:00:00Z",
                          "checks_passed", duplicate_of=INVOICE),
                    entry(DOC, "medical", "cbc.pdf", "2025-04-02T10:00:00Z", "needs_review"),
                    entry(INVOICE2, "finance", "b.pdf", "2025-04-02T09:00:00Z", "needs_review"),
                    entry(INVOICE, "finance", "a.pdf", "2025-04-01T09:00:00Z", "checks_passed"),
                ]
            )  # fmt: skip
        if path.startswith("/documents/") and path.endswith("/record"):
            doc_id = path.split("/")[2]
            if doc_id in self.invoices:
                return httpx.Response(
                    200, json={"document_id": doc_id, "record": self.invoices[doc_id]}
                )
        if path == f"/documents/{DOC}/record":
            return httpx.Response(
                200,
                json={
                    "document_id": DOC,
                    "record": self.record.model_dump(mode="json"),
                },
            )
        # Another organisation's patient or document: not found, as the API
        # answers whether or not it exists.
        return httpx.Response(404, text="not found")


def entry(doc_id, domain, name, at, status, duplicate_of=None, folder=None):
    """One row of the API's documents list."""
    return {"document_id": doc_id, "domain": domain, "original_name": name,
            "uploaded_at": at, "status": status, "duplicate_of": duplicate_of,
            "document_type": None, "folder_id": folder}  # fmt: skip


def listing(rows):
    return httpx.Response(
        200, json={"documents": rows, "next_before": None, "next_before_id": None}
    )


def invoice(document_id: str, source: str) -> dict:
    data = invoice_key(source).model_dump(mode="json")
    data["document"]["document_id"] = document_id
    return data


def folder_scope():
    """The fake folder as the app's chat reads it: oldest first, no copy."""
    rows = [
        (INVOICE, "a.pdf", "checks_passed", invoice(INVOICE, "i01"), None),
        (INVOICE2, "b.pdf", "needs_review", invoice(INVOICE2, "i02"), None),
        (PENDING, "d.pdf", "processing", None, None),
    ]
    return invoice_chat.scope_of(rows, FOLDER, None)


def run(api: FakeApi, calls):
    """Run `calls(client)` against a server over the fake API; its result."""
    client = ApiClient(
        Credentials("http://api.test", EMAIL, PASSWORD),
        transport=httpx.MockTransport(api.handler),
    )
    server = mcp_server.build_server(client)

    async def go():
        async with Client(server) as c:
            return await calls(c), client

    return anyio.run(go)


@pytest.fixture
def fake():
    return FakeApi(flagged_record())


def structured(result):
    assert not result.is_error, result.content[0].text
    assert json.loads(result.content[0].text) == result.structured_content
    return result.structured_content


ONE_CALL_EACH = {
    "find_folders": {"kind": "entity"},
    "list_documents": {"folder_id": PATIENT},
    "get_lines": {"document_id": DOC, "page": 1, "first": 8, "last": 9},
    "search_transcription": {"document_id": DOC, "text": "haemoglobin"},
    "get_text_layer": {"document_id": DOC, "page": 1, "first": 1, "last": 5},
    "list_items": {"document_id": DOC},
    "get_item": {"document_id": DOC, "item_id": "obs-1"},
    "find_values": {"folder_id": PATIENT, "test": "Haemoglobin"},
    "list_invoices": {"folder_id": FOLDER},
    "find_invoice_values": {"folder_id": FOLDER, "amount": "total"},
    "spend_over_time": {"folder_id": FOLDER, "group_by": "month"},
}
# Tools that read a list and then each finished document in it.
READS_EACH_DOCUMENT = ("find_values", "list_invoices", "find_invoice_values",
                       "spend_over_time")  # fmt: skip


def test_one_call_each_covers_every_tool():
    assert set(ONE_CALL_EACH) == set(mcp_tools.TOOLS)


# -------------------------------------------------------------------
# Schemas
# -------------------------------------------------------------------
def test_every_tool_is_listed_with_its_schemas(fake):
    listed, _ = run(fake, lambda c: c.list_tools())
    tools = {t.name: t for t in listed.tools}
    assert list(tools) == list(mcp_tools.TOOLS)
    for name, tool in tools.items():
        assert tool.description, name
        schema = tool.input_schema
        assert schema["type"] == "object" and schema["additionalProperties"] is False, (
            name
        )
        out = tool.output_schema
        assert set(out["required"]) == {"citations", "result"}, name
        assert tool.annotations.read_only_hint is True, name
    for name in (
        "get_lines",
        "search_transcription",
        "get_text_layer",
        "list_items",
        "get_item",
    ):
        doc_id = tools[name].input_schema["properties"]["document_id"]
        assert name in tools and "document_id" in tools[name].input_schema["required"]
        assert re.fullmatch(doc_id["pattern"], DOC)
    listing = tools["list_documents"].input_schema
    assert "required" not in listing and re.fullmatch(
        listing["properties"]["folder_id"]["anyOf"][0]["pattern"], FOLDER
    )
    assert tools["get_item"].input_schema["properties"]["item_id"]["maxLength"] == 40


def test_the_document_tools_keep_the_shared_tools_inputs():
    from tools import TOOLS as SHARED

    for name, shared in SHARED.items():
        ours = mcp_tools.TOOLS[name].input_schema()["properties"]
        theirs = shared.input_model.model_json_schema()["properties"]
        assert set(ours) == set(theirs) | {"document_id"}, name


def test_find_values_keeps_the_shared_tools_input():
    from domains.medical.chat.values import PATIENT_TOOLS

    ours = mcp_tools.TOOLS["find_values"].input_schema()["properties"]
    theirs = PATIENT_TOOLS["find_values"].input_model.model_json_schema()
    assert set(ours) == set(theirs["properties"]) | {"folder_id"}


def test_find_values_reads_the_folders_finished_documents_each_audited(fake):
    result, _ = run(
        fake,
        lambda c: c.call_tool(
            "find_values", {"folder_id": PATIENT, "test": "Haemoglobin"}
        ),
    )
    answer = structured(result)
    assert answer["result"]["documents_read"] == 1
    assert answer["citations"] == [v["cite"] for v in answer["result"]["values"]]
    assert all(c.startswith(f"document:{DOC}#p") for c in answer["citations"])
    values = answer["result"]["values"]
    assert values and all(v["original_name"] == "cbc.pdf" for v in values)
    reads = [a for a in fake.audit if a["tool"] == "find_values"]
    assert [a["path"] for a in reads] == [
        f"/folders/{PATIENT}/documents",
        f"/documents/{DOC}/record",
    ]


def test_find_values_on_a_custom_folder_reads_only_its_medical_documents(fake):
    result, _ = run(
        fake,
        lambda c: c.call_tool(
            "find_values", {"folder_id": FOLDER, "test": "Haemoglobin"}
        ),
    )
    answer = structured(result)
    assert answer["result"]["documents_read"] == 1
    assert answer["result"]["folder_id"] == FOLDER
    assert [a["path"] for a in fake.audit] == [
        f"/folders/{FOLDER}/documents",
        f"/documents/{DOC}/record",
    ]


def test_each_answer_fits_its_output_schema(fake):
    async def calls(c):
        return {n: await c.call_tool(n, a) for n, a in ONE_CALL_EACH.items()}

    results, _ = run(fake, calls)
    for name, result in results.items():
        mcp_tools.TOOLS[name].output_model.model_validate(structured(result))


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("get_lines", {"document_id": DOC, "page": 0, "first": 1, "last": 2}),
        ("get_lines", {"document_id": "not-an-id", "page": 1, "first": 1, "last": 2}),
        ("get_item", {"item_id": "obs-1"}),  # no document_id
        ("list_documents", {"folder_id": PATIENT, "extra": 1}),
        ("list_documents", {"folder_id": "not-an-id"}),
        ("find_folders", {"kind": "patients"}),
        ("search_transcription", {"document_id": DOC, "text": "x"}),
    ],
)
def test_a_call_that_doesnt_fit_the_schema_reads_nothing(fake, name, arguments):
    result, _ = run(fake, lambda c: c.call_tool(name, arguments))
    assert result.is_error
    assert json.loads(result.content[0].text)["error"] == "malformed_arguments"
    assert fake.audit == []
    # The message names fields, never the values sent.
    assert "not-an-id" not in result.content[0].text


def test_an_unknown_tool_is_an_error_answer(fake):
    result, _ = run(fake, lambda c: c.call_tool("delete_patient", {}))
    assert result.is_error and "unknown_tool" in result.content[0].text
    assert fake.audit == []


# -------------------------------------------------------------------
# Citations: no bare values
# -------------------------------------------------------------------
CITE = re.compile(
    r"^(folder|document):[0-9a-f-]{36}(#(text-layer:)?p(\d+):(\d+)(-(\d+))?)?$"
)


def entries(value):
    """Every dict in a result that holds values of its own."""
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from entries(v)
    elif isinstance(value, list):
        for v in value:
            yield from entries(v)


def test_every_answer_carries_citations_that_point_into_the_record(fake):
    async def calls(c):
        return {n: await c.call_tool(n, a) for n, a in ONE_CALL_EACH.items()}

    results, _ = run(fake, calls)
    records = {DOC: fake.record}
    records.update(
        {
            i: invoice_chat.InvoiceRecord.model_validate(r)
            for i, r in fake.invoices.items()
        }
    )
    for name, result in results.items():
        answer = structured(result)
        assert answer["citations"], name
        for cite in answer["citations"]:
            m = CITE.match(cite)
            assert m, (name, cite)
            if m.group(4):
                pages = records[m.group(0).split(":")[1].split("#")[0]].pages
                page, first = int(m.group(4)), int(m.group(5))
                last = int(m.group(7) or first)
                text = (
                    pages[page - 1].text_layer.splitlines()
                    if m.group(3)
                    else pages[page - 1].lines
                )
                assert 1 <= first <= last <= len(text), (name, cite)
        # Every listed entry (a folder, a document, an item, a hit) cites
        # where it comes from.
        for key in ("folders", "documents", "items", "hits"):
            for entry in answer["result"].get(key, []):
                assert entry["cite"] in answer["citations"], (name, entry)


def test_a_hit_cites_the_line_it_quotes(fake):
    result, _ = run(
        fake,
        lambda c: c.call_tool(
            "search_transcription", ONE_CALL_EACH["search_transcription"]
        ),
    )
    hit = structured(result)["result"]["hits"][0]
    assert hit["cite"] == f"document:{DOC}#p1:8"
    assert hit["text"] == fake.record.pages[0].lines[7]


def test_get_item_reads_the_record_as_reviewed(fake):
    fake.record = apply_review(
        flagged_record(), req(field="value_text", value="13.9", note="re-read")
    ).record
    result, _ = run(
        fake,
        lambda c: c.call_tool("get_item", {"document_id": DOC, "item_id": "obs-1"}),
    )
    item = structured(result)["result"]
    assert item["printed"]["value_text"] == "13.9"
    assert item["cite"] == f"document:{DOC}#p1:8"


def test_a_corrected_item_says_who_corrected_it_and_what_was_read(fake):
    # The corrected 13.9 shows next to a cited line that still prints 10.4:
    # the answer says so, rather than leaving the two to contradict.
    fake.record = apply_review(
        flagged_record(), req(field="value_text", value="13.9", note="re-read")
    ).record
    result, _ = run(
        fake,
        lambda c: c.call_tool("get_item", {"document_id": DOC, "item_id": "obs-1"}),
    )
    review = structured(result)["result"]["review"]
    assert review["status"] == "clinician_corrected"
    last = review["last_correction"]
    assert (last["field"], last["original"], last["corrected"]) == (
        "value_text",
        "10.4",
        "13.9",
    )
    assert last["clinician"] and last["at"]


def test_a_flagged_item_says_why_and_the_list_shows_each_status(fake):
    async def calls(c):
        listed = await c.call_tool("list_items", {"document_id": DOC})
        item = await c.call_tool("get_item", {"document_id": DOC, "item_id": "obs-1"})
        return listed, item

    (listed, item), _ = run(fake, calls)
    statuses = {
        i["item_id"]: i["status"] for i in structured(listed)["result"]["items"]
    }
    assert statuses["obs-1"] == "low_confidence"
    review = structured(item)["result"]["review"]
    assert review["status"] == "low_confidence" and review["reasons"]
    assert review["last_correction"] is None


@pytest.mark.parametrize(
    "broken",
    [
        lambda r: httpx.Response(200, text="<html>not json</html>"),
        lambda r: httpx.Response(200, json={"document_id": DOC, "record": {"x": 1}}),
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")),
    ],
    ids=["not json", "not a record", "unreachable"],
)
def test_an_unreadable_api_answer_is_an_unavailable_answer(fake, broken, caplog):
    real = fake._read

    def read(path, params):
        return broken(path) if path.endswith("/record") else real(path, params)

    fake._read = read
    with caplog.at_level("WARNING", logger="intellidocs_mcp"):
        result, _ = run(fake, lambda c: c.call_tool("list_items", {"document_id": DOC}))
    assert result.is_error and "unavailable" in result.content[0].text
    assert any(
        getattr(r, "obs", {}).get("event") == "mcp_tool_unavailable"
        for r in caplog.records
    )


def test_an_empty_search_has_no_values_and_no_citations(fake):
    result, _ = run(
        fake,
        lambda c: c.call_tool(
            "search_transcription", {"document_id": DOC, "text": "ferritin"}
        ),
    )
    answer = structured(result)
    assert answer == {
        "citations": [],
        "result": {"hits": [], "more": False, "document_id": DOC},
    }


# -------------------------------------------------------------------
# Another organisation's data
# -------------------------------------------------------------------
@pytest.mark.parametrize(
    "name, arguments",
    [
        ("get_item", {"document_id": THEIR_DOC, "item_id": "obs-1"}),
        ("get_lines", {"document_id": THEIR_DOC, "page": 1, "first": 1, "last": 3}),
        ("list_documents", {"folder_id": THEIR_FOLDER}),
        ("find_values", {"folder_id": THEIR_FOLDER, "test": "Haemoglobin"}),
    ],
)
def test_another_organisations_data_is_refused(fake, name, arguments):
    result, _ = run(fake, lambda c: c.call_tool(name, arguments))
    assert result.is_error
    body = json.loads(result.content[0].text)
    assert body == {
        "error": "not_found",
        "message": "not found, or not visible to this account",
    }
    assert result.structured_content is None
    # Refused by the API, which audits the attempt like any read.
    assert [a["tool"] for a in fake.audit] == [name]


# -------------------------------------------------------------------
# One audited request per call; a new login when the session ends
# -------------------------------------------------------------------
def test_each_tool_call_is_one_api_request_and_one_audit_row_naming_it(fake):
    """find_values and the folder tools aside: one request for the list and
    one per document read
    (test_find_values_reads_the_patients_finished_documents_each_audited,
    test_a_folder_tool_reads_the_folders_finished_invoices_each_audited)."""
    one_each = [n for n in ONE_CALL_EACH if n not in READS_EACH_DOCUMENT]

    async def calls(c):
        for name in one_each:
            await c.call_tool(name, ONE_CALL_EACH[name])

    _, client = run(fake, calls)
    assert [a["tool"] for a in fake.audit] == one_each
    reads = [r for r in fake.requests if r[0] != "/auth/login"]
    assert [tool for _, tool in reads] == one_each
    assert client.logins == 1


def test_the_server_logs_in_again_when_the_session_ends(fake):
    async def calls(c):
        await c.call_tool("list_items", {"document_id": DOC})
        fake.expire()
        return await c.call_tool("list_items", {"document_id": DOC})

    result, client = run(fake, calls)
    assert not result.is_error
    assert client.logins == 2
    assert len(fake.audit) == 2  # the refused request left no row


def test_a_login_that_fails_is_an_unavailable_answer_with_no_password(fake):
    async def calls(c):
        return await c.call_tool("list_items", {"document_id": DOC})

    client = ApiClient(
        Credentials("http://api.test", EMAIL, "wrong"),
        transport=httpx.MockTransport(fake.handler),
    )

    async def go():
        async with Client(mcp_server.build_server(client)) as c:
            return await calls(c)

    result = anyio.run(go)
    assert result.is_error and "unavailable" in result.content[0].text
    assert "wrong" not in result.content[0].text
    assert fake.audit == []


# -------------------------------------------------------------------
# Logs and settings
# -------------------------------------------------------------------
def test_a_calls_log_fields_are_its_tool_and_outcome_only():
    answer = mcp_tools.Answer(
        "get_item", error=mcp_tools.ErrorAnswer("not_found", "x"), api_status=404
    )
    fields = mcp_tools.log_fields(answer, 0.0)
    assert set(fields) == {"event", "tool", "ok", "duration_ms", "error_kind", "status"}
    assert set(fields) <= LOG_FIELDS


def test_credentials_never_show_the_password():
    creds = mcp_api.credentials(
        {"INTELLIDOCS_MCP_EMAIL": EMAIL, "INTELLIDOCS_MCP_PASSWORD": PASSWORD}
    )
    assert PASSWORD not in repr(creds) and creds.api_url == mcp_api.DEFAULT_API_URL


@pytest.mark.parametrize("env", ["", "prod", "staging"])
def test_the_server_starts_only_in_development(env, capsys, tmp_path):
    environ = {
        "INTELLIDOCS_ENV": env,
        "INTELLIDOCS_MCP_EMAIL": EMAIL,
        "INTELLIDOCS_MCP_PASSWORD": PASSWORD,
    }
    assert mcp_server.main(environ=environ, env_file=tmp_path / "none") == 2
    assert "INTELLIDOCS_ENV=dev" in capsys.readouterr().err


def api_client(api: FakeApi) -> ApiClient:
    return ApiClient(
        Credentials("http://api.test", EMAIL, PASSWORD),
        transport=httpx.MockTransport(api.handler),
    )


@pytest.mark.parametrize(
    "env, serves", [("dev", True), ("unset", False), ("prod", False)]
)
def test_the_server_serves_only_an_api_that_runs_in_development(fake, env, serves):
    # ADR 0012: the API's own INTELLIDOCS_ENV decides, not the server's env file.
    fake.environment = env
    client = api_client(fake)
    if serves:
        anyio.run(mcp_server.require_dev_api, client)
    else:
        with pytest.raises(mcp_server.NotDevApi, match=f"INTELLIDOCS_ENV={env}"):
            anyio.run(mcp_server.require_dev_api, client)
    assert ("/environment", "environment_check") in fake.requests


def test_an_api_that_can_t_say_its_environment_is_not_served(fake, monkeypatch):
    monkeypatch.setattr(fake, "_read", lambda path, params: httpx.Response(404))
    with pytest.raises(mcp_server.NotDevApi, match="could not ask"):
        anyio.run(mcp_server.require_dev_api, api_client(fake))


def test_main_refuses_a_production_api(fake, monkeypatch, capsys, tmp_path):
    fake.environment = "prod"
    monkeypatch.setattr(mcp_server, "ApiClient", lambda creds: api_client(fake))
    environ = {"INTELLIDOCS_ENV": "dev", "INTELLIDOCS_MCP_EMAIL": EMAIL,
               "INTELLIDOCS_MCP_PASSWORD": PASSWORD}  # fmt: skip
    assert mcp_server.main(environ=environ, env_file=tmp_path / "none") == 2
    assert "serves only a development API" in capsys.readouterr().err


def test_the_server_needs_its_account(capsys, tmp_path):
    assert (
        mcp_server.main(environ={"INTELLIDOCS_ENV": "dev"}, env_file=tmp_path / "none")
        == 2
    )
    assert "INTELLIDOCS_MCP_EMAIL" in capsys.readouterr().err


def test_settings_come_from_the_env_file_under_the_environment(tmp_path):
    env_file = tmp_path / "mcp.env.local"
    env_file.write_text(
        "# the server's account\nINTELLIDOCS_MCP_EMAIL=a@b.test\nINTELLIDOCS_ENV=dev\n",
        encoding="utf-8",
    )
    values = mcp_server.settings({"INTELLIDOCS_ENV": "prod"}, env_file)
    assert (
        values["INTELLIDOCS_MCP_EMAIL"] == "a@b.test"
        and values["INTELLIDOCS_ENV"] == "prod"
    )


def test_the_env_file_is_untracked_and_its_example_holds_no_secret():
    root = Path(__file__).resolve().parents[2]
    assert "scripts/mcp.env.local" in (root / ".gitignore").read_text(encoding="utf-8")
    example = (root / "scripts" / "mcp.env.example").read_text(encoding="utf-8")
    assert re.search(r"^INTELLIDOCS_MCP_PASSWORD=\s*$", example, re.M)


@pytest.mark.parametrize(
    "url, ok",
    [
        ("http://localhost:8080", True),
        ("http://127.0.0.1:8080", True),
        ("http://api.test", True),
        ("https://intellidocs.example.org", True),
        ("http://intellidocs.example.org", False),  # the password in clear text
        ("ftp://localhost", False),
        ("file:///etc/passwd", False),
        ("localhost:8080", False),
    ],
)
def test_the_password_goes_only_over_https_or_to_this_machine(url, ok):
    env = {"INTELLIDOCS_MCP_EMAIL": EMAIL, "INTELLIDOCS_MCP_PASSWORD": PASSWORD,
           "INTELLIDOCS_MCP_API_URL": url}  # fmt: skip
    if ok:
        assert mcp_api.credentials(env).api_url == url
    else:
        with pytest.raises(mcp_api.ConfigError):
            mcp_api.credentials(env)


def test_an_unknown_tool_s_name_is_not_logged():
    name = "Hemoglobin 7.2 for Avery Reed"
    answer = anyio.run(mcp_tools.call, None, name, {})
    assert name not in json.dumps(mcp_tools.log_fields(answer, 0.0))
    assert mcp_tools.log_fields(answer, 0.0)["tool"] == "unknown"


# -------------------------------------------------------------------
# Folders
# -------------------------------------------------------------------
def test_find_folders_lists_every_kind_and_filters_by_one(fake):
    async def calls(c):
        return (
            await c.call_tool("find_folders", {}),
            await c.call_tool("find_folders", {"kind": "custom"}),
        )

    (every, custom), _ = run(fake, calls)
    answer = structured(every)
    assert [f["folder_id"] for f in answer["result"]["folders"]] == [PATIENT, FOLDER]
    assert answer["citations"] == [f"folder:{PATIENT}", f"folder:{FOLDER}"]
    assert [f["folder_id"] for f in structured(custom)["result"]["folders"]] == [FOLDER]
    assert [a["path"] for a in fake.audit] == ["/folders", "/folders"]
    assert [p for p, _ in fake.requests if p != "/auth/login"] == [
        "/folders",
        "/folders",
    ]


def test_find_folders_refuses_a_domain_no_pack_has_before_any_request(fake):
    result, _ = run(fake, lambda c: c.call_tool("find_folders", {"domain": "invoice"}))
    error = json.loads(result.content[0].text)
    assert result.is_error and error["error"] == "malformed_arguments"
    assert "finance" in error["message"] and "medical" in error["message"]
    assert fake.audit == []
    assert [p for p, _ in fake.requests if p != "/auth/login"] == []


def test_an_api_400_is_a_malformed_call_not_an_unavailable_api(fake):
    # An argument the schema allows but the API refuses is the call's
    # fault: the client can correct it, and an eval doesn't stop as on an
    # outage. A 5xx is still unavailable.
    real = fake._read

    def read(path, params):
        if path == "/folders" and params.get("kind") == "custom":
            return httpx.Response(400, text="kind is entity, custom or system")
        if path == "/folders" and params.get("kind") == "system":
            return httpx.Response(500, text="internal error")
        return real(path, params)

    fake._read = read

    async def calls(c):
        return (
            await c.call_tool("find_folders", {"kind": "custom"}),
            await c.call_tool("find_folders", {"kind": "system"}),
        )

    (refused, failed), _ = run(fake, calls)
    error = json.loads(refused.content[0].text)
    assert refused.is_error and error["error"] == "malformed_arguments"
    assert "custom" not in error["message"]  # the API's text isn't passed on
    assert json.loads(failed.content[0].text)["error"] == "unavailable"


def test_list_documents_lists_a_folders_or_the_organisations(fake):
    async def calls(c):
        return (
            await c.call_tool("list_documents", {"folder_id": FOLDER}),
            await c.call_tool("list_documents", {}),
        )

    (folder, org), _ = run(fake, calls)
    listed = structured(folder)["result"]
    assert listed["folder_id"] == FOLDER and listed["more"] is False
    copy = next(d for d in listed["documents"] if d["document_id"] == COPY)
    assert copy["duplicate_of"] == INVOICE and copy["domain"] == "finance"
    assert {d["domain"] for d in listed["documents"]} == {"finance", "medical"}
    assert structured(org)["result"]["folder_id"] is None
    assert [a["path"] for a in fake.audit] == [
        f"/folders/{FOLDER}/documents",
        "/documents",
    ]


def test_a_long_list_says_there_is_more(fake):
    real = fake._read

    def read(path, params):
        answer = real(path, params)
        if path == "/documents":
            body = json.loads(answer.content)
            body["next_before"] = "2025-01-01T00:00:00Z"
            return httpx.Response(200, json=body)
        return answer

    fake._read = read
    result, _ = run(fake, lambda c: c.call_tool("list_documents", {}))
    assert structured(result)["result"]["more"] is True


@pytest.mark.parametrize(
    "name", ["list_invoices", "find_invoice_values", "spend_over_time"]
)
def test_a_folder_tool_reads_the_folders_finished_invoices_each_audited(fake, name):
    result, _ = run(fake, lambda c: c.call_tool(name, ONE_CALL_EACH[name]))
    structured(result)
    # The list, then each finished invoice once: not the copy, not the one
    # still processing, not the medical report.
    assert fake.audit == [
        {"path": f"/folders/{FOLDER}/documents", "tool": name},
        {"path": f"/documents/{INVOICE}/record", "tool": name},
        {"path": f"/documents/{INVOICE2}/record", "tool": name},
    ]


@pytest.mark.parametrize(
    "name", ["list_invoices", "find_invoice_values", "spend_over_time"]
)
def test_a_folder_tool_answers_as_the_apps_chat_does(fake, name):
    arguments = ONE_CALL_EACH[name]
    result, _ = run(fake, lambda c: c.call_tool(name, arguments))
    answer = structured(result)
    rest = {k: v for k, v in arguments.items() if k != "folder_id"}
    chat = invoice_chat.call(folder_scope(), name, rest).structured
    assert answer["citations"] == chat["citations"]
    assert answer["result"] == {**chat["result"], "folder_id": FOLDER}


def test_a_folder_tools_input_is_the_chats_with_its_folder():
    for name in ("list_invoices", "find_invoice_values", "spend_over_time"):
        ours = mcp_tools.TOOLS[name].input_schema()
        theirs = invoice_chat.INPUTS[name].model_json_schema()
        assert set(ours["properties"]) == set(theirs.get("properties", {})) | {
            "folder_id"
        }, name
        assert "folder_id" in ours["required"], name


def test_a_folder_sum_is_cited_to_every_line_it_adds(fake):
    result, _ = run(
        fake,
        lambda c: c.call_tool(
            "find_invoice_values", ONE_CALL_EACH["find_invoice_values"]
        ),
    )
    found = structured(result)["result"]
    assert found["sum"]["count"] == 2
    assert found["sum"]["cite"].split() == [v["cite"] for v in found["values"]]


def test_another_organisations_folder_is_refused(fake):
    result, _ = run(
        fake, lambda c: c.call_tool("list_invoices", {"folder_id": THEIR_FOLDER})
    )
    assert result.is_error
    assert json.loads(result.content[0].text)["error"] == "not_found"
    assert [a["tool"] for a in fake.audit] == ["list_invoices"]


def test_a_bad_folder_call_is_an_error_answer_that_reads_nothing(fake):
    result, _ = run(
        fake,
        lambda c: c.call_tool(
            "spend_over_time", {"folder_id": FOLDER, "group_by": "week"}
        ),
    )
    assert result.is_error
    assert json.loads(result.content[0].text)["error"] == "malformed_arguments"
    assert fake.audit == []


def test_the_tools_descriptions():
    from tools import TOOLS as SHARED

    for name, tool in SHARED.items():
        assert mcp_tools.TOOLS[name].description == (
            tool.description + " Give the document's id as document_id."
        )
    # A folder can hold several patients' documents, so find_values doesn't
    # say "the patient's" as the chat's own tool does.
    assert mcp_tools.TOOLS["find_values"].description == (
        "Find one test's (or vital's) values across all of a folder's medical "
        "documents, oldest first: each value as printed, its unit, ranges and "
        "flag, the document's id, file name, type and date, the review status, "
        "the cited lines and its citation. Use it for questions about a trend or earlier "
        "values. A custom folder can hold several patients' documents: "
        "list_documents gives the folder each one is filed in. Give the folder's "
        "id as folder_id."
    )


def test_a_folder_value_names_its_invoices_file(fake):
    result, _ = run(
        fake,
        lambda c: c.call_tool(
            "find_invoice_values", ONE_CALL_EACH["find_invoice_values"]
        ),
    )
    values = structured(result)["result"]["values"]
    assert values and all(v["original_name"] for v in values)
    assert "file name" in mcp_tools.TOOLS["find_invoice_values"].description


def test_the_instructions_ask_for_codes_sums_and_counts_with_their_citations():
    # Live: every sum and count was right but uncited, and one folder total
    # was added up by the model from spend_over_time's months, wrongly.
    text = mcp_tools.INSTRUCTIONS
    assert "Never add up or count amounts yourself" in text
    assert "find_invoice_values' sum or spend_over_time's total" in text
    assert "with every citation the tool gave for it, exactly as given" in text
    # The pack's part comes before the closing rules.
    assert text.index("Never add up") < text.index(mcp_tools.CLOSING_INSTRUCTIONS)


def test_every_folder_id_says_it_comes_from_find_folders_never_a_name():
    for name in ("list_documents", "find_values", "list_invoices",
                 "find_invoice_values", "spend_over_time"):  # fmt: skip
        prop = mcp_tools.TOOLS[name].input_schema()["properties"]["folder_id"]
        assert "as find_folders returns it" in prop["description"], name
        assert "never the folder's name or a file's name" in prop["description"]


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("find_values", {"folder_id": "d13_lab_report.pdf", "test": "Haemoglobin"}),
        ("find_values", {"folder_id": "", "test": "Haemoglobin"}),
        ("find_invoice_values", {"folder_id": "Sharma Hardware", "amount": "total"}),
        ("list_documents", {"folder_id": "Kabir Sethi"}),
    ],
)
def test_a_name_given_as_folder_id_is_told_where_the_id_comes_from(
    fake, name, arguments
):
    result, _ = run(fake, lambda c: c.call_tool(name, arguments))
    assert result.is_error
    body = json.loads(result.content[0].text)
    assert body["error"] == "malformed_arguments"
    assert (
        "folder_id takes a folder's id from find_folders, not a name"
        in (body["message"])
    )
    assert fake.audit == []
    # The message names fields, never the values sent.
    assert arguments["folder_id"] == "" or arguments["folder_id"] not in body["message"]


def test_a_refusal_for_another_field_adds_no_folder_hint(fake):
    result, _ = run(
        fake, lambda c: c.call_tool("get_lines", {"document_id": "not-an-id",
                                                  "page": 1, "first": 1, "last": 2})
    )  # fmt: skip
    assert "find_folders" not in json.loads(result.content[0].text)["message"]


def test_currency_specific_mcp_totals(fake):
    p = fake.invoices[INVOICE]["details"]["printed"]
    p["currency"] = {**p["invoice_number"], "text": "USD"}
    for name, key in (("find_invoice_values", "sum"), ("spend_over_time", "total")):
        result, _ = run(fake, lambda c: c.call_tool(name, ONE_CALL_EACH[name]))
        body = structured(result)["result"]
        assert key not in body
        assert {g["currency"] for g in body[key + "s"]} == {"INR", "USD"}
