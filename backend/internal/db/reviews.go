package db

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
)

// ----- Clinician review. See docs/adr/0011-clinician-review.md. -----
//
// No run ends verified, and no review verifies: a document that passed
// every check, and one whose flagged values have all been reviewed, waits
// for a clinician's sign-off (SignOff, or CompleteAudit for an audit
// sample), until an eval run passes the safety gate. The values nothing
// flagged may be wrong in either. See
// docs/adr/0013-model-choice-after-the-first-live-evals.md.

// ErrReviewConflict is returned by ApplyReview when the record changed
// since the caller read it (another review, or a reprocess), or the
// document is being processed: nothing is written.
var ErrReviewConflict = errors.New("the record changed or is being processed")

// MaxDocumentList is the most documents one page of the list holds.
const MaxDocumentList = 500

// flaggedCount is the SQL for how many values of a record r still await
// review: every provenance in it (the document, the patient and each item
// of every group) whose status is low_confidence. Lax mode unwraps each
// group's array, so one path reaches items and header holders alike.
const flaggedCount = `(SELECT count(*) FROM jsonb_path_query(r.record,
    'lax $.*.provenance.status ? (@ == "low_confidence")'))`

// DocumentEntry is one document in the documents list, with its owner
// and where it stands. The owner is a patient (the medical pack) or a case
// of another pack, never both; the other's fields are null. See
// docs/adr/0018-domain-packs.md.
type DocumentEntry struct {
	DocumentID   string     `json:"document_id"`
	Domain       string     `json:"domain"` // the pack that reads it
	PatientID    *string    `json:"patient_id"`
	PatientName  *string    `json:"patient_name"`
	PatientMRN   *string    `json:"patient_mrn"`
	CaseID       *string    `json:"case_id"`
	CaseName     *string    `json:"case_name"`
	OriginalName string     `json:"original_name"`
	DocumentType *string    `json:"document_type"`
	DocumentDate *string    `json:"document_date"` // as derived (an invoice's date for finance); null when undated
	UploadedAt   time.Time  `json:"uploaded_at"`
	StatusSince  *time.Time `json:"status_since"` // when its processing status last changed
	Status       string     `json:"status"`       // the insight's status; not_started before any
	Flagged      int        `json:"flagged"`      // values still awaiting review
	AuditOpen    bool       `json:"audit_open"`   // an open audit sample of its current record
	// DuplicateOf is the earlier live upload this one is an exact copy of
	// (as GET /documents/{id} gives it): a reader of a folder's values reads
	// the first and leaves the copy out.
	DuplicateOf *string `json:"duplicate_of"`
	// A document uploaded to no case: the app-made folder it is filed in
	// (null until filed), and its latest routing decision: who decided
	// (rule, model or user) and the outcome (a domain, undecided or mixed).
	// See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
	FolderID       *string `json:"folder_id"`
	FolderName     *string `json:"folder_name"`
	RouteDecidedBy *string `json:"route_decided_by"`
	RouteOutcome   *string `json:"route_outcome"`
}

// Needs values: what a document waits for from a person.
const (
	NeedsConfirm = "confirm" // the embedding model chose its domain: confirm it
	NeedsChoose  = "choose"  // no domain could be decided, or it is mixed: choose one
	NeedsReview  = "review"  // its flagged values wait for a review
)

// NeedsCounts is how many of the organisation's live documents wait for
// each of the Needs values.
type NeedsCounts struct {
	Confirm int `json:"confirm"`
	Choose  int `json:"choose"`
	Review  int `json:"review"`
}

// latestRouteOf is the SQL for a document row d's latest routing decision,
// as rt (decided_by, outcome).
const latestRouteOf = `
LEFT JOIN LATERAL (
    SELECT x.decided_by, x.outcome FROM decisions x
    WHERE x.document_id = d.id AND x.kind = 'route'
    ORDER BY x.created_at DESC, x.id DESC LIMIT 1) rt ON true`

