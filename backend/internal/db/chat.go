package db

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
)

// Questions about a patient's records (the chat). A conversation is about
// one owner, a patient or another domain pack's case, a folder, or the
// documents picked when it began (a selection), and belongs to the
// account that started it; every query here finds it through its owner's
// organisation (a folder's or a selection's conversation holds its own),
// in SQL, and leaves out deleted conversations and owners.
// The API stores questions and reads answers; the AI service writes the
// answers. See docs/adr/0017-questions-on-a-patients-records.md and
// docs/adr/0018-domain-packs.md.

// ErrChatBusy is returned when the conversation already has a question
// being answered.
var ErrChatBusy = errors.New("a question is already being answered")

// ChatOwner is what a conversation is about: a patient, a case of another
// domain pack, a folder, or picked documents (Selection). Exactly one is
// set.
type ChatOwner struct {
	PatientID string
	CaseID    string
	FolderID  string
	Selection bool
}

// ownerColumn is the conversation column that holds the owner's id, and
// ownerTable the table the owner is found in (constants, never input).
// A selection has neither: it is the conversation itself.
func (o ChatOwner) ownerColumn() (column, table, id string) {
	switch {
	case o.CaseID != "":
		return "case_id", "cases", o.CaseID
	case o.FolderID != "":
		return "folder_id", "folders", o.FolderID
	}
	return "patient_id", "patients", o.PatientID
}

// ChatConversation is a conversation's row, without its turns.
type ChatConversation struct {
	ID        string `json:"id"`
	PatientID string `json:"patient_id,omitempty"`
	CaseID    string `json:"case_id,omitempty"`
	FolderID  string `json:"folder_id,omitempty"`
	// A selection's picked documents (empty for any other owner).
	DocumentIDs []string  `json:"document_ids,omitempty"`
	DocumentID  *string   `json:"document_id"`
	StartedBy   *string   `json:"-"`
	CreatedAt   time.Time `json:"created_at"`
	UpdatedAt   time.Time `json:"updated_at"`
	Questions   int       `json:"questions"`
}

// ChatTurn is one question and what was found for it.
type ChatTurn struct {
	ID              string          `json:"id"`
	ConversationID  string          `json:"conversation_id"`
	Seq             int             `json:"seq"`
	DocumentID      *string         `json:"document_id"`
	Question        string          `json:"question"`
	Status          string          `json:"status"`
	Answer          *string         `json:"answer"`
	Citations       json.RawMessage `json:"citations"`
	Progress        *string         `json:"progress"`
	LeftOut         int             `json:"left_out"`
	DocumentsRead   []string        `json:"-"`
	ToolCalls       map[string]int  `json:"-"`
	Failure         *string         `json:"-"`
	CancelRequested bool            `json:"cancel_requested"`
	CreatedAt       time.Time       `json:"created_at"`
	StartedAt       *time.Time      `json:"-"`
	EndedAt         *time.Time      `json:"ended_at"`
	DeliveredAt     *time.Time      `json:"-"`
	// Citations whose item a clinician corrected after the answer, or
	// whose document was deleted since: the stored chip is checked
	// against the record as it is now.
	CorrectedSince []string `json:"corrected_since"`
	DeletedSince   []string `json:"deleted_since"`
}

// Owner is what the conversation is about.
func (c ChatConversation) Owner() ChatOwner {
	return ChatOwner{PatientID: c.PatientID, CaseID: c.CaseID, FolderID: c.FolderID,
		Selection: c.PatientID == "" && c.CaseID == "" && c.FolderID == ""}
}

// Ended reports whether the question has its outcome.
func (t ChatTurn) Ended() bool { return t.EndedAt != nil }

