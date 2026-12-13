import { test } from "node:test";
import assert from "node:assert/strict";
import { codeLine, findingLine, notReplayableReason, pretty, promptOf, replayResultLine, replayStatusLine, runLine, tokenLine } from "./trace.js";

const run = {
  started_at: "2026-11-16T09:00:00Z",
  ended_at: "2026-11-16T09:03:05Z",
  end_state: "needs_review",
  steps: 5,
  failed_steps: 1,
};

test("a run's line gives its end, steps, failures and length", () => {
  const line = runLine(run);
  assert.ok(line.endsWith(" · needs review · 5 steps · 1 failed · 3 min 05 s"), line);
  assert.ok(runLine({ ...run, end_state: null, ended_at: null, failed_steps: 0 }).endsWith("still running · 5 steps"));
  assert.ok(runLine({ ...run, end_state: "stopped" }).includes(" · stopped by a person · "));
});

test("the code a run came from says when it had uncommitted changes", () => {
  assert.equal(codeLine({ code_version: "abc123", code_dirty: false }), "abc123");
  assert.equal(codeLine({ code_version: "abc123", code_dirty: true }), "abc123 (uncommitted changes)");
  assert.equal(codeLine({ code_version: null }), "unknown");
});

test("stored JSON is shown indented, and nothing for none", () => {
  assert.equal(pretty({ page: 1 }), '{\n  "page": 1\n}');
  assert.equal(pretty(null), "");
  assert.equal(pretty([]), "");
});

test("a reviewer's finding keeps its message", () => {
  assert.equal(
    findingLine({ validator: "source_text", severity: "error", item_id: "obs-1", field: "value_text",
                  message: "value 10.4 not on line 8" }),
    "source text (error) on obs-1, value_text: value 10.4 not on line 8"
  );
  assert.equal(findingLine({ validator: "coverage", severity: "info" }), "coverage (info)");
});

test("tokens read in and out, and nothing when no model ran", () => {
  assert.equal(tokenLine({ prompt_tokens: 1200, completion_tokens: 340 }), "1200 in / 340 out");
  assert.equal(tokenLine({ prompt_tokens: null, completion_tokens: null }), "");
});

test("a step's prompt comes from the trace's prompts by hash", () => {
  const prompts = { "sha256:b": { name: "extract_page", text: "Read the page." } };
  assert.deepEqual(promptOf({ prompt_hash: "sha256:b", prompt_name: "extract_page+repair_parse" }, prompts), {
    name: "extract_page+repair_parse",
    text: "Read the page.",
  });
  assert.equal(promptOf({ prompt_hash: "sha256:c" }, prompts), null);
  assert.equal(promptOf({ prompt_hash: null }, prompts), null);
});

test("a step without a replay command says why", () => {
  assert.equal(notReplayableReason({ node: "validate", status: "ok" }), "Only model steps can be replayed.");
  assert.equal(notReplayableReason({ node: "parse", status: "running" }), "The step is still running.");
  assert.match(notReplayableReason({ node: "repair", status: "ok" }), /used tools/);
});

test("a replay's state reads as a line, and its result as a heading", () => {
  assert.equal(replayStatusLine(null), "");
  assert.match(replayStatusLine({ status: "queued", waiting_for_document: true }), /a document is being read/);
  assert.equal(replayStatusLine({ status: "queued", ahead: 2 }), "Waiting for 2 earlier replays.");
  assert.equal(replayStatusLine({ status: "queued", ahead: 0 }), "Waiting to start.");
  assert.match(replayStatusLine({ status: "running" }), /^Replaying/);
  assert.equal(replayStatusLine({ status: "failed", error: "the step is still running" }), "Couldn't replay: the step is still running.");
  assert.equal(replayStatusLine({ status: "done" }), "");
  assert.equal(
    replayResultLine({ stored_model: "qwen3.5:4b", models: ["gemma4:e2b"], prompt_current: false, same: false }),
    "Stored model qwen3.5:4b; replayed on gemma4:e2b. The prompt has changed in the prompt files since. The reply differs:"
  );
  assert.match(replayResultLine({ stored_model: "m", models: ["m"], prompt_current: true, same: true }), /same\.$/);
});