// needsOf is the SQL for whether a document row d (with insight i and
// latest route rt) waits for the Needs value $n.
func needsOf(n string) string {
	return `(` + n + ` = '' OR (` + n + ` = 'confirm' AND rt.decided_by = 'model'
    AND rt.outcome NOT IN ('undecided', 'mixed') AND COALESCE(i.status, '') <> 'processing')
  OR (` + n + ` = 'choose' AND rt.decided_by <> 'user' AND rt.outcome IN ('undecided', 'mixed')
    AND COALESCE(i.status, '') <> 'processing')
  OR (` + n + ` = 'review' AND i.status = 'needs_review'))`
}

// DocumentFilter narrows the documents list. Empty fields don't filter.
type DocumentFilter struct {
	PatientID string
	CaseID    string
	Domain    string // "medical" or one of CaseDomains
	Status    string
	// Attention keeps the documents that need attention: needs_review,
	// which wait for a review and a sign-off, and failed, which wait for
	// Try again. A checks_passed document is done and never needs it.
	Attention bool
	// Audit keeps the checks_passed documents with an open audit sample:
	// optional work, under a filter of its own.
	Audit bool
	// FolderID keeps the documents filed in the folder, or labelled with it
	// (a custom folder).
	FolderID string
	// Needs keeps the documents waiting for that from a person (Needs*).
	Needs string
	// Query keeps the documents whose file name contains it.
	Query string
	// Before, when set, lists the documents after it in the list's order:
	// the next page after one that ended with that document.
	Before *DocumentCursor
}

// DocumentCursor is where a page of the documents list ended: the last
// document's upload time and id. The id keeps documents uploaded at the
// same moment from being skipped between pages.
type DocumentCursor struct {
	UploadedAt time.Time
	DocumentID string
}

// ListDocuments lists the organisation's live documents, newest first,
// across patients and cases, with the filter's narrowing, a page of at most
// MaxDocumentList; f.Before gives the next page. See
// docs/adr/0015-patient-records-on-the-desktop.md (one list of every
// document) and docs/adr/0011-clinician-review.md (only flagged documents
// wait for a sign-off; audits are optional).
func (s *Store) ListDocuments(ctx context.Context, orgID string, f DocumentFilter) ([]DocumentEntry, error) {
	var beforeAt *time.Time
	var beforeID *string
	if f.Before != nil {
		beforeAt, beforeID = &f.Before.UploadedAt, &f.Before.DocumentID
	}
	rows, err := s.pool.Query(ctx, `
SELECT d.id, COALESCE(o.domain, ''), d.patient_id, p.full_name, p.mrn, d.case_id, c.name, d.original_name,
       r.record -> 'document' ->> 'type',
       CASE WHEN r.document_date_reviewed THEN r.reviewed_document_date::text
            WHEN o.domain = 'finance' THEN r.record -> 'details' -> 'derived' ->> 'invoice_date'
            ELSE r.record -> 'document' -> 'derived' ->> 'document_date' END,
       d.uploaded_at, i.updated_at, COALESCE(i.status, 'not_started'),
       COALESCE(`+flaggedCount+`, 0),
       COALESCE(i.status = 'checks_passed' AND `+openAuditOf+`, false),
       d.folder_id, f.name, rt.decided_by, rt.outcome, `+duplicateOf+`
FROM documents d
JOIN document_owners o ON o.document_id = d.id
LEFT JOIN patients p ON p.id = d.patient_id
LEFT JOIN cases c ON c.id = d.case_id
LEFT JOIN folders f ON f.id = d.folder_id AND f.org_id = $1 AND f.deleted_at IS NULL
LEFT JOIN insights i ON i.document_id = d.id
LEFT JOIN document_records r ON r.document_id = d.id`+latestRouteOf+`
WHERE o.org_id = $1 AND d.deleted_at IS NULL AND o.deleted_at IS NULL
  AND ($11 = '' OR d.folder_id::text = $11 OR EXISTS (
       SELECT 1 FROM folder_documents fd WHERE fd.document_id = d.id AND fd.folder_id::text = $11))
  AND `+needsOf("$12")+`
  AND ($13 = '' OR strpos(lower(d.original_name), lower($13)) > 0)
  AND ($3 = '' OR d.patient_id::text = $3)
  AND ($9 = '' OR d.case_id::text = $9)
  AND ($10 = '' OR o.domain = $10)
  AND ($4 = '' OR COALESCE(i.status, 'not_started') = $4)
  AND (NOT $5 OR i.status IN ('needs_review', 'failed'))
  AND (NOT $6 OR (i.status = 'checks_passed' AND `+openAuditOf+`))
  AND ($7::timestamptz IS NULL OR d.uploaded_at < $7 OR (d.uploaded_at = $7 AND d.id > $8::uuid))
ORDER BY d.uploaded_at DESC, d.id
LIMIT $2`, orgID, MaxDocumentList, f.PatientID, f.Status, f.Attention, f.Audit, beforeAt, beforeID,
		f.CaseID, f.Domain, f.FolderID, f.Needs, f.Query)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []DocumentEntry{}
	for rows.Next() {
		var e DocumentEntry
		if err := rows.Scan(&e.DocumentID, &e.Domain, &e.PatientID, &e.PatientName, &e.PatientMRN,
			&e.CaseID, &e.CaseName, &e.OriginalName,
			&e.DocumentType, &e.DocumentDate, &e.UploadedAt, &e.StatusSince, &e.Status, &e.Flagged,
			&e.AuditOpen, &e.FolderID, &e.FolderName, &e.RouteDecidedBy, &e.RouteOutcome,
			&e.DuplicateOf); err != nil {
			return nil, err
		}
		out = append(out, e)
	}
	return out, rows.Err()
}

