package db

import (
	"context"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// Case maps to the `cases` table: what a domain pack's documents are
// uploaded to, other than the medical pack's patients (a folder of
// invoices for the finance pack). Its domain is chosen when it is created
// and picks the pack that reads its documents. Every method takes the
// caller's organisation and filters on it in SQL, so another
// organisation's case is not found. See docs/adr/0018-domain-packs.md.
type Case struct {
	ID        string    `json:"id"`
	OrgID     string    `json:"-"`
	Domain    string    `json:"domain"`
	Name      string    `json:"name"`
	CreatedBy *string   `json:"created_by"`
	CreatedAt time.Time `json:"created_at"`
	// Documents is how many live documents the case holds and Attention
	// how many of them need attention (needs_review or failed); only the
	// case list sets them.
	Documents *int `json:"documents,omitempty"`
	Attention *int `json:"attention,omitempty"`
}

// CaseDomains are the domains a case can have: every pack but the
// medical one, whose cases are patients (db/schema.sql checks the same).
var CaseDomains = []string{"finance"}

// KnownCaseDomain reports whether a case can have this domain.
func KnownCaseDomain(domain string) bool {
	for _, d := range CaseDomains {
		if d == domain {
			return true
		}
	}
	return false
}

const caseColumns = `c.id, c.org_id, c.domain, c.name, c.created_by, c.created_at`

func scanCase(row pgx.Row, extra ...any) (*Case, error) {
	var c Case
	err := row.Scan(append([]any{&c.ID, &c.OrgID, &c.Domain, &c.Name, &c.CreatedBy, &c.CreatedAt}, extra...)...)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &c, nil
}

// CreateCase adds a case to the organisation and writes ev (with the new
// case as its target) in the same transaction.
func (s *Store) CreateCase(ctx context.Context, orgID, createdBy, domain, name string, ev *AuditEvent) (*Case, error) {
	var c *Case
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var err error
		c, err = scanCase(tx.QueryRow(ctx, `
INSERT INTO cases AS c (org_id, domain, name, created_by)
VALUES ($1, $2, $3, $4)
RETURNING `+caseColumns, orgID, domain, name, createdBy))
		if err != nil {
			return err
		}
		return writeAudit(ctx, tx, ev.about(c.ID, ""))
	})
	if err != nil {
		return nil, err
	}
	return c, nil
}

// GetCase returns the organisation's live case, or nil.
func (s *Store) GetCase(ctx context.Context, orgID, caseID string) (*Case, error) {
	return scanCase(s.pool.QueryRow(ctx,
		`SELECT `+caseColumns+` FROM cases c WHERE c.id = $1 AND c.org_id = $2 AND c.deleted_at IS NULL`,
		caseID, orgID))
}

// GetCaseSummary returns the summary of a live case of the organisation,
// as GetPatientSummary does a patient's: all fields nil when none was ever
// asked for, or the case is another organisation's or deleted. The
// organisation is checked in the SQL. See docs/adr/0018-domain-packs.md.
func (s *Store) GetCaseSummary(ctx context.Context, orgID, caseID string) (*PatientSummary, error) {
	var p PatientSummary
	err := s.pool.QueryRow(ctx, `
SELECT cs.html, cs.status, cs.error, cs.updated_at
FROM case_summaries cs JOIN cases c ON c.id = cs.case_id
WHERE cs.case_id = $1 AND c.org_id = $2 AND c.deleted_at IS NULL`, caseID, orgID,
	).Scan(&p.HTML, &p.Status, &p.Error, &p.UpdatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return &PatientSummary{}, nil
	}
	if err != nil {
		return nil, err
	}
	return &p, nil
}

// maxCaseList caps the case list.
const maxCaseList = 500

// ListCases returns the organisation's live cases of a domain, newest
// first, each with its count of documents and of those needing attention.
func (s *Store) ListCases(ctx context.Context, orgID, domain string) ([]Case, error) {
	rows, err := s.pool.Query(ctx, `
SELECT `+caseColumns+`,
       (SELECT count(*) FROM documents d WHERE d.case_id = c.id AND d.deleted_at IS NULL),
       (SELECT count(*) FROM documents d JOIN insights i ON i.document_id = d.id
        WHERE d.case_id = c.id AND d.deleted_at IS NULL AND i.status IN ('needs_review', 'failed'))
FROM cases c
WHERE c.org_id = $1 AND c.domain = $2 AND c.deleted_at IS NULL
ORDER BY c.created_at DESC, c.id
LIMIT $3`, orgID, domain, maxCaseList)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []Case{}
	for rows.Next() {
		var docs, attention int
		c, err := scanCase(rows, &docs, &attention)
		if err != nil {
			return nil, err
		}
		c.Documents, c.Attention = &docs, &attention
		out = append(out, *c)
	}
	return out, rows.Err()
}

// SoftDeleteCase marks a live case of the organisation deleted, with each
// of its live documents, at the same time and by the same account, and
// writes ev in the same transaction with the number of documents in its
// details, as SoftDeletePatient does. Nothing is removed. It returns the
// number of documents deleted and whether the case was.
func (s *Store) SoftDeleteCase(ctx context.Context, orgID, caseID, deletedBy string, now time.Time, ev *AuditEvent) (int, bool, error) {
	var docs int
	var marked bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		// Locked first, so an upload can't add a document between the two
		// updates: CreateDocument share-locks the live case before it inserts.
		var id string
		err := tx.QueryRow(ctx, `
SELECT id FROM cases WHERE id = $1 AND org_id = $2 AND deleted_at IS NULL FOR UPDATE`,
			caseID, orgID).Scan(&id)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		tag, err := tx.Exec(ctx, `
UPDATE documents SET deleted_at = $2, deleted_by = $3, updated_at = $2
WHERE case_id = $1 AND deleted_at IS NULL`, caseID, now, deletedBy)
		if err != nil {
			return err
		}
		docs = int(tag.RowsAffected())
		if _, err := tx.Exec(ctx, `
UPDATE cases SET deleted_at = $2, deleted_by = $3 WHERE id = $1`, caseID, now, deletedBy); err != nil {
			return err
		}
		marked = true
		if ev != nil {
			if ev.Details == nil {
				ev.Details = map[string]any{}
			}
			ev.Details["documents"] = docs
		}
		return writeAudit(ctx, tx, ev)
	})
	if err != nil {
		return 0, false, err
	}
	return docs, marked, nil
}

// ListCaseDocuments lists a case's live documents, latest first, as
// ListPatientDocuments lists a patient's. Callers load the case first;
// the organisation is checked here as well.
func (s *Store) ListCaseDocuments(ctx context.Context, orgID, caseID string) ([]Document, error) {
	rows, err := s.pool.Query(ctx, `SELECT `+documentColumns+`, COALESCE(i.status, 'not_started'),
       pr.node, pr.page, pr.pages`+documentFrom+`
LEFT JOIN insights i ON i.document_id = d.id`+progressOf+`
WHERE d.case_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL
ORDER BY d.uploaded_at DESC, d.id`, caseID, orgID)
	if err != nil {
		return nil, err
	}
	return scanDocumentList(rows)
}
