// src/pages/InsightPage.jsx
import React, { useEffect, useRef, useState } from "react";
import { useParams, useSearchParams, Link } from "react-router";
import {
  completeAudit,
  fetchDocument,
  fetchDocumentPrint,
  fetchDocumentRecord,
  getInsight,
  isTransient,
  pollDelay,
  reprocessDocument,
  reviewDocument,
  signOffDocument,
  triggerInsightGeneration,
} from "../api/client.js";
import { useAuth } from "../auth/context.js";
import { PERM, can } from "../auth/permissions.js";
import {
  auditProgress,
  awaitsSignOff,
  flaggedCount,
  insightNotice,
  isPdfName,
  pageStatus,
  reprocessQuestion,
  statusAfterReview,
} from "../record/review.js";
import OriginalFile from "../components/OriginalFile.jsx";
import ProcessingPanel from "../components/ProcessingPanel.jsx";
import TracePanel from "../components/TracePanel.jsx";
import ApiErrorNotice from "../components/ApiErrorNotice.jsx";
import DomainBanner from "../components/DomainBanner.jsx";
import ChatPanel from "../components/ChatPanel.jsx";
import HtmlFrame from "../components/HtmlFrame.jsx";
import PrintButton from "../components/PrintButton.jsx";
import InvoiceRecordView from "../components/InvoiceRecordView.jsx";
import RecordView from "../components/RecordView.jsx";
import { chatOwner, chatShown, ownerLink, reviewerWord, signOffOffered, valueList, valueListShown } from "../record/cases.js";
import { citationFromQuery, reviewedRecordOf } from "../record/recordView.js";

