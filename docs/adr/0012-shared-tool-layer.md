# 0012. One set of read-only tools serves repair, chat and MCP, and every answer carries its citation

Accepted 2026-11-15.

## Context

Three things read a processed document through tools: the model repairing a parse, the in-app chat, and outside clients such as an IDE. Separate tools would drift apart, and what the evals measured would not be what a client got. An MCP server is also an easy way to leak data, because one that reads the database directly skips every permission and the audit log.

## Decision

1. **Each tool is defined once,** with a typed input, a typed output and a description written for a model. Repair and chat call it in process, and the MCP server serves the same definition.
2. **No value without its citation.** Every entry a tool returns names its document, page and lines.
3. **Read-only.** No tool changes, sends or deletes anything.
4. **The MCP server goes through the Go API, never the database.** It logs in as an ordinary reviewer, so that account's permissions, organisation and audit log apply.
5. **One audit row per read, naming the tool.**
6. **Synthetic data only over MCP.** What a tool returns goes to the client's own model, which may run in a cloud. The server starts only in development, and asks the API to confirm that it is one.
7. **Measured by a real client.** An eval gives a model the server and scores its answers and citations.

## Alternatives rejected

- **An MCP server that reads Postgres.** Quicker to build, and it sees every organisation with no audit.
- **Separate tools for each use.** Limits and citation formats would drift.
- **A special token or service account.** An ordinary account can be disabled like any other, and needs nothing new in the API.
- **One audit row per session.** A session can read many documents.
- **Citations as an optional extra field.** A client's model drops what it isn't made to keep.

## Consequences

- A fix to a tool reaches repair, chat and MCP at once.
- The desktop app can't be used as an MCP server, by design.
- An outside client may still ignore a citation. Only the in-app chat has an answer check.
- Each call reads the whole record, which is fine for a few pages on a local API.
- **Revisit when** a tool needs to write, or a client with a local model needs real documents.

More: [the MCP server](../api.md#mcp-server), [MCP evals](../evals/mcp.md).