// CountNeeds counts the organisation's live documents waiting for each
// Needs value.
func (s *Store) CountNeeds(ctx context.Context, orgID string) (NeedsCounts, error) {
	var c NeedsCounts
	err := s.pool.QueryRow(ctx, `
SELECT count(*) FILTER (WHERE `+needsOf("'confirm'")+`),
       count(*) FILTER (WHERE `+needsOf("'choose'")+`),
       count(*) FILTER (WHERE `+needsOf("'review'")+`)
FROM documents d
JOIN document_owners o ON o.document_id = d.id
LEFT JOIN insights i ON i.document_id = d.id`+latestRouteOf+`
WHERE o.org_id = $1 AND d.deleted_at IS NULL AND o.deleted_at IS NULL`, orgID).Scan(&c.Confirm, &c.Choose, &c.Review)
	return c, err
}

// RecordReview is one review to store: the reviewed record and page the
// AI service built, and the trail row.
type RecordReview struct {
	Record     json.RawMessage
	HTML       string
	RunID      *string
	ItemID     string
	Field      *string
	Action     string // confirm or correct
	Original   *string
	Corrected  *string
	Note       *string
	Signals    []string
	Findings   []string
	ReviewerID string
	At         time.Time
	// DocumentDate is the document date of the reviewed view (YYYY-MM-DD,
	// nil when undated), as the AI service computed it; DocumentDateReviewed
	// says the document's own details carry corrections, so the documents
	// list shows that date. Go never computes a date. See
	// docs/adr/0003-printed-and-derived-values.md.
	DocumentDate         *string
	DocumentDateReviewed bool
}

// ApplyReview stores a review of a live document of the organisation in
// one transaction: the record (only if its updated_at is still
// recordUpdatedAt), the page (the status stays until the document is
// signed off; a review is allowed only while the document's processing
// has ended: insights is processing from the moment a job is queued
// until its run ends),
// the record_reviews row (marked audit while the document is an open
// audit sample) and ev. It returns the record's new updated_at,
// or ErrReviewConflict, writing nothing.
func (s *Store) ApplyReview(ctx context.Context, orgID, docID string, recordUpdatedAt time.Time,
	rv RecordReview, ev *AuditEvent) (time.Time, error) {
	var updated time.Time
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `
UPDATE insights i
SET html_insights = $3
FROM documents d JOIN document_owners p ON p.document_id = d.id
WHERE i.document_id = $1 AND d.id = i.document_id AND p.org_id = $2
  AND d.deleted_at IS NULL AND i.status IN ('checks_passed', 'verified', 'needs_review')`,
			docID, orgID, rv.HTML)
		if err != nil {
			return err
		}
		if tag.RowsAffected() != 1 {
			return ErrReviewConflict
		}
		var reviewedDate *string
		if rv.DocumentDateReviewed {
			reviewedDate = rv.DocumentDate
		}
		err = tx.QueryRow(ctx, `
UPDATE document_records SET record = $2, updated_at = $4,
       reviewed_document_date = $5::date, document_date_reviewed = $6
WHERE document_id = $1 AND updated_at = $3
RETURNING updated_at`, docID, []byte(rv.Record), recordUpdatedAt, rv.At, reviewedDate, rv.DocumentDateReviewed).Scan(&updated)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrReviewConflict
		}
		if err != nil {
			return err
		}
		signals, findings := rv.Signals, rv.Findings
		if signals == nil {
			signals = []string{}
		}
		if findings == nil {
			findings = []string{}
		}
		if _, err := tx.Exec(ctx, `
INSERT INTO record_reviews (document_id, run_id, item_id, field, action, original, corrected,
                            note, signals, findings, audit, reviewer_id, reviewed_at)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10,
        `+openAuditOfTheRecord+`,
        $11, $12)`,
			docID, rv.RunID, rv.ItemID, rv.Field, rv.Action, rv.Original, rv.Corrected,
			rv.Note, signals, findings, rv.ReviewerID, rv.At); err != nil {
			return err
		}
		return writeAudit(ctx, tx, ev)
	})
	if err != nil {
		return time.Time{}, err
	}
	return updated, nil
}

