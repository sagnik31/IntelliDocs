package db

import (
	"context"
	"errors"
	"testing"
	"time"
)

// The chat's store against Postgres: organisation and account scope in SQL,
// one open question per conversation, a delivery written once with its
// audit row, stalled questions ended, a stored chip checked against the
// record as it is now. See docs/adr/0017-questions-on-a-patients-records.md.

func TestChatScopeOpenQuestionAndDelivery(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	org := mustOrg(t, s)
	u := mustUser(t, s, "chat@hospital.test")
	p := mustPatient(t, s, org, u.ID, "SH-CHAT")
	now := time.Date(2026, 12, 4, 10, 0, 0, 0, time.UTC)

	conv, turn, err := s.AskChat(ctx, org, ChatOwner{PatientID: p.ID}, u.ID, nil, nil, "Hb?", now)
	if err != nil || conv == nil || turn == "" {
		t.Fatalf("AskChat: %v %v %q", conv, err, turn)
	}
	if _, _, err := s.AskChat(ctx, org, ChatOwner{PatientID: p.ID}, u.ID, &conv.ID, nil, "again?", now); !errors.Is(err, ErrChatBusy) {
		t.Fatalf("a second open question: %v", err)
	}
	other := mustUser(t, s, "other@hospital.test")
	if c, _, err := s.AskChat(ctx, org, ChatOwner{PatientID: p.ID}, other.ID, &conv.ID, nil, "x", now); c != nil || err != nil {
		t.Fatalf("another account continued it: %v %v", c, err)
	}
	if c, _, err := s.GetChatConversation(ctx, "00000000-0000-0000-0000-000000000000", conv.ID); c != nil || err != nil {
		t.Fatalf("another organisation opened it: %v %v", c, err)
	}

	// Stalled: no word from the AI service since before the cutoff.
	if err := s.ExpireChatTurns(ctx, conv.ID, now.Add(time.Minute), now.Add(2*time.Minute)); err != nil {
		t.Fatal(err)
	}
	_, turns, err := s.GetChatConversation(ctx, org, conv.ID)
	if err != nil || len(turns) != 1 || turns[0].Status != "timed_out" || !turns[0].Ended() {
		t.Fatalf("after expiry: %+v %v", turns, err)
	}

	delivered, err := s.DeliverChatTurn(ctx, turn, now, ev(org, u.ID, "chat_question"))
	if err != nil || !delivered {
		t.Fatalf("first delivery: %v %v", delivered, err)
	}
	if again, err := s.DeliverChatTurn(ctx, turn, now, ev(org, u.ID, "chat_question")); err != nil || again {
		t.Fatalf("second delivery: %v %v", again, err)
	}
	var rows int
	if err := s.pool.QueryRow(ctx, `SELECT count(*) FROM audit_events WHERE action = 'chat_question'`).Scan(&rows); err != nil || rows != 1 {
		t.Fatalf("chat_question rows = %d %v", rows, err)
	}

	list, err := s.ListChatConversations(ctx, org, ChatOwner{PatientID: p.ID}, u.ID)
	if err != nil || len(list) != 1 || list[0].Questions != 1 {
		t.Fatalf("list = %+v %v", list, err)
	}
	if theirs, _ := s.ListChatConversations(ctx, org, ChatOwner{PatientID: p.ID}, other.ID); len(theirs) != 0 {
		t.Errorf("another account lists %d", len(theirs))
	}
}