// How often to check a document that is still being processed.
function InsightPage() {
  const { id } = useParams();
  const [loading, setLoading] = useState(true);
  const [insight, setInsight] = useState("");
  const [status, setStatus] = useState("checking");
  // An ApiError (with its status), or null.
  const [error, setError] = useState(null);
  const [failure, setFailure] = useState("");
  // The document: its name and its patient, for the way back.
  const [doc, setDoc] = useState(null);
  // Bumped by Retry to restart the polling loop.
  const [attempt, setAttempt] = useState(0);
  // The structured record, once the document is processed; its loading error.
  const [record, setRecord] = useState(null);
  const [recordUpdatedAt, setRecordUpdatedAt] = useState(null);
  const [recordError, setRecordError] = useState(null);
  // A 404 for the record: the pipeline stored none, so nothing is shown
  // and reprocessing discards no reviews.
  const [noRecord, setNoRecord] = useState(false);
  // Review mode shows the confirm and correct controls; a clinician with
  // review.write turns it on. Bumped by a saved review to reload.
  const { user } = useAuth();
  const canReview = can(user, PERM.reviewWrite);
  const canReprocess = can(user, PERM.documentReprocess);
  const [reviewing, setReviewing] = useState(searchParamsHasReview());
  const [reviewed, setReviewed] = useState(0);
  // True while a review is being saved, and then while the values it
  // changed are read again: every review control waits, so a clinician
  // never reviews or signs off values older than the ones on record.
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  // An audit sample: a verified document a clinician checks value by
  // value, then marks finished. Audit mode comes from the record's own
  // audit state (null when no audit is open), so it shows however the
  // document was opened, and each load says which values are left.
  const [audit, setAudit] = useState(null);
  const [auditError, setAuditError] = useState(null);
  const [auditDone, setAuditDone] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [signingOff, setSigningOff] = useState(false);
  const [signOffError, setSignOffError] = useState(null);
  const busy = saving || refreshing || finishing || signingOff;
  // Counts the requests for the page's HTML after a review, so that only
  // the latest one is shown.
  const htmlRequest = useRef(0);
  // The Insight HTML after a review: "current", "updating" or "failed".
  const [insightState, setInsightState] = useState("current");
  const auditing = audit !== null && !auditDone;
  const auditLeft = audit?.unreviewed?.length ?? 0;
  // The original upload beside the transcription; always on in review mode.
  const [showOriginal, setShowOriginal] = useState(false);
  // A link from the patient summary names the lines to show (?page=&lines=).
  const [searchParams] = useSearchParams();
  const linkedCitation = citationFromQuery(searchParams);

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    fetchDocument(id)
      .then((d) => !cancelled && setDoc(d))
      .catch(() => {}); // the insight request below reports the error
    return () => {
      cancelled = true;
    };
  }, [id]);

  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    let timer;

    htmlRequest.current += 1;
    setInsightState("current");
    setLoading(true);
    setError(null);
    setFailure("");
    setInsight("");
    setStatus("checking");

    // Every check after the first is a background poll: it doesn't keep
    // the session alive, comes less often as it goes on, and carries on
    // through a transient error (the first check's is shown meanwhile).
    let polls = 0;
    let requested = false;
    const again = () => {
      timer = setTimeout(() => check(false), pollDelay(polls));
      polls += 1;
    };

    async function check(isFirstCheck) {
      try {
        const data = await getInsight(id, { background: !isFirstCheck });
        if (cancelled) return;
        setError(null);

        if (pageStatus(data?.status) && data.insights_html) {
          setInsight(data.insights_html);
          setStatus(pageStatus(data.status));
        } else if (data?.status === "failed") {
          setFailure(data.error_message || "Unknown error.");
          setStatus("failed");
        } else {
          // Processing normally starts at upload. If no job exists (for
          // example, the AI service was down then), request one once.
          if (data?.status === "not_started" && !requested) {
            await triggerInsightGeneration(id);
            requested = true;
          }
          if (cancelled) return;
          setStatus("generating");
          again();
        }
      } catch (err) {
        console.error(err);
        if (cancelled) return;
        if (isTransient(err)) again();
        if (isFirstCheck || !isTransient(err)) setError(err);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    check(true);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [id, attempt]);

  // Load the record when the document is processed. A 404 means the
  // pipeline stored none (it can't happen for a finished document, but the
  // page then shows the insight alone).
  const processed = status === "ready" || status === "needs_review" || status === "checks_passed";
  // Another document, or a new run of this one: drop the old record and
  // its audit.
  useEffect(() => {
    setRecord(null);
    setRecordUpdatedAt(null);
    setNoRecord(false);
    setAudit(null);
    setAuditDone(false);
    setAuditError(null);
    setSignOffError(null);
    setRefreshing(false);
  }, [id, attempt]);
  // A reload after a review keeps the list on screen until the new record
  // arrives, so the scroll position, the selected source and any open
  // correction stay where they were.
  useEffect(() => {
    if (!id || !processed) return undefined;
    let cancelled = false;
    setRecordError(null);
    fetchDocumentRecord(id)
      .then((data) => {
        if (cancelled) return;
        // The reviewed view, never the stored record: after a correction
        // the stored one still holds the misread value and its flag.
        const view = reviewedRecordOf(data);
        if (!view) throw new Error("The record came back without its reviewed values.");
        setRecord(view);
        setRecordUpdatedAt(data.updated_at);
        setAudit(data.audit ?? null);
        setRefreshing(false);
      })
      .catch((err) => {
        if (cancelled) return;
        if (err?.status !== 404 || reviewed > 0) setRecordError(err);
        else setNoRecord(true);
      });
    return () => {
      cancelled = true;
    };
  }, [id, processed, attempt, reviewed]);

  // Save one review, then load the record and the page again. Only the
  // save itself can fail the review: a ReviewFindings error is left to the
  // controls to show, and once the save is done a failed refresh of the
  // page is not reported as a failed save.
  async function handleReview(review, { acceptFindings }) {
    setSaving(true);
    try {
      const result = await reviewDocument(id, review, { recordUpdatedAt, acceptFindings });
      setStatus(statusAfterReview(result, status));
      setRefreshing(true); // until the record loads again
    } finally {
      setSaving(false);
    }
    setReviewed((n) => n + 1);
    reloadInsight();
  }

  // Read the page's HTML again after a review. Until the latest read brings
  // it, the panel shows a notice instead of the HTML from before.
  function reloadInsight() {
    htmlRequest.current += 1;
    const request = htmlRequest.current;
    setInsightState("updating");
    getInsight(id)
      .then((data) => {
        if (request !== htmlRequest.current) return;
        if (data?.insights_html) {
          setInsight(data.insights_html);
          setInsightState("current");
        } else {
          setInsightState("failed");
        }
      })
      .catch((err) => {
        console.error(err);
        if (request === htmlRequest.current) setInsightState("failed");
      });
  }

  const notice = insightNotice(insightState);

  async function handleFinishAudit() {
    setAuditError(null);
    setFinishing(true);
    try {
      await completeAudit(id);
      setAuditDone(true);
      setStatus("ready"); // finishing the audit signs the document off
    } catch (err) {
      setAuditError(err);
    } finally {
      setFinishing(false);
    }
  }

  // A document is verified only by a clinician's sign-off, once it passed
  // every check or its flagged values are reviewed (docs/adr/0013-model-choice-after-the-first-live-evals.md),
  // which is of the record on screen: the button waits for it to load.
  async function handleSignOff() {
    setSignOffError(null);
    setSigningOff(true);
    try {
      await signOffDocument(id, { recordUpdatedAt });
      setStatus("ready");
    } catch (err) {
      setSignOffError(err);
    } finally {
      setSigningOff(false);
    }
  }

  async function handleReprocess() {
    if (!window.confirm(reprocessQuestion(record, noRecord ? { status: 404 } : recordError))) return;
    setError(null);
    try {
      await reprocessDocument(id);
      setAttempt((n) => n + 1);
    } catch (err) {
      console.error(err);
      setError(err);
    }
  }

  async function handleRetry() {
    setError(null);
    try {
      await triggerInsightGeneration(id);
      setAttempt((n) => n + 1);
    } catch (err) {
      console.error(err);
      setError(err);
    }
  }

  // Each pack lists its own values for review: a medical record's items,
  // or an invoice's parts (docs/adr/0018-domain-packs.md).
  const list = valueList(doc);
  const reviewer = reviewerWord(doc);
  const ValueList = list === "invoice" ? InvoiceRecordView : RecordView;
  const signOffButton = canReview && !auditing && signOffOffered(doc, status, record) && (
    <div className="mt-2">
      <button
        type="button"
        onClick={handleSignOff}
        disabled={busy}
        className="rounded px-3 py-1 border font-medium bg-surface text-success border-success-line disabled:opacity-50"
      >
        Sign off as verified
      </button>
    </div>
  );

  return (
    <div className="bg-surface rounded-lg border border-line shadow-card p-6">
      <div className="flex items-start justify-between gap-4 mb-2">
        <h1 className="text-xl font-semibold">{doc?.original_name || "Document"}</h1>
        {processed && record && <PrintButton load={() => fetchDocumentPrint(id)} title="Document" />}
      </div>
      <p className="text-sm text-muted mb-4">
        {doc?.uploaded_by_name && <>Uploaded by {doc.uploaded_by_name} · </>}
        Document ID: <span className="font-mono">{id}</span>
      </p>

      {loading && (
        <p className="text-sm text-muted">Checking for insights…</p>
      )}

      <ApiErrorNotice error={error} />

      {doc && !doc.patient_id && !doc.case_id && (
        <DomainBanner documentId={id} status={status === "generating" ? "processing" : status} onChanged={() => setAttempt((n) => n + 1)} />
      )}

      {!loading && !error && status === "needs_review" && valueListShown(doc) && (
        <div className="mb-4 text-sm bg-warning-soft border border-warning-line rounded-md px-3 py-2 text-warning">
          Some values in this document were flagged for review by {reviewer}.
          Check them against the source document before relying on them.
          {record && list && <> {flaggedCount(record)} still await review.</>}
          {list && awaitsSignOff(status, record) && (
            <>
              {" "}
              It is not verified until {reviewer} signs it off: the values nothing flagged may be wrong
              too, so read all of it against the source document first.
            </>
          )}
          {signOffButton}
        </div>
      )}

      {!loading && !error && status === "checks_passed" && (
        <div className="mb-4 text-sm bg-info-soft border border-info-line rounded-md px-3 py-2 text-info">
          Every value in this document passed its checks, and it needs no sign-off, but no person has read
          it: the models have not yet passed the safety gate, and the first evaluations found wrong values
          that passed every check. Read it against the source document before relying on it.
          {signOffButton && " Once you have, you can sign it off as verified."}
          {signOffButton}
        </div>
      )}
      <ApiErrorNotice error={signOffError} />

      {!loading && !error && processed && canReview && record && list && (
        <div className="mb-4 flex items-center gap-3 text-sm">
          <button
            type="button"
            onClick={() => setReviewing((r) => !r)}
            aria-pressed={reviewing}
            className={`rounded px-3 py-1 border font-medium ${
              reviewing ? "bg-primary text-on-primary border-primary" : "bg-surface text-link border-info-line"
            }`}
          >
            {reviewing ? "Done reviewing" : "Review this document"}
          </button>
          {reviewing && (
            <span className="text-muted">
              Confirm each value that matches the original, or correct it. What was read is kept beside
              every correction.
            </span>
          )}
          {auditing && (
            <button
              type="button"
              onClick={handleFinishAudit}
              disabled={auditLeft > 0 || busy}
              className="rounded px-3 py-1 border font-medium bg-surface text-success border-success-line disabled:opacity-50"
            >
              Finish audit
            </button>
          )}
        </div>
      )}

      {auditing && (
        <p className="mb-4 text-sm bg-info-soft border border-info-line rounded-md px-3 py-2 text-info">
          This document passed every check and is an audit sample: a share of such runs is set aside, by a
          fixed rule on the run, to measure what the checks let through. Check every value against the original:
          confirm each one that matches and correct any that are wrong. The audit can be finished once every
          value is confirmed or corrected, which also signs it off.{" "}
          <strong>{auditProgress(audit)}</strong>
        </p>
      )}
      {auditDone && (
        <p className="mb-4 text-sm bg-success-soft border border-success-line rounded-md px-3 py-2 text-success">
          Audit finished. The document is verified and has left the review queue.
        </p>
      )}
      <ApiErrorNotice error={auditError} />

      {!loading && !error && processed && (
        <div className="mb-4">
          <h2 className="text-sm font-semibold text-fg mb-2">
            Insight
          </h2>
          {notice.showHtml ? (
            <div className="bg-subtle border border-line rounded-md">
              <HtmlFrame html={insight} title="Document insight" />
            </div>
          ) : (
            <p className="text-sm text-warning bg-warning-soft border border-warning-line rounded-md px-3 py-2">
              {notice.text}
              {notice.retry && (
                <>
                  {" "}
                  <button type="button" onClick={reloadInsight} className="text-link hover:underline font-medium">
                    Load it again
                  </button>
                </>
              )}
            </p>
          )}
          {/* Not while reviewing: a new run discards the reviews. Not
              before the record has loaded or failed to: the question
              counts the reviews it discards. */}
          {canReprocess && !reviewing && (
            <button
              type="button"
              onClick={handleReprocess}
              disabled={busy || (!record && !recordError && !noRecord)}
              className="mt-2 text-sm text-link hover:underline font-medium disabled:opacity-50"
            >
              Reprocess
            </button>
          )}
        </div>
      )}

      {!loading && !error && processed && !list && (
        <div className="mb-4">
          <button
            type="button"
            onClick={() => setShowOriginal((v) => !v)}
            aria-pressed={showOriginal}
            className="text-sm text-link hover:underline"
          >
            {showOriginal ? "Hide the original" : "Show the original upload"}
          </button>
          {showOriginal && <OriginalFile documentId={id} isPdf={isPdfName(doc?.original_name)} page={1} />}
        </div>
      )}

      {!loading && !error && processed && list && (
        <div className="mb-4">
          <div className="flex items-center justify-between mb-2">
            <h2 className="text-sm font-semibold text-fg">Values and where they are printed</h2>
            {!reviewing && (
              <button
                type="button"
                onClick={() => setShowOriginal((v) => !v)}
                aria-pressed={showOriginal}
                className="text-sm text-link hover:underline"
              >
                {showOriginal ? "Hide the original" : "Show the original upload"}
              </button>
            )}
          </div>
          <ApiErrorNotice error={recordError} />
          {recordError && refreshing && (
            <p className="mb-2 text-sm text-warning">
              The review was saved, but these values are from before it.{" "}
              <button
                type="button"
                onClick={() => setReviewed((n) => n + 1)}
                className="text-link hover:underline font-medium"
              >
                Load the values again
              </button>
            </p>
          )}
          {!record && !recordError && !noRecord && <p className="text-sm text-muted">Loading the record…</p>}
          {record && (
            // Keyed by the link, so following another source link to this
            // page selects its lines.
            <ValueList
              key={searchParams.toString()}
              record={record}
              initialCitation={linkedCitation}
              onReview={reviewing && canReview ? handleReview : undefined}
              saving={busy}
              audit={auditing ? audit : null}
              sourceSlot={
                reviewing || showOriginal
                  ? (page) => <OriginalFile documentId={id} isPdf={isPdfName(doc?.original_name)} page={page} />
                  : undefined
              }
            />
          )}
        </div>
      )}

      {!loading && !error && status === "failed" && (
        <div className="mb-4 text-sm bg-danger-soft border border-danger-line rounded-md px-3 py-2 text-danger">
          <p>Insight generation failed: {failure}</p>
          <button
            onClick={handleRetry}
            className="mt-1 text-link hover:underline font-medium"
          >
            Retry
          </button>
        </div>
      )}

      {!loading && !error && status === "generating" && (
        <div className="mb-4 text-sm bg-warning-soft border border-warning-line rounded-md px-3 py-2 text-warning">
          This document is being processed. The page updates by itself when the
          insight is ready; on a CPU this can take a few minutes per page.
        </div>
      )}

      {!loading && !error && status !== "checking" && (
        <>
          {/* Keyed by the status too: what was loaded mid-run is out of date
              when the run ends. */}
          <ProcessingPanel key={`${attempt}-${reviewed}-${status === "generating"}`} documentId={id} />
          <TracePanel key={`trace-${attempt}-${reviewed}-${status === "generating"}`} documentId={id} />
        </>
      )}

      {doc && chatShown(doc) && can(user, PERM.documentRead) && (
        <ChatPanel key={id} owner={chatOwner(doc)} documentId={id} />
      )}

      <div className="mt-4">
        <Link to={ownerLink(doc).to} className="text-link hover:underline text-sm font-medium">
          {ownerLink(doc).label}
        </Link>
      </div>
    </div>
  );
}

// The review queue links here with ?review=1, opening in review mode.
function searchParamsHasReview() {
  return new URLSearchParams(window.location.search).get("review") === "1";
}

export default InsightPage;