// openAuditOfTheRecord is the SQL for whether document $1 has an open
// audit sample of the run its record is from. A sample is of one run (see
// docs/adr/0011-clinician-review.md): a reprocess leaves the old
// run's sample open but dead, and it must not tag reviews of the new
// record as audit reviews, which would take them out of signal precision
// and count their corrections as escapes.
const openAuditOfTheRecord = `EXISTS (SELECT 1 FROM audit_samples a
    JOIN document_records dr ON dr.document_id = a.document_id AND dr.run_id = a.run_id
    WHERE a.document_id = $1 AND a.completed_at IS NULL)`

// openAuditOf is the same test for the document of insights row i.
const openAuditOf = `EXISTS (SELECT 1 FROM audit_samples a
    JOIN document_records dr ON dr.document_id = a.document_id AND dr.run_id = a.run_id
    WHERE a.document_id = i.document_id AND a.completed_at IS NULL)`

// ErrNotAwaitingSignOff is returned by SignOff when the document is not
// checks_passed or needs_review (it is verified already, or is being
// processed), or is not a live document of the organisation.
var ErrNotAwaitingSignOff = errors.New("the document is not awaiting a sign-off")

// ErrFlaggedBeforeSignOff is returned by SignOff while a flagged value of
// the record awaits review.
var ErrFlaggedBeforeSignOff = errors.New("flagged values await review")

// ErrAuditBeforeSignOff is returned by SignOff while the document is an
// open audit sample: finishing its audit, which checks every value, is
// its sign-off.
var ErrAuditBeforeSignOff = errors.New("the document is an open audit sample")

// SignOff makes a checks_passed live document of the organisation, or a
// needs_review one with no flagged value left, verified, with ev, in one transaction: a clinician has read it and
// signs it off. recordUpdatedAt is the record's updated_at as the
// clinician's page read it: when the record changed since (a reprocess, or
// another clinician's review) it returns ErrReviewConflict, writing
// nothing, so nobody signs off a result they never saw. No run ends
// verified until an eval run passes the safety
// gate, so this and finishing an audit are the only ways such a document
// becomes verified. See
// docs/adr/0013-model-choice-after-the-first-live-evals.md.
func (s *Store) SignOff(ctx context.Context, orgID, docID string, recordUpdatedAt, at time.Time, ev *AuditEvent) error {
	return pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var locked bool
		err := tx.QueryRow(ctx, `
SELECT true
FROM insights i
JOIN documents d ON d.id = i.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE i.document_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL
  AND i.status IN ('checks_passed', 'needs_review')
FOR UPDATE OF i`, docID, orgID).Scan(&locked)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrNotAwaitingSignOff
		}
		if err != nil {
			return err
		}
		// A review writes the insights row locked above, and a run marks it
		// processing before it writes a record, so the record can't change
		// from here on. It is read in a statement of its own: one that
		// waited for the lock would still see the record as it was before.
		var audit, current, flagged bool
		err = tx.QueryRow(ctx, `
SELECT `+openAuditOfTheRecord+`, r.updated_at = $2, `+flaggedCount+` > 0
FROM document_records r WHERE r.document_id = $1`, docID, recordUpdatedAt).Scan(&audit, &current, &flagged)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrReviewConflict
		}
		if err != nil {
			return err
		}
		if audit {
			return ErrAuditBeforeSignOff
		}
		if !current {
			return ErrReviewConflict
		}
		if flagged {
			return ErrFlaggedBeforeSignOff
		}
		if _, err := tx.Exec(ctx, `
UPDATE insights SET status = 'verified', updated_at = $2
WHERE document_id = $1 AND status IN ('checks_passed', 'needs_review')`, docID, at); err != nil {
			return err
		}
		return writeAudit(ctx, tx, ev)
	})
}

