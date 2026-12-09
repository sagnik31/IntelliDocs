package db

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// Folder maps to the `folders` table: the new model of whose a document
// is. An entity folder is a patient's (medical) or a vendor's (finance)
// and carries the entity's optional details; a system folder is
// Unassigned or Other documents; a custom folder is a label. Every method
// takes the caller's organisation and filters on it in SQL, so another
// organisation's folder is never found or changed. A folder's name and
// details are case data: they stay out of logs and audit details. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
type Folder struct {
	ID        string  `json:"id"`
	OrgID     string  `json:"-"`
	Kind      string  `json:"kind"`
	Domain    *string `json:"domain"`
	SystemKey *string `json:"system_key"`
	Name      string  `json:"name"`
	FolderDetails
	CreatedBy *string   `json:"created_by"`
	CreatedAt time.Time `json:"created_at"`
	UpdatedAt time.Time `json:"updated_at"`
	// Documents is how many live documents the folder holds (an entity or
	// system folder's filed ones, a custom folder's members) and Attention
	// how many of them need attention (needs_review or failed); only the
	// folder list sets them.
	Documents *int `json:"documents,omitempty"`
	Attention *int `json:"attention,omitempty"`
}

// FolderDetails are an entity folder's optional details: a patient's MRN,
// date of birth or age, and sex (medical), a vendor's GSTIN (finance).
// The schema refuses details on the wrong kind of folder.
type FolderDetails struct {
	MRN         *string    `json:"mrn"`
	DateOfBirth *time.Time `json:"date_of_birth"`
	AgeYears    *int       `json:"age_years"`
	Sex         *string    `json:"sex"`
	GSTIN       *string    `json:"gstin"`
}

// Folder kinds and system keys (db/schema.sql checks the same).
const (
	FolderEntity = "entity"
	FolderCustom = "custom"
	FolderSystem = "system"

	SystemUnassigned = "unassigned"
	SystemOther      = "other"
)

// NewFolder is a folder to create. An entity folder names its domain and,
// with Key set, files documents by its name from the start (Key is the
// pack's match key of Name, from the AI service).
type NewFolder struct {
	Kind    string
	Domain  string
	Name    string
	Key     string
	Details FolderDetails
}

// FolderName maps to `folder_names`: a name an entity folder files
// documents by. Key is the pack's match key; Name is for display.
type FolderName struct {
	FolderID string    `json:"folder_id"`
	Domain   string    `json:"domain"`
	Key      string    `json:"key"`
	Name     string    `json:"name"`
	AddedBy  *string   `json:"added_by"`
	AddedAt  time.Time `json:"added_at"`
}

// NameTakenError is returned when a filing key already files into another
// folder of the organisation: one key files into one folder.
type NameTakenError struct{ FolderID string }

func (e *NameTakenError) Error() string { return "the name already files into another folder" }

const folderColumns = `f.id, f.org_id, f.kind, f.domain, f.system_key, f.name, f.mrn, f.date_of_birth,
       f.age_years, f.sex, f.gstin, f.created_by, f.created_at, f.updated_at`

func scanFolder(row pgx.Row, extra ...any) (*Folder, error) {
	var f Folder
	err := row.Scan(append([]any{&f.ID, &f.OrgID, &f.Kind, &f.Domain, &f.SystemKey, &f.Name, &f.MRN,
		&f.DateOfBirth, &f.AgeYears, &f.Sex, &f.GSTIN, &f.CreatedBy, &f.CreatedAt, &f.UpdatedAt}, extra...)...)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &f, nil
}

func nullable(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}

// nameTaken turns a filing-key conflict into a NameTakenError naming the
// folder that holds the key.
func nameTaken(ctx context.Context, q pgx.Tx, err error, orgID, domain, key string) error {
	var pe *pgconn.PgError
	if !errors.As(err, &pe) || pe.Code != "23505" || pe.ConstraintName != "folder_names_pkey" {
		return err
	}
	var holder string
	if qerr := q.QueryRow(ctx, `SELECT folder_id FROM folder_names WHERE org_id = $1 AND domain = $2 AND key = $3`,
		orgID, domain, key).Scan(&holder); qerr != nil {
		return err
	}
	return &NameTakenError{FolderID: holder}
}

