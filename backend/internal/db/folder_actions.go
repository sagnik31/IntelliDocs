package db

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// ----- What a person does to folders and the documents filed in them. -----
//
// Every action is one transaction with its audit row, and every change to
// where a document is filed is a person's filing decision on that document
// (kind file, decided_by user, superseding its latest filing decision). See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md.

// FolderRuleError is an action a folder's rules refuse; its message says
// why in plain words, never with a name.
type FolderRuleError struct{ Msg string }

func (e *FolderRuleError) Error() string { return e.Msg }

func refuse(msg string) error { return &FolderRuleError{Msg: msg} }

// Resolution is a record with a signal resolved by the AI service, to store
// with a move: its record, page and end state, written only if the record
// is unchanged since RecordUpdatedAt.
type Resolution struct {
	Record          json.RawMessage
	HTML            string
	EndState        string
	RecordUpdatedAt time.Time
}

// lockedFolder is the part of a live folder an action needs, locked.
type lockedFolder struct {
	ID, Kind, Domain, SystemKey string
}

func lockFolder(ctx context.Context, tx pgx.Tx, orgID, folderID string) (*lockedFolder, error) {
	var f lockedFolder
	err := tx.QueryRow(ctx, `
SELECT id, kind, COALESCE(domain, ''), COALESCE(system_key, '')
FROM folders WHERE id = $1 AND org_id = $2 AND deleted_at IS NULL FOR UPDATE`, folderID, orgID).
		Scan(&f.ID, &f.Kind, &f.Domain, &f.SystemKey)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, nil
	}
	return &f, err
}

// insertUserFiling writes a person's filing decision putting a document
// into folder target (source moved), superseding its latest filing
// decision; id, when given, is its id.
func insertUserFiling(ctx context.Context, tx pgx.Tx, id, docID, target, actorID string) (string, error) {
	var got string
	err := tx.QueryRow(ctx, `
INSERT INTO decisions (id, document_id, kind, outcome, target_id, decided_by, evidence, actor_id, supersedes)
VALUES (COALESCE(NULLIF($1, '')::uuid, gen_random_uuid()), $2, 'file', 'folder', $3, 'user',
        '{"source": "moved"}'::jsonb, $4,
        (SELECT x.id FROM decisions x WHERE x.document_id = $2 AND x.kind = 'file'
         ORDER BY x.created_at DESC, x.id DESC LIMIT 1))
RETURNING id`, id, docID, target, nullable(actorID)).Scan(&got)
	return got, err
}

func detail(ev *AuditEvent, key string, value any) {
	if ev == nil {
		return
	}
	if ev.Details == nil {
		ev.Details = map[string]any{}
	}
	ev.Details[key] = value
}

// MoveRequest is a person moving one document into an entity folder.
type MoveRequest struct {
	DocumentID string
	FolderID   string
	ActorID    string
	DecisionID string      // the person's decision's id ("" for a new one)
	Resolved   *Resolution // LC-32 resolved, when it leaves Unassigned
}

