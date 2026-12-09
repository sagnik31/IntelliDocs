package db

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// ----- The decision trail. See docs/adr/0019-intellidocs-routing-filing-and-folders.md. -----
//
// Routing and filing decisions are written by the AI service (a rule's or
// the embedding model's) and by this API (a person's). The trail is
// append-only: a person's decision names the one it supersedes. Evidence
// holds rule names, scores, hashes and lines, never text.

// Decision is one row of a document's decision trail.
type Decision struct {
	ID         string          `json:"id"`
	Kind       string          `json:"kind"`    // route or file
	Outcome    string          `json:"outcome"` // a domain or state; a filing outcome
	TargetID   *string         `json:"target_id"`
	DecidedBy  string          `json:"decided_by"` // rule, model or user
	Evidence   json.RawMessage `json:"evidence"`
	RunID      *string         `json:"run_id"`
	ActorID    *string         `json:"actor_id"`
	ActorName  *string         `json:"actor_name"`
	Supersedes *string         `json:"supersedes"`
	CreatedAt  time.Time       `json:"created_at"`
}

// ErrDomainConflict is returned when a document's domain can't be confirmed
// or changed now: it is being processed, it belongs to a patient or case
// (whose domain is its owner's), or its latest routing decision isn't one a
// person may confirm. Nothing is written.
var ErrDomainConflict = errors.New("the document's domain can't be changed now")

const decisionColumns = `x.id, x.kind, x.outcome, x.target_id::text, x.decided_by, x.evidence,
       x.run_id::text, x.actor_id::text, u.full_name, x.supersedes::text, x.created_at`

func scanDecision(row pgx.Row) (Decision, error) {
	var d Decision
	err := row.Scan(&d.ID, &d.Kind, &d.Outcome, &d.TargetID, &d.DecidedBy, &d.Evidence,
		&d.RunID, &d.ActorID, &d.ActorName, &d.Supersedes, &d.CreatedAt)
	return d, err
}

// ListDecisions is a live document's decision trail, oldest first, for a
// document of the organisation (nil for another's or a deleted one).
func (s *Store) ListDecisions(ctx context.Context, orgID, docID string) ([]Decision, error) {
	var found bool
	err := s.pool.QueryRow(ctx, `
SELECT true FROM documents d JOIN document_owners o ON o.document_id = d.id
WHERE d.id = $1 AND o.org_id = $2 AND d.deleted_at IS NULL AND o.deleted_at IS NULL`,
		docID, orgID).Scan(&found)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, `SELECT `+decisionColumns+`
FROM decisions x LEFT JOIN staff_users u ON u.id = x.actor_id
WHERE x.document_id = $1
ORDER BY x.created_at, x.id`, docID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []Decision{}
	for rows.Next() {
		d, err := scanDecision(rows)
		if err != nil {
			return nil, err
		}
		out = append(out, d)
	}
	return out, rows.Err()
}

// latestRoute is the document's current routing decision, read in tx.
func latestRoute(ctx context.Context, tx pgx.Tx, docID string) (*Decision, error) {
	d, err := scanDecision(tx.QueryRow(ctx, `SELECT `+decisionColumns+`
FROM decisions x LEFT JOIN staff_users u ON u.id = x.actor_id
WHERE x.document_id = $1 AND x.kind = 'route'
ORDER BY x.created_at DESC, x.id DESC LIMIT 1`, docID))
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &d, nil
}

// lockUnplacedDocument locks a live document of the organisation uploaded
// to no case, and returns its domain ("" when undecided) and whether it is
// being processed; ErrDomainConflict for a patient's or case's document,
// pgx.ErrNoRows for none.
func lockUnplacedDocument(ctx context.Context, tx pgx.Tx, orgID, docID string) (string, bool, error) {
	var domain string
	var orgDoc, processing bool
	err := tx.QueryRow(ctx, `
SELECT COALESCE(d.domain, ''), d.org_id IS NOT NULL, COALESCE(i.status = 'processing', false)
FROM documents d
JOIN document_owners o ON o.document_id = d.id
LEFT JOIN insights i ON i.document_id = d.id
WHERE d.id = $1 AND o.org_id = $2 AND d.deleted_at IS NULL AND o.deleted_at IS NULL
FOR UPDATE OF d`, docID, orgID).Scan(&domain, &orgDoc, &processing)
	if err != nil {
		return "", false, err
	}
	if !orgDoc {
		return "", false, ErrDomainConflict
	}
	return domain, processing, nil
}

