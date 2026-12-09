package httpapi

import (
	"context"
	"encoding/json"
	"sort"
	"time"

	"backend/internal/db"
)

// The fake store's chat, following db/chat.go: conversations found through
// their owner's (patient's, case's or folder's) organisation, or their own
// (picked documents), deleted ones and
// deleted owners' left out, one open question per conversation, a delivery written with its
// audit row or not at all.

type fakeChat struct {
	conv    db.ChatConversation
	turns   []*db.ChatTurn
	deleted bool
	org     string // a selection's organisation
}

// chatIn returns the organisation's live conversation; call it holding f.mu.
func (f *fakeStore) chatIn(orgID, id string) *fakeChat {
	c, ok := f.chats[id]
	if !ok || c.deleted || (c.conv.Owner().Selection && c.org != orgID) || !f.ownerIn(orgID, c.conv.Owner()) {
		return nil
	}
	return c
}

// ownerIn reports whether the patient or case is the organisation's and
// live; call it holding f.mu.
func (f *fakeStore) ownerIn(orgID string, owner db.ChatOwner) bool {
	switch {
	case owner.CaseID != "":
		return f.caseIn(orgID, owner.CaseID) != nil
	case owner.FolderID != "":
		return f.folderIn(orgID, owner.FolderID) != nil
	case owner.Selection:
		return true
	}
	return f.patientIn(orgID, owner.PatientID) != nil
}

func (f *fakeStore) StartChatSelection(_ context.Context, orgID, userID string, documentIDs []string, question string, now time.Time) (*db.ChatConversation, string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, "", f.failWith
	}
	for _, id := range documentIDs {
		if f.documentIn(orgID, id) == nil {
			return nil, "", nil
		}
	}
	if f.chats == nil {
		f.chats = map[string]*fakeChat{}
	}
	user := userID
	c := &fakeChat{org: orgID, conv: db.ChatConversation{ID: f.newID(), DocumentIDs: documentIDs,
		StartedBy: &user, CreatedAt: now, UpdatedAt: now}}
	f.chats[c.conv.ID] = c
	t := f.newChatTurn(c, nil, question, now)
	conv := c.conv
	return &conv, t.ID, nil
}

// newChatTurn adds the conversation's next question; call it holding f.mu.
func (f *fakeStore) newChatTurn(c *fakeChat, documentID *string, question string, now time.Time) *db.ChatTurn {
	t := &db.ChatTurn{ID: f.newID(), ConversationID: c.conv.ID, Seq: len(c.turns) + 1,
		DocumentID: documentID, Question: question, Status: "queued",
		Citations: json.RawMessage("[]"), DocumentsRead: []string{}, ToolCalls: map[string]int{},
		CreatedAt: now, CorrectedSince: []string{}, DeletedSince: []string{}}
	c.turns = append(c.turns, t)
	return t
}

func (f *fakeStore) AskChat(_ context.Context, orgID string, owner db.ChatOwner, userID string, conversationID, documentID *string, question string, now time.Time) (*db.ChatConversation, string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, "", f.failWith
	}
	if f.chats == nil {
		f.chats = map[string]*fakeChat{}
	}
	if !f.ownerIn(orgID, owner) {
		return nil, "", nil
	}
	var c *fakeChat
	if conversationID == nil {
		if owner.Selection {
			return nil, "", nil
		}
		user := userID
		c = &fakeChat{conv: db.ChatConversation{ID: f.newID(), PatientID: owner.PatientID, CaseID: owner.CaseID,
			FolderID: owner.FolderID, DocumentID: documentID, StartedBy: &user, CreatedAt: now, UpdatedAt: now}}
		f.chats[c.conv.ID] = c
	} else {
		c = f.chatIn(orgID, *conversationID)
		if c == nil || c.conv.Owner() != owner || *c.conv.StartedBy != userID {
			return nil, "", nil
		}
		for _, t := range c.turns {
			if !t.Ended() {
				return nil, "", db.ErrChatBusy
			}
		}
		c.conv.UpdatedAt = now
	}
	t := f.newChatTurn(c, documentID, question, now)
	conv := c.conv
	return &conv, t.ID, nil
}

