package db

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// Document maps to the `documents` table. The extracted Markdown is left
// out: only the AI service reads it. A document belongs to a patient, and
// is found only through the caller's organisation (the patient's); a
// deleted document (soft delete) is never returned.
type Document struct {
	ID string `json:"id"`
	// A document belongs to a patient (the medical pack) or to a case of
	// another pack, never both (docs/adr/0018-domain-packs.md); Domain is
	// the pack that reads it.
	PatientID      string    `json:"patient_id,omitempty"`
	CaseID         *string   `json:"case_id,omitempty"`
	Domain         string    `json:"domain"`
	UploadedBy     *string   `json:"uploaded_by"`      // the uploader's account; null for rows made without an upload
	UploadedByName *string   `json:"uploaded_by_name"` // their name, for "uploaded by"
	OriginalName   string    `json:"original_name"`
	ContentType    string    `json:"content_type"`
	StoragePath    string    `json:"-"` // server-side path; never sent to clients
	UploadedAt     time.Time `json:"uploaded_at"`
	UpdatedAt      time.Time `json:"updated_at"`
	// Status of the document's insight job ("not_started" when there is
	// none). Set by ListPatientDocuments.
	InsightStatus string `json:"insight_status,omitempty"`
	// Progress is where a document being processed has got to: the step of
	// its running pipeline run, and for a per-page step the page and the
	// file's page count. Null when it isn't processing or no run has
	// started yet. Set by ListPatientDocuments.
	Progress *DocumentProgress `json:"progress,omitempty"`
	// SHA256 of the uploaded file; kept server-side.
	SHA256 string `json:"-"`
	// DuplicateOf is the first live document of the same patient with the
	// same file, when this one is a copy of it: a flag, not a refusal. See
	// docs/adr/0008-patient-data-protection.md.
	DuplicateOf *string `json:"duplicate_of,omitempty"`
	// The new model (docs/adr/0019-intellidocs-routing-filing-and-folders.md):
	// a document with no patient or case belongs to its organisation
	// (OrgID), is filed into one app-made folder (FolderID, once filed),
	// may carry the patient folder chosen at upload (HintFolderID), and
	// Placed says a person, the hint or a move set its folder.
	OrgID        *string `json:"-"`
	FolderID     *string `json:"folder_id,omitempty"`
	HintFolderID *string `json:"hint_folder_id,omitempty"`
	Placed       bool    `json:"placed,omitempty"`
}

// DocumentProgress is the latest step of a running pipeline run: its node
// (open, transcribe, classify, parse, ...), the page it is on for a
// per-page step, and how many pages the file has once it was opened.
type DocumentProgress struct {
	Step  string `json:"step"`
	Page  *int   `json:"page,omitempty"`
	Pages *int   `json:"pages,omitempty"`
}

// progressOf is the SQL for a document row d's progress, given its insight
// row i: the latest step of the document's latest run while that run is
// going, with the page count its open step found. It reads the
// content-free view the processing panel reads, not the pipeline tables.
const progressOf = `
LEFT JOIN LATERAL (
    SELECT v.node, v.page, v.pages_in_file AS pages
    FROM document_processing_steps v
    WHERE v.document_id = d.id AND v.run_ended_at IS NULL AND i.status = 'processing'
    ORDER BY v.seq DESC
    LIMIT 1) pr ON true`

// duplicateOf is the SQL for a document row d's DuplicateOf: the earliest
// other live document of the same patient or case with the same file hash,
// or for a document uploaded to no case, of the same organisation.
const duplicateOf = `(
    SELECT o.id FROM documents o
    WHERE (o.patient_id = d.patient_id OR o.case_id = d.case_id OR o.org_id = d.org_id)
      AND o.sha256 = d.sha256 AND o.deleted_at IS NULL
      AND (o.uploaded_at, o.id) < (d.uploaded_at, d.id)
    ORDER BY o.uploaded_at, o.id
    LIMIT 1)`

const documentColumns = `d.id, COALESCE(d.patient_id::text, ''), d.case_id, COALESCE(p.domain, ''), d.uploaded_by, u.full_name, d.original_name, d.content_type,
       d.storage_path, d.uploaded_at, d.updated_at, COALESCE(d.sha256, ''), ` + duplicateOf + `,
       d.org_id::text, d.folder_id::text, d.hint_folder_id::text, d.placed`

// documentFrom joins what every document query needs: its owner, the
// patient or case (db/schema.sql's document_owners: the organisation,
// whether the owner was deleted, the domain), and the uploader (for the
// name).
const documentFrom = `
FROM documents d
JOIN document_owners p ON p.document_id = d.id
LEFT JOIN staff_users u ON u.id = d.uploaded_by`