// CreateFolder adds a folder to the organisation (and, for an entity
// folder with a key, its first filing name), and writes ev with the new
// folder as its target, in one transaction. A key that already files
// elsewhere returns a NameTakenError and creates nothing.
func (s *Store) CreateFolder(ctx context.Context, orgID, createdBy string, nf NewFolder, ev *AuditEvent) (*Folder, error) {
	var f *Folder
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var err error
		f, err = scanFolder(tx.QueryRow(ctx, `
INSERT INTO folders AS f (org_id, kind, domain, name, mrn, date_of_birth, age_years, sex, gstin, created_by)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
RETURNING `+folderColumns, orgID, nf.Kind, nullable(nf.Domain), nf.Name, nf.Details.MRN, nf.Details.DateOfBirth,
			nf.Details.AgeYears, nf.Details.Sex, nf.Details.GSTIN, nullable(createdBy)))
		if err != nil {
			return err
		}
		if nf.Kind == FolderEntity && nf.Key != "" {
			// A savepoint, so a taken key can still be named.
			_, err := tx.Exec(ctx, `SAVEPOINT name_insert`)
			if err != nil {
				return err
			}
			if _, err := tx.Exec(ctx, `
INSERT INTO folder_names (folder_id, org_id, domain, key, name, added_by) VALUES ($1, $2, $3, $4, $5, $6)`,
				f.ID, orgID, nf.Domain, nf.Key, nf.Name, nullable(createdBy)); err != nil {
				if _, rerr := tx.Exec(ctx, `ROLLBACK TO SAVEPOINT name_insert`); rerr != nil {
					return rerr
				}
				return nameTaken(ctx, tx, err, orgID, nf.Domain, nf.Key)
			}
		}
		return writeAudit(ctx, tx, ev.aboutFolder(f.ID))
	})
	if err != nil {
		return nil, err
	}
	return f, nil
}

// aboutFolder sets the event's target and folder to the folder's id. A
// no-op on nil.
func (ev *AuditEvent) aboutFolder(folderID string) *AuditEvent {
	if ev == nil {
		return nil
	}
	ev.TargetID = &folderID
	ev.FolderID = &folderID
	return ev
}

// GetFolder returns the organisation's live folder, or nil.
func (s *Store) GetFolder(ctx context.Context, orgID, folderID string) (*Folder, error) {
	return scanFolder(s.pool.QueryRow(ctx,
		`SELECT `+folderColumns+` FROM folders f WHERE f.id = $1 AND f.org_id = $2 AND f.deleted_at IS NULL`,
		folderID, orgID))
}

// maxFolderList caps the folder list.
const maxFolderList = 2000

// folderDocuments is the SQL for the live documents a folder row f
// holds: the ones it files (entity and system folders) or its members
// (custom folders).
const folderDocuments = `
    FROM documents d
    WHERE d.deleted_at IS NULL
      AND (d.folder_id = f.id
           OR (f.kind = 'custom' AND EXISTS (
                SELECT 1 FROM folder_documents m WHERE m.folder_id = f.id AND m.document_id = d.id)))`

