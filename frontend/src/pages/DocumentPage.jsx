// src/pages/DocumentPage.jsx
//
// One document's page: everything a person does with it. The header names
// it, its domain and status, the folder it is filed in and its custom
// labels, with the actions menu (record/documentPage.js decides which
// show). Banners say what waits for a person: confirm or choose its domain
// (DomainBanner), review its flagged values, sign it off, or finish an
// audit sample. Tabs: its values beside the original, with the cited lines
// of the value in focus highlighted (a link from a summary or a chat
// answer opens with that value in focus); the page built by code; the
// decision trail; the run's trace; and questions about it, with this
// document read first. /insights/:id redirects here. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md,
// docs/adr/0011-clinician-review.md and docs/adr/0007-pages-built-by-code.md.
import React, { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import {
  completeAudit,
  deleteDocument,
  fetchDocument,
  fetchDocumentPrint,
  fetchDocumentRecord,
  getInsight,
  isTransient,
  pollDelay,
  reprocessDocument,
  reviewDocument,
  signOffDocument,
  stopDocument,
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
import DecisionsPanel from "../components/DecisionsPanel.jsx";
import DomainBanner from "../components/DomainBanner.jsx";
import ChatPanel from "../components/ChatPanel.jsx";
import HtmlFrame from "../components/HtmlFrame.jsx";
import PrintButton from "../components/PrintButton.jsx";
import InvoiceRecordView from "../components/InvoiceRecordView.jsx";
import RecordView from "../components/RecordView.jsx";
import { LabelsDialog, MoveDialog } from "../components/DocumentsTable.jsx";
import { signOffOffered, valueList, valueListShown } from "../record/cases.js";
import { STOP_QUESTION, afterDelete, chatOwnerOf, documentActions, documentTabs, pillStatus, shownTab } from "../record/documentPage.js";
import { citationFromQuery, reviewedRecordOf } from "../record/recordView.js";
import { DomainBadge, StatusPill } from "../ui/Badge.jsx";
import Button from "../ui/Button.jsx";
import { Card, Notice, Skeleton } from "../ui/Card.jsx";
import Menu from "../ui/Menu.jsx";
import Tabs from "../ui/Tabs.jsx";

// Wide enough for the values and the original side by side.
const WIDE = "(min-width: 1024px)";

function wide() {
  return typeof window !== "undefined" && window.matchMedia ? window.matchMedia(WIDE).matches : true;
}

function DocumentPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [loading, setLoading] = useState(true);
  const [insight, setInsight] = useState("");
  const [status, setStatus] = useState("checking");
  // An ApiError (with its status), or null.
  const [error, setError] = useState(null);
  const [failure, setFailure] = useState("");
  // The document, with its folder and labels for the header.
  const [doc, setDoc] = useState(null);
  const [docLoads, setDocLoads] = useState(0);
  // Bumped by Retry to restart the polling loop.
  const [attempt, setAttempt] = useState(0);
  // The structured record, once the document is processed; its loading error.
  const [record, setRecord] = useState(null);
  const [recordUpdatedAt, setRecordUpdatedAt] = useState(null);
  const [recordError, setRecordError] = useState(null);
  // A 404 for the record: the pipeline stored none, so nothing is shown
  // and reprocessing discards no reviews.
  const [noRecord, setNoRecord] = useState(false);
  // Review mode shows the confirm and correct controls; a person with
  // review.write turns it on. Bumped by a saved review to reload.
  const { user } = useAuth();
  const canReview = can(user, PERM.reviewWrite);
  const [searchParams, setSearchParams] = useSearchParams();
  const [reviewing, setReviewing] = useState(searchParams.get("review") === "1");
  const [reviewed, setReviewed] = useState(0);
  // True while a review is being saved, and then while the values it
  // changed are read again: every review control waits, so a person never
  // reviews or signs off values older than the ones on record.
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  // An audit sample: a verified document a person checks value by value,
  // then marks finished. Audit mode comes from the record's own audit
  // state (null when no audit is open), so it shows however the document
  // was opened, and each load says which values are left.
  const [audit, setAudit] = useState(null);
  const [auditError, setAuditError] = useState(null);
  const [auditDone, setAuditDone] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [signingOff, setSigningOff] = useState(false);
  const [signOffError, setSignOffError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [dialog, setDialog] = useState("");
  // A stop was asked while the document was being read; its worker ends
  // the run within seconds.
  const [stopping, setStopping] = useState(false);
  const busy = saving || refreshing || finishing || signingOff;
  // Counts the requests for the page's HTML after a review, so that only
  // the latest one is shown.
  const htmlRequest = useRef(0);
  // The page's HTML after a review: "current", "updating" or "failed".
  const [insightState, setInsightState] = useState("current");
  const auditing = audit !== null && !auditDone && doc && valueListShown(doc) && ["checks_passed", "needs_review"].includes(status);
  const auditLeft = audit?.unreviewed?.length ?? 0;
  // The original beside the values: on by default on a wide screen, and
  // always while reviewing.
  const [showOriginal, setShowOriginal] = useState(wide);
  // A link from a summary or a chat answer names the lines (?page=&lines=).
  const linkedCitation = citationFromQuery(searchParams);

  useEffect(() => {
    if (!id) return undefined;
    let cancelled = false;
    fetchDocument(id)
      .then((d) => !cancelled && setDoc(d))
      .catch(() => {}); // the insight request below reports the error
    return () => {
      cancelled = true;
    };
  }, [id, docLoads, attempt]);

  useEffect(() => {
    if (!id) return undefined;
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
        } else if (data?.status === "stopped") {
          // A person stopped it: nothing processes it until one asks.
          setStopping(false);
          setStatus("stopped");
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

  // A document is verified only by a person's sign-off, once it passed
  // every check or its flagged values are reviewed, which is of the record
  // on screen: the button waits for it to load.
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
    setActionError(null);
    try {
      await reprocessDocument(id);
      setAttempt((n) => n + 1);
    } catch (err) {
      setActionError(err);
    }
  }

  async function handleRetry() {
    setActionError(null);
    try {
      await triggerInsightGeneration(id);
      setAttempt((n) => n + 1);
    } catch (err) {
      setActionError(err);
    }
  }

  async function handleStop() {
    if (!window.confirm(STOP_QUESTION)) return;
    setActionError(null);
    try {
      const res = await stopDocument(id);
      setStopping(res?.result === "stopping");
      setAttempt((n) => n + 1);
    } catch (err) {
      setActionError(err);
    }
  }

  async function handleDelete() {
    if (!window.confirm("Delete this document? It is hidden everywhere, and kept with its pages for the audit.")) return;
    setActionError(null);
    try {
      await deleteDocument(id);
      navigate(afterDelete(doc), { replace: true });
    } catch (err) {
      setActionError(err);
    }
  }

  // Each pack lists its own values for review: a medical record's items,
  // or an invoice's parts (docs/adr/0018-domain-packs.md).
  const list = valueList(doc);
  const ValueList = list === "invoice" ? InvoiceRecordView : RecordView;
  const signOffButton = canReview && !auditing && signOffOffered(doc, status, record) && (
    <div className="mt-2">
      <Button size="sm" variant="primary" icon="check" onClick={handleSignOff} disabled={busy} loading={signingOff}>
        Sign off as verified
      </Button>
    </div>
  );

  const tabs = documentTabs(doc, status, user);
  const tab = shownTab(tabs, searchParams.get("tab") || (linkedCitation ? "record" : ""));
  function changeTab(t) {
    const next = new URLSearchParams(searchParams);
    next.set("tab", t);
    setSearchParams(next, { replace: true });
  }

  const actions = documentActions(doc, status, user, { record, recordError, noRecord, reviewing, auditing, auditLeft, busy, stopping });
  const handlers = {
    reprocess: handleReprocess,
    retry: handleRetry,
    stop: handleStop,
    process: handleRetry,
    move: () => setDialog("move"),
    labels: () => setDialog("labels"),
    audit: handleFinishAudit,
    delete: handleDelete,
  };
  const menuItems = actions.filter((a) => a.id !== "print").map((a) => ({ label: a.label, danger: a.danger, disabled: a.disabled, onSelect: handlers[a.id] }));
  const printable = actions.some((a) => a.id === "print");
  const entry = doc && { document_id: id, domain: doc.domain, folder_id: doc.folder?.id, original_name: doc.original_name, status: pillStatus(status) };
  const dialogDone = () => {
    setDialog("");
    setDocLoads((n) => n + 1);
  };
  const folderNames = Object.fromEntries([doc?.folder, ...(doc?.labels || [])].filter(Boolean).map((f) => [f.id, f.name]));
  const back = doc?.folder ? { to: `/folders/${encodeURIComponent(doc.folder.id)}`, label: `← ${doc.folder.name}` } : { to: "/documents", label: "← All documents" };

  return (
    <div className="flex flex-col gap-4">
      <Link to={back.to} className="text-sm text-link hover:underline">
        {back.label}
      </Link>

      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="break-words text-xl font-semibold text-fg">{doc?.original_name || "Document"}</h1>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted">
            {doc && <DomainBadge domain={doc.domain} />}
            <StatusPill status={pillStatus(status)} />
            {doc?.folder && (
              <span>
                Filed in{" "}
                <Link to={`/folders/${encodeURIComponent(doc.folder.id)}`} className="text-link hover:underline">
                  {doc.folder.name}
                </Link>
              </span>
            )}
            {doc?.labels?.map((l) => (
              <Link key={l.id} to={`/folders/${encodeURIComponent(l.id)}`} className="rounded-full border border-line px-2 py-0.5 text-xs text-fg hover:bg-subtle">
                {l.name}
              </Link>
            ))}
          </div>
          <p className="mt-1 text-xs text-faint">
            {doc?.uploaded_by_name && <>Uploaded by {doc.uploaded_by_name} · </>}
            Document ID: <span className="font-mono">{id}</span>
          </p>
        </div>
        <div className="flex items-start gap-2">
          {printable && <PrintButton load={() => fetchDocumentPrint(id)} title="Document" />}
          {menuItems.length > 0 && <Menu label="Actions" items={menuItems} />}
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <ApiErrorNotice error={error} />
        <ApiErrorNotice error={actionError} />
        <ApiErrorNotice error={signOffError} />
        <ApiErrorNotice error={auditError} />
      </div>

      {loading && (
        <Card>
          <Skeleton className="h-5 w-1/3" />
          <Skeleton className="mt-3 h-4 w-1/2" />
        </Card>
      )}

      {doc && (
        <DomainBanner documentId={id} status={status === "generating" ? "processing" : status} onChanged={() => setAttempt((n) => n + 1)} />
      )}

      {!loading && !error && status === "needs_review" && valueListShown(doc) && (
        <Notice tone="warning" title="Values to review">
          Some values in this document were flagged for review. Check them against the original before relying on them.
          {record && list && <> {flaggedCount(record)} still await review.</>}
          {!auditing && list && awaitsSignOff(status, record) && (
            <>
              {" "}
              It is not verified until a reviewer signs it off: the values nothing flagged may be wrong too, so read all of it against the original first.
            </>
          )}
          {signOffButton}
        </Notice>
      )}

      {!loading && !error && status === "checks_passed" && (
        <Notice tone="info" title="Passed every check">
          Every value in this document passed its checks, and it needs no sign-off, but no person has read it: the models have not yet passed the safety gate, and
          the first evaluations found wrong values that passed every check. Read it against the original before relying on it.
          {signOffButton && " Once you have, you can sign it off as verified."}
          {signOffButton}
        </Notice>
      )}

      {auditing && (
        <Notice tone="info" title="Audit sample">
          This run was sampled when it passed its checks. Check every value against the original, including any flags raised since then.
          Confirm each match and correct any mistakes. Finish the audit from the Actions menu once
          every value is confirmed or corrected, which also signs it off. <strong>{auditProgress(audit)}</strong>
        </Notice>
      )}
      {auditDone && (
        <Notice tone="success" title="Audit finished">
          The document is verified and has left the review queue.
        </Notice>
      )}

      {!loading && !error && status === "failed" && (
        <Notice tone="danger" title="Reading failed">
          <p>{failure}</p>
          {can(user, PERM.documentReprocess) && (
            <Button size="sm" className="mt-2" onClick={handleRetry}>
              Try again
            </Button>
          )}
        </Notice>
      )}

      {!loading && !error && status === "generating" && (
        <Notice tone="warning" title={stopping ? "Stopping" : "Being read"}>
          {stopping
            ? "Processing is being stopped. The model's work is cut off within seconds, and the document keeps its upload."
            : "This document is being processed. The page updates by itself when it is ready; on a CPU this can take a few minutes per page."}
          {can(user, PERM.documentReprocess) && !stopping && (
            <div className="mt-2">
              <Button size="sm" onClick={handleStop}>
                Stop processing
              </Button>
            </div>
          )}
        </Notice>
      )}

      {!loading && !error && status === "stopped" && (
        <Notice tone="info" title="Processing stopped">
          Processing this document was stopped. Its upload is kept; nothing reads it until someone processes it.
          {can(user, PERM.documentReprocess) && (
            <div className="mt-2">
              <Button size="sm" onClick={handleRetry}>
                Process
              </Button>
            </div>
          )}
        </Notice>
      )}

      {!loading && !error && tabs.length > 0 && (
        <Card padded={false} className="min-w-0">
          <div className="px-2 pt-1">
            <Tabs label={`${doc?.original_name || "Document"}: its values, page, decisions, trace and questions`} tabs={tabs} value={tab} onChange={changeTab} />
          </div>
          <div className="p-4">
            {tab === "record" && (
              <div>
                <div className="mb-3 flex flex-wrap items-center gap-3 text-sm">
                  {canReview && record && list && (
                    <Button size="sm" variant={reviewing ? "primary" : "secondary"} aria-pressed={reviewing} onClick={() => setReviewing((r) => !r)}>
                      {reviewing ? "Done reviewing" : "Review this document"}
                    </Button>
                  )}
                  {reviewing && <span className="text-muted">Confirm each value that matches the original, or correct it. What was read is kept beside every correction.</span>}
                  {!reviewing && (
                    <button type="button" onClick={() => setShowOriginal((v) => !v)} aria-pressed={showOriginal} className="text-link hover:underline">
                      {showOriginal ? "Hide the original" : "Show the original"}
                    </button>
                  )}
                </div>
                {!list && showOriginal && <OriginalFile documentId={id} isPdf={isPdfName(doc?.original_name)} page={1} />}
                {!list && !showOriginal && <p className="text-sm text-muted">No pack reads values from this document. Its pages are kept, and shown with the original.</p>}
                {list && (
                  <>
                    <ApiErrorNotice error={recordError} />
                    {recordError && refreshing && (
                      <p className="mb-2 text-sm text-warning">
                        The review was saved, but these values are from before it.{" "}
                        <button type="button" onClick={() => setReviewed((n) => n + 1)} className="font-medium text-link hover:underline">
                          Load the values again
                        </button>
                      </p>
                    )}
                    {!record && !recordError && !noRecord && <p className="text-sm text-muted">Loading the record…</p>}
                    {record && (
                      // Keyed by the link, so following another source link
                      // to this page selects its lines.
                      <ValueList
                        key={searchParams.toString()}
                        record={record}
                        initialCitation={linkedCitation}
                        onReview={reviewing && canReview ? handleReview : undefined}
                        saving={busy}
                        audit={auditing ? audit : null}
                        sourceSlot={reviewing || showOriginal ? (page) => <OriginalFile documentId={id} isPdf={isPdfName(doc?.original_name)} page={page} /> : undefined}
                      />
                    )}
                  </>
                )}
              </div>
            )}
            {tab === "page" &&
              (notice.showHtml ? (
                <div className="rounded-md border border-line bg-subtle">
                  <HtmlFrame html={insight} title="Document page" />
                </div>
              ) : (
                <Notice tone="warning">
                  {notice.text}
                  {notice.retry && (
                    <>
                      {" "}
                      <button type="button" onClick={reloadInsight} className="font-medium text-link hover:underline">
                        Load it again
                      </button>
                    </>
                  )}
                </Notice>
              ))}
            {tab === "decisions" && <DecisionsPanel documentId={id} folders={folderNames} refresh={docLoads + attempt} />}
            {tab === "trace" && (
              <>
                {/* Keyed by the status too: what was loaded mid-run is out of
                    date when the run ends. */}
                <ProcessingPanel key={`${attempt}-${reviewed}-${status === "generating"}`} documentId={id} />
                <TracePanel key={`trace-${attempt}-${reviewed}-${status === "generating"}`} documentId={id} />
              </>
            )}
            {tab === "chat" && chatOwnerOf(doc) && <ChatPanel key={id} owner={chatOwnerOf(doc)} documentId={id} startOpen />}
          </div>
        </Card>
      )}

      {dialog === "move" && entry && <MoveDialog entry={entry} onClose={() => setDialog("")} onDone={dialogDone} />}
      {dialog === "labels" && entry && <LabelsDialog entry={entry} onClose={() => setDialog("")} onDone={dialogDone} />}
    </div>
  );
}

export default DocumentPage;