func scanDocument(row pgx.Row, extra ...any) (*Document, error) {
	var d Document
	dest := append([]any{&d.ID, &d.PatientID, &d.CaseID, &d.Domain, &d.UploadedBy, &d.UploadedByName, &d.OriginalName,
		&d.ContentType, &d.StoragePath, &d.UploadedAt, &d.UpdatedAt, &d.SHA256, &d.DuplicateOf,
		&d.OrgID, &d.FolderID, &d.HintFolderID, &d.Placed}, extra...)
	err := row.Scan(dest...)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &d, nil
}

// NewDocument is an uploaded file to record for a patient or, with
// CaseID set instead, for a case.
//
// With neither, the document is uploaded to the organisation: the run
// routes and files it, and HintFolderID, when set, is the live medical
// entity folder it was uploaded "for". See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
type NewDocument struct {
	PatientID    string
	CaseID       string
	HintFolderID string
	UploadedBy   string
	OriginalName string
	ContentType  string
	StoragePath  string
	SHA256       string // hex
}

// ErrCommitUnknown means a transaction's commit failed: whether it was made
// isn't known (the connection or the request ended while it was).
var ErrCommitUnknown = errors.New("the commit failed, so the change may or may not be made")

// ErrHintFolder means an upload's "for" folder is not a live patient
// folder of the organisation. Nothing is written.
var ErrHintFolder = errors.New("not a patient folder of the organisation")

// CreateDocument records an upload for a patient of the organisation, and
// says which earlier document it duplicates. ev, with the new document as
// its target, is written in the same transaction, and the document is read
// back in it. It returns nil, writing nothing, when the organisation has no
// such patient. Any error but ErrCommitUnknown means nothing was written.
func (s *Store) CreateDocument(ctx context.Context, orgID string, nd NewDocument, ev *AuditEvent) (*Document, error) {
	var doc *Document
	committing := false
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		// Share-lock the live patient (or case) first. A delete holding the
		// row waits this out, and one under way makes this wait and then
		// read the deleted row, so no live document is left under a deleted
		// owner. The INSERT's own read takes no lock: it would see the owner
		// as it was and succeed once the delete commits.
		var id string
		if nd.CaseID == "" && nd.PatientID == "" {
			return createOrgDocument(ctx, tx, orgID, nd, ev, &doc, &committing)
		}
		if nd.CaseID != "" {
			err := tx.QueryRow(ctx, `
SELECT id FROM cases WHERE id = $1 AND org_id = $2 AND deleted_at IS NULL FOR SHARE`,
				nd.CaseID, orgID).Scan(&id)
			if err != nil {
				return err
			}
			err = tx.QueryRow(ctx, `
INSERT INTO documents (case_id, uploaded_by, original_name, content_type, storage_path, sha256)
SELECT c.id, $3, $4, $5, $6, $7 FROM cases c WHERE c.id = $1 AND c.org_id = $2 AND c.deleted_at IS NULL
RETURNING id`,
				nd.CaseID, orgID, nd.UploadedBy, nd.OriginalName, nd.ContentType, nd.StoragePath, nd.SHA256,
			).Scan(&id)
			if err != nil {
				return err
			}
		} else {
			err := tx.QueryRow(ctx, `
SELECT id FROM patients WHERE id = $1 AND org_id = $2 AND deleted_at IS NULL FOR SHARE`,
				nd.PatientID, orgID).Scan(&id)
			if err != nil {
				return err
			}
			err = tx.QueryRow(ctx, `
INSERT INTO documents (patient_id, uploaded_by, original_name, content_type, storage_path, sha256)
SELECT p.id, $3, $4, $5, $6, $7 FROM patients p WHERE p.id = $1 AND p.org_id = $2 AND p.deleted_at IS NULL
RETURNING id`,
				nd.PatientID, orgID, nd.UploadedBy, nd.OriginalName, nd.ContentType, nd.StoragePath, nd.SHA256,
			).Scan(&id)
			if err != nil {
				return err
			}
		}
		if err := writeAudit(ctx, tx, ev.about(id, nd.PatientID)); err != nil {
			return err
		}
		var err error
		if doc, err = getDocument(ctx, tx, orgID, id); err != nil {
			return err
		}
		committing = true
		return nil
	})
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil && committing {
		return nil, fmt.Errorf("%w: %w", ErrCommitUnknown, err)
	}
	if err != nil {
		return nil, err
	}
	return doc, nil
}