// AskChat stores a question, in a new conversation when conversationID is
// nil, or as the next question of the caller's own conversation of this
// owner. It returns the conversation and the question's id. The owner
// (and the document, if any) must already have been checked to be the
// organisation's; a conversation that isn't the caller's, or is of
// another owner, is not found (nil, "", nil).
func (s *Store) AskChat(ctx context.Context, orgID string, owner ChatOwner, userID string, conversationID, documentID *string, question string, now time.Time) (*ChatConversation, string, error) {
	column, table, ownerID := owner.ownerColumn()
	// A folder's conversation holds its organisation; a patient's or
	// case's is found through its owner's.
	orgColumn, orgValue := "", ""
	if owner.FolderID != "" {
		orgColumn, orgValue = ", org_id", ", o.org_id"
	}
	var conv *ChatConversation
	var turnID string
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		if conversationID == nil {
			if owner.Selection {
				return nil // begun by StartChatSelection
			}
			c := ChatConversation{}
			err := tx.QueryRow(ctx, `
INSERT INTO chat_conversations (`+column+orgColumn+`, document_id, started_by, created_at, updated_at)
SELECT o.id`+orgValue+`, $3, $4, $5, $5 FROM `+table+` o
WHERE o.id = $1 AND o.org_id = $2 AND o.deleted_at IS NULL
RETURNING id, coalesce(patient_id::text, ''), coalesce(case_id::text, ''),
          coalesce(folder_id::text, ''), document_id, started_by, created_at, updated_at`,
				ownerID, orgID, documentID, userID, now).
				Scan(&c.ID, &c.PatientID, &c.CaseID, &c.FolderID, &c.DocumentID, &c.StartedBy, &c.CreatedAt, &c.UpdatedAt)
			if errors.Is(err, pgx.ErrNoRows) {
				return nil
			}
			if err != nil {
				return err
			}
			conv = &c
		} else {
			c, err := chatConversation(ctx, tx, orgID, *conversationID, true)
			if err != nil || c == nil || c.Owner() != owner || c.StartedBy == nil || *c.StartedBy != userID {
				return err
			}
			if _, err := tx.Exec(ctx, `UPDATE chat_conversations SET updated_at = $2 WHERE id = $1`, c.ID, now); err != nil {
				return err
			}
			c.UpdatedAt = now
			conv = c
		}
		var err error
		turnID, err = addChatTurn(ctx, tx, conv.ID, documentID, userID, question, now)
		return err
	})
	if err != nil {
		return nil, "", err
	}
	if conv == nil {
		return nil, "", nil
	}
	return conv, turnID, nil
}

// addChatTurn stores the conversation's next question.
func addChatTurn(ctx context.Context, tx pgx.Tx, conversationID string, documentID *string, userID, question string, now time.Time) (string, error) {
	var turnID string
	err := tx.QueryRow(ctx, `
INSERT INTO chat_turns (conversation_id, seq, document_id, asked_by, question, created_at, updated_at)
SELECT $1, coalesce(max(seq), 0) + 1, $2, $3, $4, $5, $5 FROM chat_turns WHERE conversation_id = $1
RETURNING id`, conversationID, documentID, userID, question, now).Scan(&turnID)
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) && pgErr.Code == "23505" {
		return "", ErrChatBusy
	}
	return turnID, err
}

// StartChatSelection begins a conversation about the picked documents,
// with its first question, in one transaction. Every document must be
// the organisation's and live, or nothing is stored and it returns
// (nil, "", nil).
func (s *Store) StartChatSelection(ctx context.Context, orgID, userID string, documentIDs []string, question string, now time.Time) (*ChatConversation, string, error) {
	var conv *ChatConversation
	var turnID string
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		c := ChatConversation{}
		if err := tx.QueryRow(ctx, `
INSERT INTO chat_conversations (org_id, started_by, created_at, updated_at)
VALUES ($1, $2, $3, $3) RETURNING id, started_by, created_at, updated_at`,
			orgID, userID, now).Scan(&c.ID, &c.StartedBy, &c.CreatedAt, &c.UpdatedAt); err != nil {
			return err
		}
		tag, err := tx.Exec(ctx, `
INSERT INTO chat_conversation_documents (conversation_id, document_id)
SELECT $1, d.id FROM documents d
WHERE d.id = ANY($2::uuid[]) AND d.org_id = $3 AND d.deleted_at IS NULL`,
			c.ID, documentIDs, orgID)
		if err != nil {
			return err
		}
		if int(tag.RowsAffected()) != len(documentIDs) {
			return errNotAll
		}
		c.DocumentIDs = documentIDs
		if turnID, err = addChatTurn(ctx, tx, c.ID, nil, userID, question, now); err != nil {
			return err
		}
		conv = &c
		return nil
	})
	if errors.Is(err, errNotAll) {
		return nil, "", nil
	}
	if err != nil {
		return nil, "", err
	}
	return conv, turnID, nil
}

// errNotAll rolls a selection back when a picked document isn't the
// organisation's or is deleted.
var errNotAll = errors.New("not every document was found")

// chatOwners joins a conversation to its owner, a patient, a case or a
// folder: o is the owner's organisation (a folder's or a selection's
// conversation holds its own) and deletion.
const chatOwners = `chat_conversations c
LEFT JOIN patients p ON p.id = c.patient_id
LEFT JOIN cases k ON k.id = c.case_id
LEFT JOIN folders f ON f.id = c.folder_id
CROSS JOIN LATERAL (SELECT coalesce(p.org_id, k.org_id, c.org_id) AS org_id,
                           coalesce(p.deleted_at, k.deleted_at, f.deleted_at) AS deleted_at) o`