// MoveDocument puts a live document of the organisation, uploaded to no
// case and not being processed, into a live entity folder of its domain,
// as placed by a person: its filing decision, folder_id and placed, the
// resolved record when given, and ev (with the decision and both folders'
// ids). Returns the decision's id; a FolderRuleError for a move the rules
// refuse; nil and no error when the document or the folder isn't the
// organisation's.
func (s *Store) MoveDocument(ctx context.Context, orgID string, m MoveRequest, ev *AuditEvent) (*string, error) {
	var out *string
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		var domain string
		var from *string
		var orgDoc, processing bool
		err := tx.QueryRow(ctx, `
SELECT COALESCE(d.domain, ''), d.folder_id::text, d.org_id IS NOT NULL, COALESCE(i.status = 'processing', false)
FROM documents d
JOIN document_owners o ON o.document_id = d.id
LEFT JOIN insights i ON i.document_id = d.id
WHERE d.id = $1 AND o.org_id = $2 AND d.deleted_at IS NULL AND o.deleted_at IS NULL
FOR UPDATE OF d`, m.DocumentID, orgID).Scan(&domain, &from, &orgDoc, &processing)
		if errors.Is(err, pgx.ErrNoRows) {
			return nil
		}
		if err != nil {
			return err
		}
		switch {
		case !orgDoc:
			return refuse("this document belongs to a patient or case of the old kind; it can't be moved")
		case processing:
			return refuse("the document is being processed; move it when it is done")
		case domain == "" || domain == "other":
			return refuse("only a medical or finance document can be moved into a folder; choose its domain first")
		}
		to, err := lockFolder(ctx, tx, orgID, m.FolderID)
		if err != nil || to == nil {
			return err
		}
		switch {
		case to.Kind != FolderEntity:
			return refuse("a document can be moved only into a patient's or vendor's folder; label it with a custom folder instead")
		case to.Domain != domain:
			return refuse("the folder is of another domain than the document")
		case from != nil && *from == to.ID:
			return refuse("the document is already in this folder")
		}
		id, err := insertUserFiling(ctx, tx, m.DecisionID, m.DocumentID, to.ID, m.ActorID)
		if err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `UPDATE documents SET folder_id = $2, placed = true WHERE id = $1`,
			m.DocumentID, to.ID); err != nil {
			return err
		}
		if m.Resolved != nil {
			if err := storeResolution(ctx, tx, m.DocumentID, m.Resolved); err != nil {
				return err
			}
		}
		detail(ev, "decision_id", id)
		detail(ev, "to_folder", to.ID)
		if from != nil {
			detail(ev, "from_folder", *from)
		}
		detail(ev, "domain", domain)
		if err := writeAudit(ctx, tx, ev); err != nil {
			return err
		}
		out = &id
		return nil
	})
	return out, err
}

func storeResolution(ctx context.Context, tx pgx.Tx, docID string, r *Resolution) error {
	tag, err := tx.Exec(ctx, `
UPDATE document_records SET record = $2, updated_at = now() WHERE document_id = $1 AND updated_at = $3`,
		docID, []byte(r.Record), r.RecordUpdatedAt)
	if err != nil {
		return err
	}
	if tag.RowsAffected() != 1 {
		return ErrReviewConflict
	}
	_, err = tx.Exec(ctx, `UPDATE insights SET status = $2, html_insights = $3, updated_at = now() WHERE document_id = $1`,
		docID, r.EndState, r.HTML)
	return err
}

// FolderEffect is what a merge or split moved: how many documents and
// filing names, and the folder that holds them now.
type FolderEffect struct {
	FolderID  string `json:"folder_id"`
	Documents int    `json:"documents"`
	Names     int    `json:"names"`
	// Moved are the documents whose filing changed (not a custom folder's
	// labels): each is re-checked, as its checks may depend on its folder.
	Moved []string `json:"-"`
}