// ListFolders returns the organisation's live folders, filtered by kind
// and domain when given (empty: any), by kind then name, each with its
// count of documents and of those needing attention.
// OrgDomains are the packs the organisation's live documents are read by,
// in name order: the app shows a pack's organisation-wide pages (the spend
// view) only where it has documents.
func (s *Store) OrgDomains(ctx context.Context, orgID string) ([]string, error) {
	rows, err := s.pool.Query(ctx, `
SELECT DISTINCT domain FROM documents
 WHERE org_id = $1 AND deleted_at IS NULL AND domain IS NOT NULL
 ORDER BY domain`, orgID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []string{}
	for rows.Next() {
		var d string
		if err := rows.Scan(&d); err != nil {
			return nil, err
		}
		out = append(out, d)
	}
	return out, rows.Err()
}

func (s *Store) ListFolders(ctx context.Context, orgID, kind, domain string) ([]Folder, error) {
	rows, err := s.pool.Query(ctx, `
SELECT `+folderColumns+`,
       (SELECT count(*)`+folderDocuments+`),
       (SELECT count(*)`+folderDocuments+`
          AND EXISTS (SELECT 1 FROM insights i WHERE i.document_id = d.id AND i.status IN ('needs_review', 'failed')))
FROM folders f
WHERE f.org_id = $1 AND f.deleted_at IS NULL
  AND ($2 = '' OR f.kind = $2) AND ($3 = '' OR f.domain = $3)
ORDER BY f.kind, lower(f.name), f.id
LIMIT $4`, orgID, kind, domain, maxFolderList)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []Folder{}
	for rows.Next() {
		var docs, attention int
		f, err := scanFolder(rows, &docs, &attention)
		if err != nil {
			return nil, err
		}
		f.Documents, f.Attention = &docs, &attention
		out = append(out, *f)
	}
	return out, rows.Err()
}

// FolderUpdate changes a folder's display name, its details, or both;
// a nil field is left as it is. Details replace the folder's whole set.
type FolderUpdate struct {
	Name    *string
	Details *FolderDetails
}

// UpdateFolder changes a live folder of the organisation and writes ev in
// the same transaction. It returns the folder, or nil when there is none.
func (s *Store) UpdateFolder(ctx context.Context, orgID, folderID string, u FolderUpdate, ev *AuditEvent) (*Folder, error) {
	var f *Folder
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var d FolderDetails
		setDetails := u.Details != nil
		if setDetails {
			d = *u.Details
		}
		var err error
		f, err = scanFolder(tx.QueryRow(ctx, `
UPDATE folders AS f SET
    name = COALESCE($3, f.name),
    mrn = CASE WHEN $4 THEN $5 ELSE f.mrn END,
    date_of_birth = CASE WHEN $4 THEN $6::date ELSE f.date_of_birth END,
    age_years = CASE WHEN $4 THEN $7::integer ELSE f.age_years END,
    sex = CASE WHEN $4 THEN $8 ELSE f.sex END,
    gstin = CASE WHEN $4 THEN $9 ELSE f.gstin END,
    updated_at = now()
WHERE f.id = $1 AND f.org_id = $2 AND f.deleted_at IS NULL
RETURNING `+folderColumns, folderID, orgID, u.Name, setDetails, d.MRN, d.DateOfBirth, d.AgeYears, d.Sex, d.GSTIN))
		if err != nil || f == nil {
			return err
		}
		return writeAudit(ctx, tx, ev.aboutFolder(f.ID))
	})
	if err != nil {
		return nil, err
	}
	return f, nil
}

// SoftDeleteFolder marks a live folder of the organisation deleted and
// writes ev in the same transaction. Nothing is removed, and its
// documents are not touched: the caller decides when a folder may go
// (a custom folder's labels go with it, since its members are never read
// again; an entity folder only when empty; a system folder never). It
// reports whether the folder was deleted.
func (s *Store) SoftDeleteFolder(ctx context.Context, orgID, folderID, deletedBy string, now time.Time, ev *AuditEvent) (bool, error) {
	var marked bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `
UPDATE folders SET deleted_at = $3, deleted_by = $4, updated_at = $3
WHERE id = $1 AND org_id = $2 AND deleted_at IS NULL`, folderID, orgID, now, nullable(deletedBy))
		if err != nil {
			return err
		}
		if tag.RowsAffected() == 0 {
			return nil
		}
		marked = true
		return writeAudit(ctx, tx, ev.aboutFolder(folderID))
	})
	return marked, err
}

