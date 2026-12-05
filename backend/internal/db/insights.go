package db

import (
	"context"
	"time"

	"github.com/jackc/pgx/v5"
)

// Insight represents a row in the insights table: where a document's
// processing stands.
type Insight struct {
	DocumentID   string
	HTMLInsights string
	Status       string
	ErrorMessage *string // set by the AI service when status is "failed"
	UpdatedAt    *time.Time
}

// GetInsightByDocumentID returns the insight of a live document of a live
// patient or case of the organisation, or (nil, nil) if there is none. The
// organisation is checked in the SQL, not only by the caller's earlier
// GetDocument. See docs/adr/0008-patient-data-protection.md.
func (s *Store) GetInsightByDocumentID(ctx context.Context, orgID, docID string) (*Insight, error) {
	const q = `
SELECT i.document_id, COALESCE(i.html_insights, ''), i.status, i.error_message, i.updated_at
FROM insights i
JOIN documents d ON d.id = i.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE i.document_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL AND p.deleted_at IS NULL;
`
	var ins Insight
	err := s.pool.QueryRow(ctx, q, docID, orgID).Scan(
		&ins.DocumentID, &ins.HTMLInsights, &ins.Status, &ins.ErrorMessage, &ins.UpdatedAt,
	)
	if err == pgx.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &ins, nil
}