// insertUserRoute writes a person's routing decision; id, when given, is its
// id (else the database makes one).
func insertUserRoute(ctx context.Context, tx pgx.Tx, id, docID, outcome, source, actorID string, supersedes *string) (string, error) {
	evidence, _ := json.Marshal(map[string]string{"source": source})
	var got string
	err := tx.QueryRow(ctx, `
INSERT INTO decisions (id, document_id, kind, outcome, decided_by, evidence, actor_id, supersedes)
VALUES (COALESCE(NULLIF($1, '')::uuid, gen_random_uuid()), $2, 'route', $3, 'user', $4::jsonb, $5, $6)
RETURNING id`,
		id, docID, outcome, string(evidence), actorID, supersedes).Scan(&got)
	return got, err
}

// DomainConfirmation is a person's confirmation of the domain the embedding
// model chose: the record with the signal resolved, as the AI service
// returned it, its page and its end state.
type DomainConfirmation struct {
	Record          json.RawMessage
	HTML            string
	EndState        string // checks_passed or needs_review
	RecordUpdatedAt time.Time
	ActorID         string
	DecisionID      string // the person's decision's id, given to the AI service
}

// ConfirmDomain stores a confirmation in one transaction: the person's
// routing decision superseding the model's, the record (only if its
// updated_at is still c.RecordUpdatedAt), the page and status, and ev
// (given the decision's id in its details). It returns the decision's id,
// ErrDomainConflict when the document is being processed or its latest
// routing decision isn't the model's, ErrReviewConflict when the record
// changed, or nil and no error for no such document.
func (s *Store) ConfirmDomain(ctx context.Context, orgID, docID string, c DomainConfirmation, ev *AuditEvent) (*string, error) {
	var out *string
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		_, processing, err := lockUnplacedDocument(ctx, tx, orgID, docID)
		if err != nil {
			return err
		}
		latest, err := latestRoute(ctx, tx, docID)
		if err != nil {
			return err
		}
		if processing || latest == nil || latest.DecidedBy != "model" {
			return ErrDomainConflict
		}
		id, err := insertUserRoute(ctx, tx, c.DecisionID, docID, latest.Outcome, "confirmed", c.ActorID, &latest.ID)
		if err != nil {
			return err
		}
		tag, err := tx.Exec(ctx, `
UPDATE document_records SET record = $2, updated_at = now()
WHERE document_id = $1 AND updated_at = $3`, docID, []byte(c.Record), c.RecordUpdatedAt)
		if err != nil {
			return err
		}
		if tag.RowsAffected() != 1 {
			return ErrReviewConflict
		}
		if _, err := tx.Exec(ctx, `
UPDATE insights SET status = $2, html_insights = $3, updated_at = now() WHERE document_id = $1`,
			docID, c.EndState, c.HTML); err != nil {
			return err
		}
		if ev != nil {
			if ev.Details == nil {
				ev.Details = map[string]any{}
			}
			ev.Details["decision_id"] = id
			ev.Details["domain"] = latest.Outcome
		}
		if err := writeAudit(ctx, tx, ev); err != nil {
			return err
		}
		out = &id
		return nil
	})
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	return out, err
}

// ChooseDomain stores a person's choice of a document's domain in one
// transaction: their routing decision (superseding the latest), the
// document's domain, its folder and placement cleared (a folder of another
// domain no longer fits; the next run files it again), and ev (with from,
// to and the decision's id). Returns the decision's id, ErrDomainConflict
// while the document is processed or for a patient's or case's document,
// or nil and no error for no such document. The caller requests the run.
func (s *Store) ChooseDomain(ctx context.Context, orgID, docID, domain, actorID string, ev *AuditEvent) (*string, error) {
	var out *string
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		from, processing, err := lockUnplacedDocument(ctx, tx, orgID, docID)
		if err != nil {
			return err
		}
		if processing {
			return ErrDomainConflict
		}
		latest, err := latestRoute(ctx, tx, docID)
		if err != nil {
			return err
		}
		var supersedes *string
		if latest != nil {
			supersedes = &latest.ID
		}
		id, err := insertUserRoute(ctx, tx, "", docID, domain, "chosen", actorID, supersedes)
		if err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `
UPDATE documents SET domain = $2, folder_id = NULL, placed = false, updated_at = now() WHERE id = $1`,
			docID, domain); err != nil {
			return err
		}
		if ev != nil {
			if ev.Details == nil {
				ev.Details = map[string]any{}
			}
			if from == "" {
				from = "undecided"
			}
			ev.Details["from"] = from
			ev.Details["to"] = domain
			ev.Details["decision_id"] = id
		}
		if err := writeAudit(ctx, tx, ev); err != nil {
			return err
		}
		out = &id
		return nil
	})
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	return out, err
}
