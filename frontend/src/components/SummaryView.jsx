// src/components/SummaryView.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { fetchFolderSummary, fetchFolderSummaryPrint, isTransient, pollDelay, triggerFolderSummary } from "../api/client.js";
import { shouldReload } from "../api/reload.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";
import HtmlFrame from "./HtmlFrame.jsx";
import PrintButton from "./PrintButton.jsx";
import TraceLink from "./TraceLink.jsx";
import { citeLink } from "../record/recordView.js";
import Button from "../ui/Button.jsx";
import { EmptyState, Notice, Skeleton } from "../ui/Card.jsx";

const API = { fetch: fetchFolderSummary, trigger: triggerFolderSummary, fetchPrint: fetchFolderSummaryPrint };

// A patient's or vendor's folder summary, the Summary tab of its page:
// built by the folder's pack from its processed documents, every value
// citing its page and lines. It is kept while a new one is built, and a
// move or delete that changes the folder clears it until it is rebuilt.
// See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
function SummaryView({ id, title, api = API }) {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null); // starting a build failed
  const [loadError, setLoadError] = useState(null); // the summary couldn't be read
  const [starting, setStarting] = useState(false);
  const [printing, setPrinting] = useState(false);
  // The folder the page shows now: a read made for another (the page moved
  // to another folder while it was out) is dropped.
  const shown = useRef(id);
  shown.current = id;
  // When the summary was last read, and whether a read is out.
  const lastLoad = useRef(null);
  const reading = useRef(false);

  const showSummary = useCallback((data) => {
    setSummary(data);
    setLoadError(null);
  }, []);

  const loadSummary = useCallback(async () => {
    const asked = id;
    lastLoad.current = Date.now();
    reading.current = true;
    try {
      const data = await api.fetch(asked);
      if (shown.current === asked) showSummary(data);
    } catch (err) {
      if (shown.current === asked) setLoadError(err);
    } finally {
      reading.current = false;
      if (shown.current === asked) setLoading(false);
    }
  }, [id, api, showSummary]);

  useEffect(() => {
    loadSummary();
  }, [id, api, loadSummary]);

  // Keep checking while a summary is being generated, or couldn't be read
  // (one may be being generated): a background poll (it
  // doesn't keep the session alive), less often as it goes on, and kept
  // going through a transient error.
  const [polls, setPolls] = useState(0);
  const building = summary?.status === "processing";
  const checking = building || (loadError !== null && isTransient(loadError));
  useEffect(() => {
    if (!checking) return;
    let cancelled = false;
    const timer = setTimeout(async () => {
      try {
        const data = await api.fetch(id, { background: true });
        if (!cancelled) showSummary(data);
      } catch (err) {
        if (!isTransient(err)) {
          if (!cancelled) setLoadError(err);
          return;
        }
      }
      if (!cancelled) setPolls((n) => n + 1);
    }, pollDelay(polls));
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [id, api, checking, polls, showSummary]);

  // Read the summary again, quietly, when the page comes back into view: a
  // document may have been deleted or added meanwhile (another tab, another
  // person, the desktop). The summary shown stays until the new one is
  // read, and nothing is read while the page is loading, polling, starting
  // a build or preparing a print (shouldReload).
  const busy = loading || checking || starting || printing;
  useEffect(() => {
    const check = async () => {
      const visible = document.visibilityState === "visible";
      if (!shouldReload({ visible, busy: busy || reading.current, lastLoad: lastLoad.current, now: Date.now() })) {
        return;
      }
      const asked = id;
      lastLoad.current = Date.now();
      reading.current = true;
      try {
        const data = await api.fetch(asked, { background: true });
        if (shown.current === asked) showSummary(data);
      } catch (err) {
        // A passing failure keeps the summary shown; a refusal is reported.
        if (shown.current === asked && !isTransient(err)) setLoadError(err);
      } finally {
        reading.current = false;
      }
    };
    document.addEventListener("visibilitychange", check);
    window.addEventListener("focus", check);
    return () => {
      document.removeEventListener("visibilitychange", check);
      window.removeEventListener("focus", check);
    };
  }, [id, api, busy, showSummary]);

  async function handleGenerate() {
    setStarting(true);
    setError(null);
    try {
      await api.trigger(id);
      setPolls(0); // a new build: poll often again
      // Accepted, so it is being generated whether or not the next read works.
      setSummary((s) => ({ ...s, status: "processing" }));
      await loadSummary();
    } catch (err) {
      setError(err);
    } finally {
      setStarting(false);
    }
  }

  const status = summary?.status || "none";
  const processing = status === "processing";

  if (loading) {
    return (
      <div className="flex flex-col gap-3 p-4" aria-busy="true">
        <Skeleton className="h-4 w-1/3" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted">
          {summary?.updated_at && status !== "none"
            ? `Last updated ${new Date(summary.updated_at).toLocaleString()}`
            : "Combines every processed document in this folder into one page."}
          <TraceLink traceId={summary?.trace_id} className="ml-2" />
        </p>
        <span className="flex items-start gap-2">
          {summary?.insights_html && <PrintButton load={() => api.fetchPrint(id)} title={title} onBusyChange={setPrinting} />}
          {can(user, PERM.summaryGenerate) && (
            <Button variant="primary" size="sm" onClick={handleGenerate} loading={processing || starting} disabled={!summary}>
              {processing ? "Building…" : status === "none" ? "Build summary" : "Rebuild"}
            </Button>
          )}
        </span>
      </div>

      <ApiErrorNotice error={error} />
      <ApiErrorNotice error={loadError} />

      {processing && (
        <Notice tone="warning" title="Building the summary">
          From every processed document in the folder. The page updates by itself; on a CPU this can take several minutes.
        </Notice>
      )}
      {status === "failed" && (
        <Notice tone="danger" title="The summary could not be built">
          {summary.error_message || "Unknown error."}
        </Notice>
      )}

      {summary?.insights_html ? (
        <HtmlFrame
          html={summary.insights_html}
          title={title}
          onCite={(cite) => {
            // A source reference opens its document at the cited lines.
            const path = citeLink(cite);
            if (path) navigate(path);
          }}
        />
      ) : (
        summary &&
        !processing &&
        status !== "failed" && (
          <EmptyState icon="inbox" title={status === "none" ? "No summary yet" : "The summary is out of date"}>
            {status === "none"
              ? "Build one to see this folder's documents on one page."
              : "A document was added, moved or deleted since it was built. Rebuild it."}
          </EmptyState>
        )
      )}
    </div>
  );
}

export default SummaryView;
