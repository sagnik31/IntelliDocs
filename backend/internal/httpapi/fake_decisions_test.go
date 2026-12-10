package httpapi

import (
	"context"
	"encoding/json"
	"strings"
	"time"

	"backend/internal/db"
)

// The fake store's documents uploaded to no case, and their decision
// trail (the new model), kept apart from helpers_test.go as the folders are.

// createOrgDocument is CreateDocument for a document uploaded to the
// organisation; call it holding f.mu.
func (f *fakeStore) createOrgDocument(orgID string, nd db.NewDocument, ev *db.AuditEvent) (*db.Document, error) {
	if nd.HintFolderID != "" {
		fo := f.folderIn(orgID, nd.HintFolderID)
		if fo == nil || fo.Kind != db.FolderEntity || deref(fo.Domain) != "medical" {
			return nil, db.ErrHintFolder
		}
	}
	now := time.Now()
	org := orgID
	d := &db.Document{
		ID: f.newID(), OrgID: &org, OriginalName: nd.OriginalName, ContentType: nd.ContentType,
		StoragePath: nd.StoragePath, UploadedAt: now, UpdatedAt: now, SHA256: nd.SHA256,
	}
	if nd.HintFolderID != "" {
		hint := nd.HintFolderID
		d.HintFolderID = &hint
	}
	if nd.UploadedBy != "" {
		by := nd.UploadedBy
		d.UploadedBy = &by
		if u, ok := f.users[by]; ok {
			name := u.FullName
			d.UploadedByName = &name
		}
	}
	f.documents[d.ID] = d
	copied := *d
	copied.DuplicateOf = f.duplicateOf(d)
	if ev != nil {
		ev.TargetID = &d.ID
		if ev.Details == nil {
			ev.Details = map[string]any{}
		}
		ev.Details["hint"] = nd.HintFolderID != ""
		if copied.DuplicateOf != nil {
			ev.Details["copy_of"] = *copied.DuplicateOf
		}
		f.logAudit(ev)
	}
	return &copied, nil
}

// latestRoute is a document's latest routing decision; hold f.mu.
func (f *fakeStore) latestRoute(docID string) *db.Decision {
	trail := f.ff().decisions[docID]
	for i := len(trail) - 1; i >= 0; i-- {
		if trail[i].Kind == "route" {
			return &trail[i]
		}
	}
	return nil
}

// addDecision appends a decision to a document's trail (tests use it to
// stand in for the AI service's); hold f.mu.
func (f *fakeStore) addDecision(docID string, d db.Decision) string {
	if d.ID == "" {
		d.ID = f.newID()
	}
	if d.CreatedAt.IsZero() {
		d.CreatedAt = time.Now()
	}
	if d.Evidence == nil {
		d.Evidence = json.RawMessage(`{}`)
	}
	f.ff().decisions[docID] = append(f.ff().decisions[docID], d)
	return d.ID
}

// orgEntry fills a list entry of a document uploaded to no case.
func (f *fakeStore) orgEntry(e *db.DocumentEntry, d *db.Document) {
	e.Domain = d.Domain
	e.FolderID = d.FolderID
	if d.FolderID != nil {
		if fo := f.ff().folders[*d.FolderID]; fo != nil {
			e.FolderName = &fo.Name
		}
	}
	if rt := f.latestRoute(d.ID); rt != nil {
		by, outcome := rt.DecidedBy, rt.Outcome
		e.RouteDecidedBy, e.RouteOutcome = &by, &outcome
	}
}

func (f *fakeStore) needs(e db.DocumentEntry, n string) bool {
	by, outcome := deref(e.RouteDecidedBy), deref(e.RouteOutcome)
	settled := outcome == "undecided" || outcome == "mixed"
	switch n {
	case db.NeedsConfirm:
		return by == "model" && !settled && e.Status != "processing"
	case db.NeedsChoose:
		return by != "" && by != "user" && settled && e.Status != "processing"
	case db.NeedsReview:
		return e.Status == "needs_review"
	}
	return true
}

