// src/components/SummaryView.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { isTransient, pollDelay } from "../api/client.js";
import { shouldReload } from "../api/reload.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import ApiErrorNotice from "./ApiErrorNotice.jsx";
import HtmlFrame from "./HtmlFrame.jsx";
import PrintButton from "./PrintButton.jsx";
import { citeLink } from "../record/recordView.js";

// A case's summary page: a patient's or a folder's, built from its
// processed documents by its pack. `api` reads the owner (for its name),
// reads and starts the summary and reads its print layout; `words` holds
// the page's wording, so a patient's page reads as it always has.
function SummaryView({ id, api, words }) {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [owner, setOwner] = useState(null);
  const [summary, setSummary] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null); // starting a build failed
  const [loadError, setLoadError] = useState(null); // the summary couldn't be read
  const [starting, setStarting] = useState(false);
  const [printing, setPrinting] = useState(false);
  // The patient the page shows now: a read made for another (the page moved
  // to another patient while it was out) is dropped.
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
    api.fetchOwner(id).then(setOwner).catch(() => {}); // loadSummary reports errors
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

  return (
    <div className="bg-surface rounded-lg border border-line shadow-card p-6">
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-xl font-semibold">
          {words.title}{owner && <span className="text-faint font-normal">: {words.ownerName(owner)}</span>}
        </h1>
        <Link
          to={words.ownerPath}
          className="text-sm text-muted hover:text-fg hover:underline"
        >
          &larr; {words.back}
        </Link>
      </div>

      {loading ? (
        <p className="text-muted">Loading {words.title.toLowerCase()}...</p>
      ) : (
        <>
          <div className="flex items-center justify-between mb-4">
            <p className="text-sm text-faint">
              {summary?.updated_at && status !== "none"
                ? `Last updated ${new Date(summary.updated_at).toLocaleString()}`
                : "Combines every processed document into one summary."}
            </p>
            <span className="flex items-start gap-2">
              {summary?.insights_html && (
                <PrintButton
                  load={() => api.fetchPrint(id)}
                  title={words.title}
                  onBusyChange={setPrinting}
                />
              )}
              <button
                onClick={handleGenerate}
                hidden={!can(user, PERM.summaryGenerate)}
                disabled={processing || starting || !summary}
                className="px-4 py-1.5 text-sm rounded-md bg-primary text-on-primary hover:bg-primary-hover disabled:opacity-60"
              >
                {processing
                  ? "Generating..."
                  : status === "none"
                    ? "Generate summary"
                    : "Regenerate"}
              </button>
            </span>
          </div>

          <ApiErrorNotice error={error} backTo={words.listPath} />
          <ApiErrorNotice error={loadError} backTo={words.listPath} />

          {processing && (
            <div className="mb-4 text-sm bg-warning-soft border border-warning-line rounded-md px-3 py-2 text-warning">
              Generating the summary from all processed documents. The page
              updates by itself; on a CPU this can take several minutes.
            </div>
          )}

          {status === "failed" && (
            <div className="mb-4 text-sm bg-danger-soft border border-danger-line rounded-md px-3 py-2 text-danger">
              Summary generation failed: {summary.error_message || "Unknown error."}
            </div>
          )}

          {summary?.insights_html ? (
            <HtmlFrame
              html={summary.insights_html}
              title={words.title}
              onCite={(cite) => {
                // A source reference opens its document at the cited lines.
                const path = citeLink(cite);
                if (path) navigate(path);
              }}
            />
          ) : (
            summary && !processing && (
              <div className="text-center py-12 bg-subtle rounded-lg border border-dashed border-line">
                <p className="text-faint">No {words.title.toLowerCase()} generated yet.</p>
              </div>
            )
          )}
        </>
      )}
    </div>
  );
}

export default SummaryView;