// ErrNoOpenAudit is returned by CompleteAudit when the document has no
// audit sample left open for the run its record is from.
var ErrNoOpenAudit = errors.New("the document is not an open audit sample")

// AuditIncompleteError is CompleteAudit's answer while values of the
// record have had no review during the audit.
type AuditIncompleteError struct {
	Unreviewed int // values neither confirmed nor corrected yet
}

func (e *AuditIncompleteError) Error() string {
	return fmt.Sprintf("%d values are not yet confirmed or corrected", e.Unreviewed)
}

// unreviewedInAudit is the SQL for how many holders of the record r (the
// document, the patient or an invoice's parties, details and totals, and
// every item with a provenance) have no review made during the open audit
// sample a.
const unreviewedInAudit = `(SELECT count(*) FROM (` + holdersWithoutAuditReview + `) c)`

// unreviewedHolders is the SQL for the ids of those holders, in order.
const unreviewedHolders = `(SELECT array_agg(id ORDER BY id) FROM (` + holdersWithoutAuditReview + `) u)`

// holdersWithoutAuditReview is the SQL for the holders of the record r
// with no review made during the open audit sample a, one id per row.
const holdersWithoutAuditReview = `SELECT h.id FROM (
    SELECT 'document' AS id WHERE jsonb_typeof(r.record #> '{document,provenance}') = 'object'
    UNION ALL
    SELECT 'patient' WHERE jsonb_typeof(r.record #> '{patient,provenance}') = 'object'
    UNION ALL
    SELECT k FROM unnest(ARRAY['vendor', 'buyer', 'details', 'totals']) k
      WHERE jsonb_typeof(r.record -> k -> 'provenance') = 'object'
    UNION ALL
    SELECT i #>> '{}' FROM jsonb_path_query(r.record,
        'lax $.*[*] ? (@.id.type() == "string" && @.provenance.type() == "object").id') i
  ) h
  WHERE NOT EXISTS (SELECT 1 FROM record_reviews rr
    WHERE rr.document_id = a.document_id AND rr.run_id = a.run_id
      AND rr.item_id = h.id AND rr.audit AND rr.reviewed_at >= a.sampled_at)`

// OpenAudit is a document's open audit sample of the run its record is
// from: when it was sampled, and the holders of the record (the document,
// the patient or an invoice's parts, and every item with a provenance) not yet
// confirmed or corrected during it, by the rule CompleteAudit counts with.
type OpenAudit struct {
	SampledAt  time.Time
	Unreviewed []string
}

// GetOpenAudit returns the open audit of a live document of the
// organisation, or (nil, nil) when it has none for the run its record is
// from or is not one. The organisation is checked in the SQL, as for
// GetDocumentRecord.
func (s *Store) GetOpenAudit(ctx context.Context, orgID, docID string) (*OpenAudit, error) {
	var a OpenAudit
	err := s.pool.QueryRow(ctx, `
SELECT a.sampled_at, COALESCE(`+unreviewedHolders+`, '{}')
FROM audit_samples a
JOIN document_records r ON r.document_id = a.document_id AND r.run_id = a.run_id
JOIN documents d ON d.id = a.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE a.document_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL AND p.deleted_at IS NULL
  AND a.completed_at IS NULL`, docID, orgID).Scan(&a.SampledAt, &a.Unreviewed)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &a, nil
}