// MergeFolders moves everything a live folder holds into another of the
// same kind (and, for entity folders, the same domain) and deletes it, in
// one transaction: an entity folder's documents (each with a person's
// filing decision) and filing names; a custom folder's members (the union).
// The surviving folder keeps its own name and details. System folders are
// never merged. Returns nil and no error when either folder isn't the
// organisation's; a FolderRuleError for a merge the rules refuse.
func (s *Store) MergeFolders(ctx context.Context, orgID, fromID, intoID, actorID string, now time.Time, ev *AuditEvent) (*FolderEffect, error) {
	var out *FolderEffect
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		if fromID == intoID {
			return refuse("a folder can't be merged into itself")
		}
		// Lock in a fixed order, so two opposite merges can't deadlock.
		first, second := fromID, intoID
		if second < first {
			first, second = second, first
		}
		a, err := lockFolder(ctx, tx, orgID, first)
		if err != nil || a == nil {
			return err
		}
		b, err := lockFolder(ctx, tx, orgID, second)
		if err != nil || b == nil {
			return err
		}
		from, into := a, b
		if from.ID != fromID {
			from, into = b, a
		}
		switch {
		case from.Kind == FolderSystem || into.Kind == FolderSystem:
			return refuse("the Unassigned and Other documents folders can't be merged; move their documents instead")
		case from.Kind != into.Kind:
			return refuse("only folders of the same kind can be merged")
		case from.Domain != into.Domain:
			return refuse("only folders of the same domain can be merged")
		}
		effect := &FolderEffect{FolderID: into.ID}
		if from.Kind == FolderCustom {
			tag, err := tx.Exec(ctx, `
INSERT INTO folder_documents (folder_id, document_id, added_by)
SELECT $2, m.document_id, $3 FROM folder_documents m WHERE m.folder_id = $1
ON CONFLICT DO NOTHING`, from.ID, into.ID, nullable(actorID))
			if err != nil {
				return err
			}
			effect.Documents = int(tag.RowsAffected())
			if _, err := tx.Exec(ctx, `DELETE FROM folder_documents WHERE folder_id = $1`, from.ID); err != nil {
				return err
			}
		} else {
			moved, err := moveFiled(ctx, tx, from.ID, into.ID, nil, actorID)
			if err != nil {
				return err
			}
			effect.Documents, effect.Moved = len(moved), moved
			tag, err := tx.Exec(ctx, `UPDATE folder_names SET folder_id = $2 WHERE folder_id = $1`, from.ID, into.ID)
			if err != nil {
				return err
			}
			effect.Names = int(tag.RowsAffected())
		}
		if _, err := tx.Exec(ctx, `
UPDATE folders SET deleted_at = $2, deleted_by = $3, updated_at = $2 WHERE id = $1`,
			from.ID, now, nullable(actorID)); err != nil {
			return err
		}
		detail(ev, "into_folder", into.ID)
		detail(ev, "kind", from.Kind)
		detail(ev, "documents", effect.Documents)
		detail(ev, "names", effect.Names)
		if from.Domain != "" {
			detail(ev, "domain", from.Domain)
		}
		if err := writeAudit(ctx, tx, ev.aboutFolder(from.ID)); err != nil {
			return err
		}
		out = effect
		return nil
	})
	return out, err
}

// moveFiled moves the live documents filed in folder from (all of them, or
// only ids when given) into folder into, as placed, each with a person's
// filing decision. It returns the documents that moved.
func moveFiled(ctx context.Context, tx pgx.Tx, from, into string, ids []string, actorID string) ([]string, error) {
	rows, err := tx.Query(ctx, `
SELECT id FROM documents
WHERE folder_id = $1 AND deleted_at IS NULL AND ($2::uuid[] IS NULL OR id = ANY($2::uuid[]))
ORDER BY id FOR UPDATE`, from, ids)
	if err != nil {
		return nil, err
	}
	moving, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		return nil, err
	}
	for _, id := range moving {
		if _, err := insertUserFiling(ctx, tx, "", id, into, actorID); err != nil {
			return nil, err
		}
	}
	if len(moving) > 0 {
		if _, err := tx.Exec(ctx, `UPDATE documents SET folder_id = $2, placed = true WHERE id = ANY($1::uuid[])`,
			moving, into); err != nil {
			return nil, err
		}
	}
	return moving, nil
}

// SplitRequest is a person splitting an entity folder: a new folder named
// Name, with the chosen documents (filed in the folder) and filing names
// (its keys).
type SplitRequest struct {
	FolderID    string
	Name        string
	DocumentIDs []string
	Keys        []string
	ActorID     string
}