const chatConversationColumns = `c.id, coalesce(c.patient_id::text, ''), coalesce(c.case_id::text, ''),
       coalesce(c.folder_id::text, ''),
       ARRAY(SELECT s.document_id::text FROM chat_conversation_documents s
             WHERE s.conversation_id = c.id ORDER BY s.document_id),
       c.document_id, c.started_by, c.created_at, c.updated_at`

// chatConversation loads a conversation of the organisation that neither
// it nor its owner is deleted, or nil. forUpdate locks it.
func chatConversation(ctx context.Context, q pgx.Tx, orgID, id string, forUpdate bool) (*ChatConversation, error) {
	lock := ""
	if forUpdate {
		lock = " FOR UPDATE OF c"
	}
	c := ChatConversation{}
	err := q.QueryRow(ctx, `
SELECT `+chatConversationColumns+`
FROM `+chatOwners+`
WHERE c.id = $1 AND o.org_id = $2 AND c.deleted_at IS NULL AND o.deleted_at IS NULL`+lock,
		id, orgID).Scan(&c.ID, &c.PatientID, &c.CaseID, &c.FolderID, &c.DocumentIDs, &c.DocumentID, &c.StartedBy, &c.CreatedAt, &c.UpdatedAt)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	return &c, nil
}

// ListChatConversations lists the caller's conversations about a patient
// or case, newest first: ids, dates and counts only, no question text.
func (s *Store) ListChatConversations(ctx context.Context, orgID string, owner ChatOwner, userID string) ([]ChatConversation, error) {
	column, _, ownerID := owner.ownerColumn()
	rows, err := s.pool.Query(ctx, `
SELECT `+chatConversationColumns+`,
       (SELECT count(*) FROM chat_turns t WHERE t.conversation_id = c.id)
FROM `+chatOwners+`
WHERE c.`+column+` = $1 AND o.org_id = $2 AND c.started_by = $3
  AND c.deleted_at IS NULL AND o.deleted_at IS NULL
ORDER BY c.updated_at DESC, c.id`, ownerID, orgID, userID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	out := []ChatConversation{}
	for rows.Next() {
		var c ChatConversation
		if err := rows.Scan(&c.ID, &c.PatientID, &c.CaseID, &c.FolderID, &c.DocumentIDs, &c.DocumentID, &c.StartedBy, &c.CreatedAt, &c.UpdatedAt, &c.Questions); err != nil {
			return nil, err
		}
		out = append(out, c)
	}
	return out, rows.Err()
}

const chatTurnColumns = `t.id, t.conversation_id, t.seq, t.document_id, t.question, t.status, t.answer,
       t.citations, t.progress, t.left_out, t.documents_read, t.tool_calls, t.failure,
       t.cancel_requested, t.created_at, t.started_at, t.ended_at, t.delivered_at,
       ARRAY(SELECT c ->> 'cite' FROM jsonb_array_elements(t.citations) c
             WHERE EXISTS (SELECT 1 FROM record_reviews rr
                           WHERE rr.document_id::text = c ->> 'document_id'
                             AND rr.item_id = c ->> 'item_id' AND rr.action = 'correct'
                             AND rr.reviewed_at > t.ended_at)),
       ARRAY(SELECT c ->> 'cite' FROM jsonb_array_elements(t.citations) c
             WHERE EXISTS (SELECT 1 FROM documents d
                           WHERE d.id::text = c ->> 'document_id' AND d.deleted_at IS NOT NULL))`

func scanChatTurn(row pgx.Row) (ChatTurn, error) {
	var t ChatTurn
	var read, tools []byte
	err := row.Scan(&t.ID, &t.ConversationID, &t.Seq, &t.DocumentID, &t.Question, &t.Status, &t.Answer,
		&t.Citations, &t.Progress, &t.LeftOut, &read, &tools, &t.Failure,
		&t.CancelRequested, &t.CreatedAt, &t.StartedAt, &t.EndedAt, &t.DeliveredAt,
		&t.CorrectedSince, &t.DeletedSince)
	if err != nil {
		return t, err
	}
	if err := json.Unmarshal(read, &t.DocumentsRead); err != nil {
		return t, err
	}
	if err := json.Unmarshal(tools, &t.ToolCalls); err != nil {
		return t, err
	}
	return t, nil
}

// GetChatConversation returns a conversation of the organisation with its
// questions in order, or nil.
func (s *Store) GetChatConversation(ctx context.Context, orgID, id string) (*ChatConversation, []ChatTurn, error) {
	var conv *ChatConversation
	turns := []ChatTurn{}
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		c, err := chatConversation(ctx, tx, orgID, id, false)
		if err != nil || c == nil {
			return err
		}
		conv = c
		rows, err := tx.Query(ctx, `SELECT `+chatTurnColumns+`
FROM chat_turns t WHERE t.conversation_id = $1 ORDER BY t.seq`, id)
		if err != nil {
			return err
		}
		defer rows.Close()
		for rows.Next() {
			t, err := scanChatTurn(rows)
			if err != nil {
				return err
			}
			turns = append(turns, t)
		}
		return rows.Err()
	})
	if err != nil || conv == nil {
		return nil, nil, err
	}
	conv.Questions = len(turns)
	return conv, turns, nil
}