// ListFolderNames returns a live folder's filing names, oldest first.
func (s *Store) ListFolderNames(ctx context.Context, orgID, folderID string) ([]FolderName, error) {
	rows, err := s.pool.Query(ctx, `
SELECT n.folder_id, n.domain, n.key, n.name, n.added_by, n.added_at
FROM folder_names n JOIN folders f ON f.id = n.folder_id
WHERE n.folder_id = $1 AND f.org_id = $2 AND f.deleted_at IS NULL
ORDER BY n.added_at, n.key`, folderID, orgID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (FolderName, error) {
		var n FolderName
		err := row.Scan(&n.FolderID, &n.Domain, &n.Key, &n.Name, &n.AddedBy, &n.AddedAt)
		return n, err
	})
}

// AddFolderName adds a filing name to a live entity folder of the
// organisation and writes ev in the same transaction. It reports whether
// the folder was found; a key that files elsewhere is a NameTakenError.
func (s *Store) AddFolderName(ctx context.Context, orgID, folderID, key, name, addedBy string, ev *AuditEvent) (bool, error) {
	var found bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var domain string
		err := tx.QueryRow(ctx, `
SELECT domain FROM folders WHERE id = $1 AND org_id = $2 AND kind = 'entity' AND deleted_at IS NULL FOR UPDATE`,
			folderID, orgID).Scan(&domain)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		found = true
		if _, err := tx.Exec(ctx, `SAVEPOINT name_insert`); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `
INSERT INTO folder_names (folder_id, org_id, domain, key, name, added_by) VALUES ($1, $2, $3, $4, $5, $6)`,
			folderID, orgID, domain, key, name, nullable(addedBy)); err != nil {
			if _, rerr := tx.Exec(ctx, `ROLLBACK TO SAVEPOINT name_insert`); rerr != nil {
				return rerr
			}
			return nameTaken(ctx, tx, err, orgID, domain, key)
		}
		return writeAudit(ctx, tx, ev.aboutFolder(folderID))
	})
	return found, err
}

// RemoveFolderName removes one filing name of a live folder of the
// organisation and writes ev in the same transaction. It reports whether
// the name was there.
func (s *Store) RemoveFolderName(ctx context.Context, orgID, folderID, key string, ev *AuditEvent) (bool, error) {
	var removed bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `
DELETE FROM folder_names n USING folders f
WHERE n.folder_id = $1 AND n.key = $3 AND f.id = n.folder_id AND f.org_id = $2 AND f.deleted_at IS NULL`,
			folderID, orgID, key)
		if err != nil {
			return err
		}
		if tag.RowsAffected() == 0 {
			return nil
		}
		removed = true
		return writeAudit(ctx, tx, ev.aboutFolder(folderID))
	})
	return removed, err
}

// AddFolderDocuments labels live documents of the organisation with a
// live custom folder of it, and writes ev (with the count added) in the
// same transaction. Documents already in it, and ids that aren't the
// organisation's live documents, are skipped. It reports whether the
// folder was found and how many were added.
func (s *Store) AddFolderDocuments(ctx context.Context, orgID, folderID string, docIDs []string, addedBy string, ev *AuditEvent) (bool, int, error) {
	var found bool
	var added int
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var id string
		err := tx.QueryRow(ctx, `
SELECT id FROM folders WHERE id = $1 AND org_id = $2 AND kind = 'custom' AND deleted_at IS NULL FOR SHARE`,
			folderID, orgID).Scan(&id)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		found = true
		tag, err := tx.Exec(ctx, `
INSERT INTO folder_documents (folder_id, document_id, added_by)
SELECT $1, d.id, $4
FROM documents d JOIN document_owners o ON o.document_id = d.id
WHERE d.id = ANY($3::uuid[]) AND o.org_id = $2 AND d.deleted_at IS NULL AND o.deleted_at IS NULL
ON CONFLICT DO NOTHING`, folderID, orgID, docIDs, nullable(addedBy))
		if err != nil {
			return err
		}
		added = int(tag.RowsAffected())
		if ev != nil {
			if ev.Details == nil {
				ev.Details = map[string]any{}
			}
			ev.Details["documents"] = added
		}
		return writeAudit(ctx, tx, ev.aboutFolder(folderID))
	})
	return found, added, err
}

