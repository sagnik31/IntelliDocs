// src/components/ReplayCommand.jsx
//
// A step's replay. On a document's trace (documentId given) a Replay
// button asks the AI service to run it in the worker's turn, one at a time
// and never beside a document, and shows the comparison beside the step;
// nothing is written to the database. The command is still shown, to copy
// and run from scripts/src (the installed app has `intellidocs.exe replay
// <step_id>`). Admins' run pages pass no documentId and show only the
// command. See docs/adr/0006-durable-traceable-runs.md.
import React, { useEffect, useState } from "react";
import { fetchReplay, isTransient, startReplay } from "../api/client.js";
import { notReplayableReason, replayResultLine, replayStatusLine } from "../record/trace.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";

const POLL_MS = 3000;

function ReplayResult({ documentId, stepId }) {
  const [state, setState] = useState(null);
  const [polls, setPolls] = useState(0);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  const going = state?.status === "queued" || state?.status === "running";
  useEffect(() => {
    if (!going) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const next = await fetchReplay(documentId, stepId, { background: true });
        if (!cancelled) setState(next);
      } catch (err) {
        if (!isTransient(err)) {
          // Stop waiting, so Replay can be pressed again beside the error.
          if (!cancelled) {
            setError(err);
            setState(null);
          }
          return;
        }
      }
      if (!cancelled) setPolls((n) => n + 1);
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [documentId, stepId, going, polls]);

  async function replay() {
    setBusy(true);
    setError(null);
    try {
      setState(await startReplay(documentId, stepId));
      setPolls(0);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const result = state?.status === "done" ? state.result : null;
  const line = replayStatusLine(state);
  return (
    <span className="block mt-1">
      <button
        type="button"
        onClick={replay}
        disabled={busy || going}
        className="px-2 py-0.5 rounded bg-slate-800 text-white disabled:opacity-60"
      >
        {result ? "Replay again" : "Replay"}
      </button>
      {line && <span className="ml-2 text-slate-600">{line}</span>}
      <ApiErrorNotice error={error} />
      {result && (
        <span className="block mt-1">
          <span className="block text-slate-700">{replayResultLine(result)}</span>
          {!result.same && (
            <pre className="mt-1 max-h-80 overflow-auto bg-slate-50 border rounded p-2 whitespace-pre-wrap">
              {(result.diff || []).join("\n")}
            </pre>
          )}
        </span>
      )}
    </span>
  );
}

function ReplayCommand({ step, documentId }) {
  const [copied, setCopied] = useState(false);

  if (!step.replay_command) {
    return (
      <span className="text-slate-400" title={notReplayableReason(step)}>
        not replayable
      </span>
    );
  }

  function copy() {
    navigator.clipboard
      ?.writeText(step.replay_command)
      .then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      })
      .catch(() => setCopied(false));
  }

  return (
    <>
      <span className="inline-flex items-center gap-1">
        <code className="font-mono bg-slate-100 px-1 rounded select-all break-all">{step.replay_command}</code>
        <button type="button" onClick={copy} className="text-blue-600 hover:underline whitespace-nowrap">
          {copied ? "Copied" : "Copy"}
        </button>
      </span>
      {documentId && <ReplayResult documentId={documentId} stepId={step.step_id} />}
    </>
  );
}

export default ReplayCommand;