// ExpireChatTurns ends the conversation's open question as timed out when
// the AI service stopped working on it: queued or running with no update
// since before `stale`. The AI service writes an outcome only while the
// question still runs, so the two can't both end it.
func (s *Store) ExpireChatTurns(ctx context.Context, conversationID string, stale, now time.Time) error {
	_, err := s.pool.Exec(ctx, `
UPDATE chat_turns SET status = 'timed_out', failure = 'stalled', ended_at = $3, updated_at = $3
WHERE conversation_id = $1 AND status IN ('queued', 'running') AND updated_at < $2`,
		conversationID, stale, now)
	return err
}

// EndChatTurn ends a question that is still open with `status` (the AI
// service couldn't be asked, say); a no-op when it already ended.
func (s *Store) EndChatTurn(ctx context.Context, turnID, status, failure string, now time.Time) error {
	_, err := s.pool.Exec(ctx, `
UPDATE chat_turns SET status = $2, failure = $3, ended_at = $4, updated_at = $4
WHERE id = $1 AND status IN ('queued', 'running')`, turnID, status, failure, now)
	return err
}

// CancelChatTurn asks for an open question to stop: a queued one ends at
// once, a running one when the AI service next looks. False when the
// question had already ended.
func (s *Store) CancelChatTurn(ctx context.Context, conversationID, turnID string, now time.Time) (bool, error) {
	tag, err := s.pool.Exec(ctx, `
UPDATE chat_turns
SET cancel_requested = true, updated_at = $3,
    status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
    ended_at = CASE WHEN status = 'queued' THEN $3 ELSE ended_at END
WHERE id = $1 AND conversation_id = $2 AND status IN ('queued', 'running')`,
		turnID, conversationID, now)
	if err != nil {
		return false, err
	}
	return tag.RowsAffected() == 1, nil
}

// DeliverChatTurn marks an ended question delivered and writes its audit
// row (ev, the chat_question event) in the same transaction, the first
// time only. It reports whether this call delivered it. An error means
// nothing was marked or written, and the answer must not be returned.
func (s *Store) DeliverChatTurn(ctx context.Context, turnID string, now time.Time, ev *AuditEvent) (bool, error) {
	var delivered bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `
UPDATE chat_turns SET delivered_at = $2
WHERE id = $1 AND ended_at IS NOT NULL AND delivered_at IS NULL`, turnID, now)
		if err != nil {
			return err
		}
		if delivered = tag.RowsAffected() == 1; !delivered {
			return nil
		}
		return writeAudit(ctx, tx, ev)
	})
	if err != nil {
		return false, err
	}
	return delivered, nil
}

// SoftDeleteChatConversation hides a conversation, cancels a question
// under way and writes ev, in one transaction. False when it wasn't found.
func (s *Store) SoftDeleteChatConversation(ctx context.Context, orgID, id, deletedBy string, now time.Time, ev *AuditEvent) (bool, error) {
	var done bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `
UPDATE chat_conversations c SET deleted_at = $4, deleted_by = $3, updated_at = $4
WHERE c.id = $1 AND c.deleted_at IS NULL
  AND $2 IN (SELECT org_id FROM patients WHERE id = c.patient_id
             UNION ALL SELECT org_id FROM cases WHERE id = c.case_id
             UNION ALL SELECT c.org_id WHERE c.org_id IS NOT NULL)`,
			id, orgID, deletedBy, now)
		if err != nil {
			return err
		}
		if done = tag.RowsAffected() == 1; !done {
			return nil
		}
		if _, err := tx.Exec(ctx, `
UPDATE chat_turns SET cancel_requested = true, updated_at = $2,
    status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
    ended_at = CASE WHEN status = 'queued' THEN $2 ELSE ended_at END
WHERE conversation_id = $1 AND status IN ('queued', 'running')`, id, now); err != nil {
			return err
		}
		return writeAudit(ctx, tx, ev)
	})
	if err != nil {
		return false, err
	}
	return done, nil
}
