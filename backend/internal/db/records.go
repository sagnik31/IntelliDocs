package db

import (
	"context"
	"encoding/json"
	"time"

	"github.com/jackc/pgx/v5"
)

// DocumentRecord is a row of document_records: the checked, structured
// record the AI service built from one document, as stored JSON.
type DocumentRecord struct {
	DocumentID    string
	SchemaVersion int
	Record        json.RawMessage
	RunID         *string // the pipeline run that produced it; nil if that run was deleted
	UpdatedAt     time.Time
}

// GetDocumentRecord returns the record of a live document of a live patient
// of the organisation, or (nil, nil) when there is no such document or it
// has no record yet. The organisation is checked in the SQL, not only by the
// caller's earlier GetDocument. See docs/adr/0008-patient-data-protection.md.
func (s *Store) GetDocumentRecord(ctx context.Context, orgID, docID string) (*DocumentRecord, error) {
	const q = `
SELECT r.document_id, r.schema_version, r.record, r.run_id::text, r.updated_at
FROM document_records r
JOIN documents d ON d.id = r.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE r.document_id = $1 AND p.org_id = $2 AND d.deleted_at IS NULL AND p.deleted_at IS NULL;
`
	var r DocumentRecord
	var raw []byte
	err := s.pool.QueryRow(ctx, q, docID, orgID).Scan(
		&r.DocumentID, &r.SchemaVersion, &raw, &r.RunID, &r.UpdatedAt,
	)
	if err == pgx.ErrNoRows {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	r.Record = json.RawMessage(raw)
	return &r, nil
}