// SplitFolder makes a new entity folder of a live entity folder's domain
// and moves the chosen documents into it as placed (each with a person's
// filing decision) and the chosen filing names with them, in one
// transaction with ev. Documents not filed in the folder and keys it
// doesn't hold are refused. Returns the new folder; nil and no error when
// the folder isn't the organisation's.
func (s *Store) SplitFolder(ctx context.Context, orgID string, sr SplitRequest, ev *AuditEvent) (*Folder, *FolderEffect, error) {
	var f *Folder
	var effect *FolderEffect
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		from, err := lockFolder(ctx, tx, orgID, sr.FolderID)
		if err != nil || from == nil {
			return err
		}
		if from.Kind != FolderEntity {
			return refuse("only a patient's or vendor's folder can be split")
		}
		if len(sr.DocumentIDs) == 0 {
			return refuse("choose at least one document to move into the new folder")
		}
		f, err = scanFolder(tx.QueryRow(ctx, `
INSERT INTO folders AS f (org_id, kind, domain, name, created_by) VALUES ($1, 'entity', $2, $3, $4)
RETURNING `+folderColumns, orgID, from.Domain, sr.Name, nullable(sr.ActorID)))
		if err != nil {
			return err
		}
		moved, err := moveFiled(ctx, tx, from.ID, f.ID, sr.DocumentIDs, sr.ActorID)
		if err != nil {
			return err
		}
		n := len(moved)
		if n != len(uniq(sr.DocumentIDs)) {
			return refuse("some of the chosen documents are not filed in this folder")
		}
		names := 0
		if len(sr.Keys) > 0 {
			tag, err := tx.Exec(ctx, `UPDATE folder_names SET folder_id = $2 WHERE folder_id = $1 AND key = ANY($3)`,
				from.ID, f.ID, sr.Keys)
			if err != nil {
				return err
			}
			names = int(tag.RowsAffected())
			if names != len(uniq(sr.Keys)) {
				return refuse("some of the chosen names don't file into this folder")
			}
		}
		effect = &FolderEffect{FolderID: f.ID, Documents: n, Names: names, Moved: moved}
		detail(ev, "new_folder", f.ID)
		detail(ev, "documents", n)
		detail(ev, "names", names)
		detail(ev, "domain", from.Domain)
		return writeAudit(ctx, tx, ev.aboutFolder(from.ID))
	})
	if err != nil {
		return nil, nil, err
	}
	return f, effect, nil
}

func uniq(ss []string) map[string]bool {
	out := map[string]bool{}
	for _, s := range ss {
		out[s] = true
	}
	return out
}

// DeleteFolder deletes a live folder of the organisation softly, by its
// kind's rule, with ev in one transaction: a custom folder with its labels
// (the documents stay); an entity folder only when it files no live
// document (its filing names go too, so they can file elsewhere); a system
// folder never. Reports whether it was found; a FolderRuleError otherwise.
func (s *Store) DeleteFolder(ctx context.Context, orgID, folderID, actorID string, now time.Time, ev *AuditEvent) (bool, error) {
	var found bool
	err := pgx.BeginFunc(ctx, s.pool, func(tx pgx.Tx) error {
		f, err := lockFolder(ctx, tx, orgID, folderID)
		if err != nil || f == nil {
			return err
		}
		found = true
		switch f.Kind {
		case FolderSystem:
			return refuse("the Unassigned and Other documents folders can't be deleted")
		case FolderEntity:
			var n int
			if err := tx.QueryRow(ctx, `SELECT count(*) FROM documents WHERE folder_id = $1 AND deleted_at IS NULL`,
				f.ID).Scan(&n); err != nil {
				return err
			}
			if n > 0 {
				return refuse("the folder still holds documents; merge it into another folder or move them first")
			}
			if _, err := tx.Exec(ctx, `DELETE FROM folder_names WHERE folder_id = $1`, f.ID); err != nil {
				return err
			}
		case FolderCustom:
			if _, err := tx.Exec(ctx, `DELETE FROM folder_documents WHERE folder_id = $1`, f.ID); err != nil {
				return err
			}
		}
		if _, err := tx.Exec(ctx, `UPDATE folders SET deleted_at = $2, deleted_by = $3, updated_at = $2 WHERE id = $1`,
			f.ID, now, nullable(actorID)); err != nil {
			return err
		}
		detail(ev, "kind", f.Kind)
		return writeAudit(ctx, tx, ev.aboutFolder(f.ID))
	})
	return found, err
}

// PlacedDocuments lists the live documents a person placed in one of the
// organisation's folders (moved there, or uploaded for it): the documents
// a change of the folder's details re-checks.
func (s *Store) PlacedDocuments(ctx context.Context, orgID, folderID string) ([]string, error) {
	rows, err := s.pool.Query(ctx, `
SELECT id FROM documents
WHERE org_id = $1 AND folder_id = $2 AND placed AND deleted_at IS NULL
ORDER BY id`, orgID, folderID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowTo[string])
}