// createOrgDocument is CreateDocument for a document uploaded to the
// organisation, in its transaction: the hint folder is share-locked first
// (as a patient is), and ev records whether there was a hint and, for a
// copy of a live document of the organisation, which one.
func createOrgDocument(ctx context.Context, tx pgx.Tx, orgID string, nd NewDocument, ev *AuditEvent,
	doc **Document, committing *bool) error {
	if nd.HintFolderID != "" {
		var hint string
		err := tx.QueryRow(ctx, `
SELECT id FROM folders
WHERE id = $1 AND org_id = $2 AND kind = 'entity' AND domain = 'medical' AND deleted_at IS NULL
FOR SHARE`, nd.HintFolderID, orgID).Scan(&hint)
		if errors.Is(err, pgx.ErrNoRows) {
			return ErrHintFolder
		}
		if err != nil {
			return err
		}
	}
	var id string
	err := tx.QueryRow(ctx, `
INSERT INTO documents (org_id, hint_folder_id, uploaded_by, original_name, content_type, storage_path, sha256)
VALUES ($1, NULLIF($2, '')::uuid, $3, $4, $5, $6, $7)
RETURNING id`,
		orgID, nd.HintFolderID, nd.UploadedBy, nd.OriginalName, nd.ContentType, nd.StoragePath, nd.SHA256,
	).Scan(&id)
	if err != nil {
		return err
	}
	got, err := getDocument(ctx, tx, orgID, id)
	if err != nil {
		return err
	}
	if got == nil {
		return pgx.ErrNoRows
	}
	if ev != nil {
		if ev.Details == nil {
			ev.Details = map[string]any{}
		}
		ev.Details["hint"] = nd.HintFolderID != ""
		if got.DuplicateOf != nil {
			ev.Details["copy_of"] = *got.DuplicateOf
		}
	}
	if err := writeAudit(ctx, tx, ev.about(id, "")); err != nil {
		return err
	}
	*doc = got
	*committing = true
	return nil
}

// GetDocument returns a live document of a live patient or case of the
// organisation, or nil.
func (s *Store) GetDocument(ctx context.Context, orgID, docID string) (*Document, error) {
	return getDocument(ctx, s.pool, orgID, docID)
}

// getDocument is GetDocument on the pool or inside a transaction.
func getDocument(ctx context.Context, q interface {
	QueryRow(ctx context.Context, sql string, args ...any) pgx.Row
}, orgID, docID string) (*Document, error) {
	return scanDocument(q.QueryRow(ctx, `SELECT `+documentColumns+documentFrom+`
WHERE d.id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL AND p.deleted_at IS NULL`, docID, orgID))
}

// ListPatientDocuments lists a patient's live documents, latest first,
// with the status of each one's insight job and, while it is processing,
// how far it has got. Callers load the patient
// first; the organisation is checked here as well.
func (s *Store) ListPatientDocuments(ctx context.Context, orgID, patientID string) ([]Document, error) {
	rows, err := s.pool.Query(ctx, `SELECT `+documentColumns+`, COALESCE(i.status, 'not_started'),
       pr.node, pr.page, pr.pages`+documentFrom+`
LEFT JOIN insights i ON i.document_id = d.id`+progressOf+`
WHERE d.patient_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL
ORDER BY d.uploaded_at DESC, d.id`, patientID, orgID)
	if err != nil {
		return nil, err
	}
	return scanDocumentList(rows)
}

// scanDocumentList reads a document list: each row's document columns,
// then its status and progress.
func scanDocumentList(rows pgx.Rows) ([]Document, error) {
	defer rows.Close()
	docs := []Document{} // encodes as [] rather than null when empty
	for rows.Next() {
		var status string
		var node *string
		var page, pages *int
		d, err := scanDocument(rows, &status, &node, &page, &pages)
		if err != nil {
			return nil, err
		}
		d.InsightStatus = status
		if node != nil {
			d.Progress = &DocumentProgress{Step: *node, Page: page, Pages: pages}
		}
		docs = append(docs, *d)
	}
	return docs, rows.Err()
}

// SoftDeleteDocument marks a live document of the organisation deleted,
// by the given account, and writes ev in the same transaction. It reports
// whether a row was marked (nothing is written when none was). The row
// and its file stay; every query that shows or uses documents leaves it
// out.
func (s *Store) SoftDeleteDocument(ctx context.Context, orgID, docID, deletedBy string, now time.Time, ev *AuditEvent) (bool, error) {
	var marked bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `
UPDATE documents d SET deleted_at = $4, deleted_by = $3, updated_at = $4
FROM document_owners p
WHERE d.id = $1 AND p.document_id = d.id AND p.org_id = $2 AND d.deleted_at IS NULL`,
			docID, orgID, deletedBy, now)
		if err != nil {
			return err
		}
		if marked = tag.RowsAffected() == 1; !marked {
			return nil
		}
		return writeAudit(ctx, tx, ev)
	})
	if err != nil {
		return false, err
	}
	return marked, nil
}