// CompleteAudit finishes the open audit of a live document of the
// organisation, with ev, in one transaction. Every value must have been
// confirmed or corrected during the audit first, or it returns an
// *AuditIncompleteError and writes nothing. Reviews after it are no
// longer audit reviews, and the document leaves the queue: finishing the
// audit signs a checks_passed document off, so it becomes verified. It returns
// ErrNoOpenAudit, writing nothing, when there is no open sample of the
// record's run (an older run's sample is dead, as in openAuditOfTheRecord)
// or the document is not checks_passed (it is being processed again).
func (s *Store) CompleteAudit(ctx context.Context, orgID, docID, userID string, at time.Time, ev *AuditEvent) error {
	return pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		// The document's status is locked first and must still await its
		// audit. While it is held no review lands between the count and the
		// update, and no reprocess starts: one begins by setting the status
		// to processing, and only then can the record become another run's.
		var held bool
		err := tx.QueryRow(ctx, `
SELECT true FROM insights i
JOIN documents d ON d.id = i.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE i.document_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL
  AND i.status = 'checks_passed'
FOR UPDATE OF i`, docID, orgID).Scan(&held)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrNoOpenAudit
		}
		if err != nil {
			return err
		}
		var unreviewed int
		var runID string
		err = tx.QueryRow(ctx, `
SELECT COALESCE(`+unreviewedInAudit+`, 0), a.run_id::text
FROM audit_samples a
JOIN documents d ON d.id = a.document_id
JOIN document_owners p ON p.document_id = d.id
JOIN document_records r ON r.document_id = a.document_id AND r.run_id = a.run_id
WHERE a.document_id = $1 AND a.completed_at IS NULL
  AND p.org_id = $2 AND d.deleted_at IS NULL
FOR UPDATE OF a`, docID, orgID).Scan(&unreviewed, &runID)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrNoOpenAudit
		}
		if err != nil {
			return err
		}
		if unreviewed > 0 {
			return &AuditIncompleteError{Unreviewed: unreviewed}
		}
		if _, err := tx.Exec(ctx, `
UPDATE audit_samples SET completed_at = $3, completed_by = $2
WHERE document_id = $1 AND run_id = $4 AND completed_at IS NULL`, docID, userID, at, runID); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `
UPDATE insights SET status = 'verified', updated_at = $2
WHERE document_id = $1 AND status = 'checks_passed'`, docID, at); err != nil {
			return err
		}
		return writeAudit(ctx, tx, ev)
	})
}

// DocumentEvent is a document whose processing ended (checks_passed,
// needs_review or failed) at At: an id and a status, nothing about the
// document or its patient.
type DocumentEvent struct {
	DocumentID string    `json:"document_id"`
	Status     string    `json:"status"`
	At         time.Time `json:"at"`
}

// MaxDocumentEvents caps one answer of DocumentEvents.
const MaxDocumentEvents = 200

// DocumentEvents lists the organisation's live documents whose processing
// ended after since, oldest first, and the database's time now, which the
// caller asks from next. Only ids and statuses: the desktop launcher's
// notifications name no patient and no document. See
// docs/adr/0014-desktop-release.md (a notification when a document is done).
func (s *Store) DocumentEvents(ctx context.Context, orgID string, since time.Time) ([]DocumentEvent, time.Time, error) {
	var now time.Time
	if err := s.pool.QueryRow(ctx, `SELECT now()`).Scan(&now); err != nil {
		return nil, now, err
	}
	rows, err := s.pool.Query(ctx, `
SELECT d.id, i.status, i.updated_at
FROM insights i
JOIN documents d ON d.id = i.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE p.org_id = $1 AND d.deleted_at IS NULL AND p.deleted_at IS NULL
  AND i.status IN ('checks_passed', 'needs_review', 'failed')
  AND i.updated_at > $2
ORDER BY i.updated_at, d.id
LIMIT $3`, orgID, since, MaxDocumentEvents)
	if err != nil {
		return nil, now, err
	}
	defer rows.Close()
	out := []DocumentEvent{}
	for rows.Next() {
		var e DocumentEvent
		if err := rows.Scan(&e.DocumentID, &e.Status, &e.At); err != nil {
			return nil, now, err
		}
		out = append(out, e)
	}
	return out, now, rows.Err()
}