// entryMatches applies the folder, needs and name filters.
func (f *fakeStore) entryMatches(e db.DocumentEntry, d *db.Document, filter db.DocumentFilter) bool {
	if filter.FolderID != "" && deref(d.FolderID) != filter.FolderID {
		if _, labelled := f.ff().members[filter.FolderID][d.ID]; !labelled {
			return false
		}
	}
	if filter.Needs != "" && !f.needs(e, filter.Needs) {
		return false
	}
	if filter.Query != "" && !strings.Contains(strings.ToLower(d.OriginalName), strings.ToLower(filter.Query)) {
		return false
	}
	return true
}

func (f *fakeStore) CountNeeds(ctx context.Context, orgID string) (db.NeedsCounts, error) {
	entries, err := f.ListDocuments(ctx, orgID, db.DocumentFilter{})
	if err != nil {
		return db.NeedsCounts{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	var c db.NeedsCounts
	for _, e := range entries {
		if f.needs(e, db.NeedsConfirm) {
			c.Confirm++
		}
		if f.needs(e, db.NeedsChoose) {
			c.Choose++
		}
		if f.needs(e, db.NeedsReview) {
			c.Review++
		}
	}
	return c, nil
}

func (f *fakeStore) ListDecisions(_ context.Context, orgID, docID string) ([]db.Decision, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	if f.documentIn(orgID, docID) == nil {
		return nil, nil
	}
	return append([]db.Decision{}, f.ff().decisions[docID]...), nil
}

// orgDocumentFor is a live document of the organisation uploaded to no
// case and whether it is processing, or the store's answer; hold f.mu.
func (f *fakeStore) orgDocumentFor(orgID, docID string) (*db.Document, bool, error) {
	d := f.documentIn(orgID, docID)
	if d == nil {
		return nil, false, nil
	}
	if d.OrgID == nil {
		return nil, false, db.ErrDomainConflict
	}
	ins := f.insights[docID]
	return d, ins != nil && ins.Status == "processing", nil
}

func (f *fakeStore) ConfirmDomain(_ context.Context, orgID, docID string, c db.DomainConfirmation, ev *db.AuditEvent) (*string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return nil, err
	}
	d, processing, err := f.orgDocumentFor(orgID, docID)
	if d == nil || err != nil {
		return nil, err
	}
	latest := f.latestRoute(docID)
	if processing || latest == nil || latest.DecidedBy != "model" {
		return nil, db.ErrDomainConflict
	}
	rec := f.records[docID]
	if rec == nil || !rec.UpdatedAt.Equal(c.RecordUpdatedAt) {
		return nil, db.ErrReviewConflict
	}
	actor, sup := c.ActorID, latest.ID
	id := f.addDecision(docID, db.Decision{ID: c.DecisionID, Kind: "route", Outcome: latest.Outcome, DecidedBy: "user",
		Evidence: json.RawMessage(`{"source":"confirmed"}`), ActorID: &actor, Supersedes: &sup})
	updated := *rec
	updated.Record, updated.UpdatedAt = c.Record, time.Now()
	f.records[docID] = &updated
	if ins := f.insights[docID]; ins != nil {
		ins.Status = c.EndState
		ins.HTMLInsights = c.HTML
	}
	if ev != nil {
		ev = with(ev, map[string]any{"decision_id": id, "domain": latest.Outcome})
		f.logAudit(ev)
	}
	return &id, nil
}

func (f *fakeStore) ChooseDomain(_ context.Context, orgID, docID, domain, actorID string, ev *db.AuditEvent) (*string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return nil, err
	}
	d, processing, err := f.orgDocumentFor(orgID, docID)
	if d == nil || err != nil {
		return nil, err
	}
	if processing {
		return nil, db.ErrDomainConflict
	}
	var sup *string
	if latest := f.latestRoute(docID); latest != nil {
		s := latest.ID
		sup = &s
	}
	actor := actorID
	id := f.addDecision(docID, db.Decision{Kind: "route", Outcome: domain, DecidedBy: "user",
		Evidence: json.RawMessage(`{"source":"chosen"}`), ActorID: &actor, Supersedes: sup})
	from := d.Domain
	if from == "" {
		from = "undecided"
	}
	d.Domain, d.FolderID, d.Placed = domain, nil, false
	if ev != nil {
		ev = with(ev, map[string]any{"from": from, "to": domain, "decision_id": id})
		f.logAudit(ev)
	}
	return &id, nil
}