// RemoveFolderDocument takes a document's label off a live folder of the
// organisation and writes ev in the same transaction. It reports whether
// the label was there.
func (s *Store) RemoveFolderDocument(ctx context.Context, orgID, folderID, docID string, ev *AuditEvent) (bool, error) {
	var removed bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `
DELETE FROM folder_documents m USING folders f
WHERE m.folder_id = $1 AND m.document_id = $3 AND f.id = m.folder_id AND f.org_id = $2 AND f.deleted_at IS NULL`,
			folderID, orgID, docID)
		if err != nil {
			return err
		}
		if tag.RowsAffected() == 0 {
			return nil
		}
		removed = true
		return writeAudit(ctx, tx, ev.aboutFolder(folderID))
	})
	return removed, err
}

// GetFolderSummary returns the summary of a live entity folder of the
// organisation, as GetPatientSummary does a patient's: all fields nil when
// none was ever asked for, or the folder is another organisation's,
// deleted, or a custom or system folder (which have none). The
// organisation is checked in the SQL. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.
func (s *Store) GetFolderSummary(ctx context.Context, orgID, folderID string) (*PatientSummary, error) {
	var p PatientSummary
	err := s.pool.QueryRow(ctx, `
SELECT fs.html, fs.status, fs.error, fs.updated_at
FROM folder_summaries fs JOIN folders f ON f.id = fs.folder_id
WHERE fs.folder_id = $1 AND f.org_id = $2 AND f.deleted_at IS NULL AND f.kind = 'entity'`,
		folderID, orgID,
	).Scan(&p.HTML, &p.Status, &p.Error, &p.UpdatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return &PatientSummary{}, nil
	}
	if err != nil {
		return nil, err
	}
	return &p, nil
}

// FolderStatuses returns the processing status of each live document
// filed in the organisation's folder ("not_started" when it has none),
// for the summary's print layout.
func (s *Store) FolderStatuses(ctx context.Context, orgID, folderID string) (map[string]string, error) {
	rows, err := s.pool.Query(ctx, `
SELECT d.id::text, COALESCE(i.status, 'not_started')
FROM documents d
JOIN folders f ON f.id = d.folder_id
LEFT JOIN insights i ON i.document_id = d.id
WHERE d.folder_id = $1 AND f.org_id = $2 AND d.org_id = $2 AND d.deleted_at IS NULL`,
		folderID, orgID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := map[string]string{}
	for rows.Next() {
		var id, status string
		if err := rows.Scan(&id, &status); err != nil {
			return nil, err
		}
		out[id] = status
	}
	return out, rows.Err()
}

// FolderRef names a folder a document is in: its app-made folder, or a
// custom folder it is labelled with.
type FolderRef struct {
	ID     string  `json:"id"`
	Name   string  `json:"name"`
	Kind   string  `json:"kind"`
	Domain *string `json:"domain"`
}

// DocumentFolders returns the live folder a document is filed in (nil when
// none) and the live custom folders it is labelled with, by name, all of
// the organisation.
func (s *Store) DocumentFolders(ctx context.Context, orgID, docID string) (*FolderRef, []FolderRef, error) {
	rows, err := s.pool.Query(ctx, `
SELECT f.id::text, f.name, f.kind, f.domain, f.id = d.folder_id
FROM documents d
JOIN folders f ON f.org_id = d.org_id AND f.deleted_at IS NULL
 AND (f.id = d.folder_id
      OR (f.kind = 'custom' AND EXISTS (
          SELECT 1 FROM folder_documents m WHERE m.folder_id = f.id AND m.document_id = d.id)))
WHERE d.id = $1 AND d.org_id = $2 AND d.deleted_at IS NULL
ORDER BY f.name, f.id`, docID, orgID)
	if err != nil {
		return nil, nil, err
	}
	defer rows.Close()
	var filed *FolderRef
	labels := []FolderRef{}
	for rows.Next() {
		var ref FolderRef
		var own bool
		if err := rows.Scan(&ref.ID, &ref.Name, &ref.Kind, &ref.Domain, &own); err != nil {
			return nil, nil, err
		}
		if own {
			filed = &ref
		} else {
			labels = append(labels, ref)
		}
	}
	return filed, labels, rows.Err()
}