// StoragePaths lists the stored file of every document, in every
// organisation, for intellidocsctl's check for upload files no row names. It is
// an operator's check, run with the database owner's connection; no API
// handler calls it.
func (s *Store) StoragePaths(ctx context.Context) ([]string, error) {
	rows, err := s.pool.Query(ctx, `SELECT storage_path FROM documents`)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowTo[string])
}

// RebaseUploads points every document whose file was stored under another
// folder at the file of the same name in root, the current uploads folder,
// when that file is there; it returns how many it changed. Uploads are
// stored flat under a random name, so the name finds the file after the
// data folder was moved to another account or restored under another root.
// A row whose file isn't in root (an eval's dataset file, a file really
// missing) is left alone. One transaction; the rows are locked as read.
// See docs/adr/0014-desktop-release.md.
func (s *Store) RebaseUploads(ctx context.Context, root string) (int, error) {
	root = filepath.Clean(root)
	changed := 0
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		rows, err := tx.Query(ctx, `SELECT id, storage_path FROM documents FOR UPDATE`)
		if err != nil {
			return err
		}
		type move struct{ id, path string }
		var moves []move
		for rows.Next() {
			var id, path string
			if err := rows.Scan(&id, &path); err != nil {
				rows.Close()
				return err
			}
			if sameDir(filepath.Dir(filepath.Clean(path)), root) {
				continue
			}
			target := filepath.Join(root, filepath.Base(filepath.Clean(path)))
			if fi, err := os.Lstat(target); err != nil || !fi.Mode().IsRegular() {
				continue
			}
			moves = append(moves, move{id, target})
		}
		rows.Close()
		if err := rows.Err(); err != nil {
			return err
		}
		for _, m := range moves {
			if _, err := tx.Exec(ctx, `UPDATE documents SET storage_path = $2 WHERE id = $1`, m.id, m.path); err != nil {
				return err
			}
		}
		changed = len(moves)
		return nil
	})
	if err != nil {
		return 0, err
	}
	return changed, nil
}

// sameDir compares two cleaned folder paths as the file system does:
// ignoring case on Windows.
func sameDir(a, b string) bool {
	if runtime.GOOS == "windows" {
		return strings.EqualFold(a, b)
	}
	return a == b
}

// exportDocumentsQuery is the select of an export's documents: live ones
// of the organisation's live owners, newest first, each with its status.
// The caller adds which ones.
const exportDocumentsQuery = `SELECT ` + documentColumns + `, COALESCE(i.status, 'not_started'),
       NULL::text, NULL::int, NULL::int` + documentFrom + `
LEFT JOIN insights i ON i.document_id = d.id
WHERE p.org_id = $1 AND d.deleted_at IS NULL AND p.deleted_at IS NULL AND `

// ListFolderDocumentsForExport lists the live documents a folder of the
// organisation holds: those filed in it and those put in it as a custom
// folder, newest first, with their status. Callers load the folder first;
// the organisation is checked here as well. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
func (s *Store) ListFolderDocumentsForExport(ctx context.Context, orgID, folderID string) ([]Document, error) {
	rows, err := s.pool.Query(ctx, exportDocumentsQuery+`(d.folder_id = $2 OR EXISTS (
    SELECT 1 FROM folder_documents fd JOIN folders f ON f.id = fd.folder_id
    WHERE fd.document_id = d.id AND fd.folder_id = $2 AND f.org_id = $1))
ORDER BY d.uploaded_at DESC, d.id`, orgID, folderID)
	if err != nil {
		return nil, err
	}
	return scanDocumentList(rows)
}

// ListDocumentsByID lists the live documents of the organisation among
// ids, newest first, with their status. An id of another organisation's
// document, or of a deleted one, is left out: the caller compares the
// counts.
func (s *Store) ListDocumentsByID(ctx context.Context, orgID string, ids []string) ([]Document, error) {
	rows, err := s.pool.Query(ctx, exportDocumentsQuery+`d.id = ANY($2::uuid[])
ORDER BY d.uploaded_at DESC, d.id`, orgID, ids)
	if err != nil {
		return nil, err
	}
	return scanDocumentList(rows)
}