func TestAStoredChipIsCheckedAgainstTheRecordAsItIsNow(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	org := mustOrg(t, s)
	u := mustUser(t, s, "chips@hospital.test")
	p := mustPatient(t, s, org, u.ID, "SH-CHIPS")
	doc := mustDocument(t, s, p, u, "a.pdf")
	now := time.Date(2026, 12, 4, 10, 0, 0, 0, time.UTC)
	conv, turn, err := s.AskChat(ctx, org, ChatOwner{PatientID: p.ID}, u.ID, nil, nil, "Hb?", now)
	if err != nil {
		t.Fatal(err)
	}
	cite := "document:" + doc.ID + "#p1:4"
	if _, err := s.pool.Exec(ctx, `
UPDATE chat_turns SET status = 'answered', answer = 'Hb 10.4 (`+cite+`)', ended_at = $2,
    citations = jsonb_build_array(jsonb_build_object('cite', $3::text, 'document_id', $4::text, 'item_id', 'obs-1'))
WHERE id = $1`, turn, now, cite, doc.ID); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `
INSERT INTO record_reviews (document_id, item_id, field, action, original, corrected, reviewer_id, reviewed_at)
VALUES ($1, 'obs-1', 'value_text', 'correct', '10.4', '11.4', $2, $3)`, doc.ID, u.ID, now.Add(time.Hour)); err != nil {
		t.Fatal(err)
	}
	_, turns, err := s.GetChatConversation(ctx, org, conv.ID)
	if err != nil || len(turns[0].CorrectedSince) != 1 || turns[0].CorrectedSince[0] != cite {
		t.Fatalf("corrected since = %+v %v", turns, err)
	}
	if _, err := s.SoftDeleteDocument(ctx, org, doc.ID, u.ID, now, nil); err != nil {
		t.Fatal(err)
	}
	_, turns, _ = s.GetChatConversation(ctx, org, conv.ID)
	if len(turns[0].DeletedSince) != 1 {
		t.Errorf("deleted since = %v", turns[0].DeletedSince)
	}
}

// A conversation about a case of another domain pack is scoped the same
// way: its organisation in SQL, its account, and gone with its case. See
// docs/adr/0018-domain-packs.md.
func TestACaseConversationIsScopedToItsCase(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	org := mustOrg(t, s)
	u := mustUser(t, s, "folder-chat@hospital.test")
	c := mustCase(t, s, org, u.ID, "Office 2026")
	p := mustPatient(t, s, org, u.ID, "SH-FOLDER")
	now := time.Date(2026, 12, 5, 10, 0, 0, 0, time.UTC)
	owner := ChatOwner{CaseID: c.ID}

	conv, _, err := s.AskChat(ctx, org, owner, u.ID, nil, nil, "What do they total?", now)
	if err != nil || conv == nil || conv.CaseID != c.ID || conv.PatientID != "" {
		t.Fatalf("AskChat: %+v %v", conv, err)
	}
	if got, _, err := s.AskChat(ctx, "00000000-0000-0000-0000-000000000000", owner, u.ID, nil, nil, "x", now); got != nil || err != nil {
		t.Fatalf("another organisation asked about the case: %v %v", got, err)
	}
	// Not the patient's: continuing it as the patient's is not found.
	if got, _, err := s.AskChat(ctx, org, ChatOwner{PatientID: p.ID}, u.ID, &conv.ID, nil, "x", now); got != nil || err != nil {
		t.Fatalf("continued as another owner's: %v %v", got, err)
	}
	if list, err := s.ListChatConversations(ctx, org, owner, u.ID); err != nil || len(list) != 1 || list[0].ID != conv.ID {
		t.Fatalf("list = %+v %v", list, err)
	}
	if list, _ := s.ListChatConversations(ctx, org, ChatOwner{PatientID: p.ID}, u.ID); len(list) != 0 {
		t.Errorf("the patient lists the case's conversation: %+v", list)
	}
	if got, _, err := s.GetChatConversation(ctx, org, conv.ID); got == nil || err != nil || got.CaseID != c.ID {
		t.Fatalf("get = %+v %v", got, err)
	}
	if ok, err := s.SoftDeleteChatConversation(ctx, "00000000-0000-0000-0000-000000000000", conv.ID, u.ID, now, ev(org, u.ID, "chat_conversation_deleted")); ok || err != nil {
		t.Fatalf("another organisation deleted it: %v %v", ok, err)
	}

	// Deleting the case hides the conversation.
	if _, _, err := s.SoftDeleteCase(ctx, org, c.ID, u.ID, now, nil); err != nil {
		t.Fatal(err)
	}
	if got, _, err := s.GetChatConversation(ctx, org, conv.ID); got != nil || err != nil {
		t.Fatalf("a deleted case's conversation opened: %+v %v", got, err)
	}
}

