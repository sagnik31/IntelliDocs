"""Verify current MCP model requests and tools in memory. See docs/adr/0009-measured-evals.md."""

import json
from types import SimpleNamespace
from pathlib import Path
from evals.finance_faultcheck import documents, answer_key
from mcp import Client
import llm
import model_health
from evals import finance_mcp_eval, mcp_eval, run, finance_run
from evals.cassettes import Cassette, ReplayClient
from intellidocs_mcp.server import build_server


class Tools:
    def __init__(self, calls):
        self.remaining = list(calls)

    async def call_tool(self, name, arguments):
        if not self.remaining:
            raise ValueError("extra tool call")
        call = self.remaining.pop(0)
        if (call["name"], json.dumps(call["arguments"], sort_keys=True)) != (
            name,
            json.dumps(arguments, sort_keys=True),
        ):
            raise ValueError("tool call mismatch")
        return SimpleNamespace(
            content=[SimpleNamespace(text=call["text"])],
            structured_content=call["structured"],
            is_error=not call["ok"],
        )


async def replay(finance, observer, out):
    suite = finance_mcp_eval if finance else mcp_eval
    root = suite.CASSETTE_DIR
    directory = (
        root.parent
        / "reports"
        / ("2026-12-13-finance-mcp-5" if finance else "2026-12-13-medical-mcp-4")
    )
    data = mcp_eval.load_kept(directory)
    kept = {o.get("id", o.get("question")): o for o in data["outcomes"]}
    questions = suite.build_questions()
    if len(kept) != len(data["outcomes"]) or set(kept) != {q.id for q in questions}:
        raise ValueError("MCP unit mismatch")
    model = llm.model_for("primary")
    expect = run.replay_digests(
        [model], {}, finance_run.HISTORY_DIR if finance else None
    )
    async with Client(build_server(None)) as client:
        specs = mcp_eval.tool_specs(await client.list_tools())
        system = mcp_eval.system_with(suite.SYSTEM, client.instructions)
    if finance:
        await check_outputs(directory)
    for q in questions:
        one = kept[q.id]
        path = run.cassette_path(model, q.id, root, mcp_eval.STAGE)
        tools = Tools(one["exchange"]["calls"])
        model_health.reset()
        llm._digests.clear()
        llm._client = ReplayClient(Cassette.load(path), expect_digests=expect)
        result = await mcp_eval.converse(tools, q.text, specs, "primary", system)
        if (
            tools.remaining
            or result.calls != one["exchange"]["calls"]
            or result.turns != one["turns"]
            or result.error != one["error"]
            or result.answer != one["answer"]
        ):
            raise ValueError(f"exchange mismatch {q.id}")
        observer.finished(q.id, dict(turns=result.turns), result.error or "answered")
    return mcp_eval.main(
        [
            "--pack",
            "finance" if finance else "medical",
            "--rescore",
            str(directory),
            "--out",
            str(out),
        ]
    )


class FolderAPI:
    def __init__(self, records, names):
        self.rows = []
        self.records = {}
        by_name = {Path(d["file"]).name: i for i, d in documents().items()}
        for index, (id_, name) in enumerate(names.items()):
            data = records[by_name[name]]
            self.rows.append(
                dict(
                    document_id=id_,
                    original_name=name,
                    domain="finance",
                    status=data["status"],
                    uploaded_at=index,
                )
            )
            record = data["record"]
            record["document"]["document_id"] = id_
            self.records[id_] = record

    async def get(self, path, *, tool):
        if path.endswith("/documents"):
            return {"documents": self.rows[::-1]}
        return {"record": self.records[path.split("/")[2]]}


async def check_outputs(directory):
    """Rebuild the original synthetic API inputs, preserving listing order and ids."""
    outcomes = mcp_eval.load_kept(directory)["outcomes"]
    statuses = {
        d["original_name"]: d["status"]
        for q in outcomes
        for c in q["exchange"]["calls"]
        if c["name"] == "list_invoices"
        for d in c["structured"]["result"]["documents"]
    }
    records = {
        i: dict(
            record=answer_key(i).model_dump(mode="json"),
            status=statuses.get(Path(d["file"]).name, "checks_passed"),
        )
        for i, d in documents().items()
    }
    n = 0
    for outcome in outcomes:
        ex = outcome["exchange"]
        async with Client(build_server(FolderAPI(records, ex["names"]))) as client:
            for call in ex["calls"]:
                if call["name"] in (
                    "list_invoices",
                    "find_invoice_values",
                    "spend_over_time",
                ):
                    actual = await client.call_tool(call["name"], call["arguments"])
                    n += 1
                    if (
                        actual.is_error == call["ok"]
                        or actual.content[0].text != call["text"]
                        or actual.structured_content != call["structured"]
                    ):
                        raise ValueError(
                            f"{outcome['id']}: {call['name']} serialized result changed"
                        )
    if not n:
        raise ValueError("no folder tool exchanges")
    print(f"Verified {n} current folder tool responses")