func (f *fakeStore) ListChatConversations(_ context.Context, orgID string, owner db.ChatOwner, userID string) ([]db.ChatConversation, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	out := []db.ChatConversation{}
	for id := range f.chats {
		c := f.chatIn(orgID, id)
		if c == nil || c.conv.Owner() != owner || *c.conv.StartedBy != userID {
			continue
		}
		conv := c.conv
		conv.Questions = len(c.turns)
		out = append(out, conv)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].UpdatedAt.After(out[j].UpdatedAt) })
	return out, nil
}

func (f *fakeStore) GetChatConversation(_ context.Context, orgID, id string) (*db.ChatConversation, []db.ChatTurn, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, nil, f.failWith
	}
	c := f.chatIn(orgID, id)
	if c == nil {
		return nil, nil, nil
	}
	conv := c.conv
	turns := make([]db.ChatTurn, len(c.turns))
	for i, t := range c.turns {
		turns[i] = *t
	}
	conv.Questions = len(turns)
	return &conv, turns, nil
}

// chatTurn finds a turn by id; call it holding f.mu.
func (f *fakeStore) chatTurn(id string) *db.ChatTurn {
	for _, c := range f.chats {
		for _, t := range c.turns {
			if t.ID == id {
				return t
			}
		}
	}
	return nil
}

func (f *fakeStore) ExpireChatTurns(_ context.Context, conversationID string, stale, now time.Time) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return f.failWith
	}
	c := f.chats[conversationID]
	for _, t := range c.turns {
		updated := t.CreatedAt
		if t.StartedAt != nil {
			updated = *t.StartedAt
		}
		if !t.Ended() && updated.Before(stale) {
			failure := "stalled"
			t.Status, t.Failure, t.EndedAt = "timed_out", &failure, &now
		}
	}
	return nil
}

func (f *fakeStore) EndChatTurn(_ context.Context, turnID, status, failure string, now time.Time) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return f.failWith
	}
	if t := f.chatTurn(turnID); t != nil && !t.Ended() {
		t.Status, t.Failure, t.EndedAt = status, &failure, &now
	}
	return nil
}

func (f *fakeStore) CancelChatTurn(_ context.Context, conversationID, turnID string, now time.Time) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return false, f.failWith
	}
	t := f.chatTurn(turnID)
	if t == nil || t.ConversationID != conversationID || t.Ended() {
		return false, nil
	}
	t.CancelRequested = true
	if t.Status == "queued" {
		t.Status, t.EndedAt = "cancelled", &now
	}
	return true, nil
}

func (f *fakeStore) DeliverChatTurn(_ context.Context, turnID string, now time.Time, ev *db.AuditEvent) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return false, f.failWith
	}
	t := f.chatTurn(turnID)
	if t == nil || !t.Ended() || t.DeliveredAt != nil {
		return false, nil
	}
	if f.failAudit != nil {
		return false, f.failAudit
	}
	t.DeliveredAt = &now
	f.logAudit(ev)
	return true, nil
}

func (f *fakeStore) SoftDeleteChatConversation(_ context.Context, orgID, id, _ string, now time.Time, ev *db.AuditEvent) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return false, f.failWith
	}
	c := f.chatIn(orgID, id)
	if c == nil {
		return false, nil
	}
	if f.failAudit != nil {
		return false, f.failAudit
	}
	c.deleted = true
	for _, t := range c.turns {
		if !t.Ended() {
			t.CancelRequested = true
			if t.Status == "queued" {
				t.Status, t.EndedAt = "cancelled", &now
			}
		}
	}
	f.logAudit(ev)
	return true, nil
}

// answerChat ends a turn as the AI service would: the outcome, the
// citations, the ids and counts for its audit row.
func (f *fakeStore) answerChat(turnID, status string, answer *string, read []string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	t := f.chatTurn(turnID)
	now := t.CreatedAt.Add(30 * time.Second)
	t.Status, t.Answer, t.EndedAt = status, answer, &now
	t.DocumentsRead, t.ToolCalls = read, map[string]int{"find_values": 1}
	if answer != nil {
		t.Citations = json.RawMessage(`[{"cite":"document:x#p1:4"}]`)
	}
}