// A folder's conversation holds its organisation and is hidden with the
// folder; a selection picks only the organisation's live documents, all
// of them or none.
func TestFolderAndSelectionConversations(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	org := mustOrg(t, s)
	u := mustUser(t, s, "chat@hospital.test")
	now := time.Date(2026, 12, 10, 10, 0, 0, 0, time.UTC)
	medical := "medical"
	f := mustFolder(t, s, org, u.ID, NewFolder{Kind: FolderEntity, Domain: medical, Name: "Asha Rao", Key: "asha rao"})
	a := newModelDocument(t, s, org, u.ID, "/x/a", &medical, &f.ID)
	b := newModelDocument(t, s, org, u.ID, "/x/b", &medical, nil)

	conv, turn, err := s.AskChat(ctx, org, ChatOwner{FolderID: f.ID}, u.ID, nil, &a, "Hb?", now)
	if err != nil || conv == nil || turn == "" || conv.FolderID != f.ID {
		t.Fatalf("AskChat on a folder: %+v %v", conv, err)
	}
	list, err := s.ListChatConversations(ctx, org, ChatOwner{FolderID: f.ID}, u.ID)
	if err != nil || len(list) != 1 || list[0].Owner() != (ChatOwner{FolderID: f.ID}) {
		t.Fatalf("folder list: %+v %v", list, err)
	}
	otherOrg, _ := mustOtherOrg(t, s)
	if c, _, err := s.AskChat(ctx, otherOrg, ChatOwner{FolderID: f.ID}, u.ID, nil, nil, "x", now); c != nil || err != nil {
		t.Fatalf("another organisation asked about the folder: %v %v", c, err)
	}

	sel, selTurn, err := s.StartChatSelection(ctx, org, u.ID, []string{a, b}, "Compare", now)
	if err != nil || sel == nil || selTurn == "" {
		t.Fatalf("StartChatSelection: %+v %v", sel, err)
	}
	got, _, err := s.GetChatConversation(ctx, org, sel.ID)
	if err != nil || got == nil || len(got.DocumentIDs) != 2 || !got.Owner().Selection {
		t.Fatalf("selection: %+v %v", got, err)
	}
	if c, _, err := s.GetChatConversation(ctx, otherOrg, sel.ID); c != nil || err != nil {
		t.Fatalf("another organisation opened the selection: %v %v", c, err)
	}
	theirUser := mustUser(t, s, "them@elsewhere.test")
	theirs := newModelDocument(t, s, otherOrg, theirUser.ID, "/x/theirs", &medical, nil)
	if c, _, err := s.StartChatSelection(ctx, org, u.ID, []string{a, theirs}, "x", now); c != nil || err != nil {
		t.Fatalf("a selection with another organisation's document: %v %v", c, err)
	}
	var n int
	if err := s.pool.QueryRow(ctx, `SELECT count(*) FROM chat_conversations`).Scan(&n); err != nil || n != 2 {
		t.Fatalf("conversations = %d %v (the refused selection must leave none)", n, err)
	}
	if _, _, err := s.AskChat(ctx, org, ChatOwner{Selection: true}, u.ID, &sel.ID, nil, "again?", now); !errors.Is(err, ErrChatBusy) {
		t.Fatalf("a selection's second open question: %v", err)
	}
	done, err := s.SoftDeleteChatConversation(ctx, org, sel.ID, u.ID, now, ev(org, u.ID, "chat_conversation_deleted"))
	if err != nil || !done {
		t.Fatalf("deleting the selection: %v %v", done, err)
	}

	if _, err := s.pool.Exec(ctx, `UPDATE folders SET deleted_at = now() WHERE id = $1`, f.ID); err != nil {
		t.Fatal(err)
	}
	if c, _, err := s.GetChatConversation(ctx, org, conv.ID); c != nil || err != nil {
		t.Fatalf("a deleted folder's conversation: %v %v", c, err)
	}
}
