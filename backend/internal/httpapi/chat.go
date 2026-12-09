package httpapi

import (
	"encoding/json"
	"errors"
	"log"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	"backend/internal/authz"
	"backend/internal/db"
)

// Questions about a patient's records (the chat), or about a case of
// another domain pack (a folder of invoices). The API holds the
// conversation and the AI service answers; the browser never calls the AI
// service. A question is stored, handed to the AI service with the
// internal token, and the page polls its turn until it has an outcome.
//
//	POST   /patients/{id}/chat                 ask (a new conversation, or the next question of one)
//	GET    /patients/{id}/chat                 the caller's conversations about the patient (dates and counts)
//	POST   /cases/{id}/chat                    the same, about a case
//	GET    /cases/{id}/chat
//	POST   /folders/{id}/chats                 the same, about a folder (also needs folder.read)
//	GET    /folders/{id}/chats
//	POST   /chats                              ask about picked documents ({document_ids, question}): a new conversation
//	                                           (its next questions: conversation_id with the same body, no document_ids)
//	GET    /chat/{id}                          a conversation with its questions (chat_conversation_read)
//	DELETE /chat/{id}                          hide a conversation
//	GET    /chat/{id}/turns/{turn}             poll a question; its answer once it has one (chat_question)
//	POST   /chat/{id}/turns/{turn}/cancel      stop a question
//
// Every route needs document.read and finds the owner (patient, case or
// folder), the picked documents or the conversation in the caller's
// organisation in SQL; a deleted owner answers 404. Only
// the account that started a conversation may open, continue, cancel or
// delete it, checked against the loaded row. Every question writes one
// chat_question audit row, with ids and counts only, when its outcome is
// first returned (or its conversation next opened); if the row can't be
// written, the answer isn't returned. A case's rows name the case where a
// patient's name the patient, a folder's the folder, and a selection's
// the conversation, with how many documents were picked. See
// docs/adr/0017-questions-on-a-patients-records.md and
// docs/adr/0018-domain-packs.md.

const (
	actChatQuestion         = "chat_question"
	actChatConversationRead = "chat_conversation_read"
	actChatDeleted          = "chat_conversation_deleted"
	targetChat              = "chat_conversation"

	// maxChatQuestion is the longest question, in characters.
	maxChatQuestion = 1000
	// chatStalledAfter is how long a question may go without a word from
	// the AI service (its claim, progress lines, outcome) before the API
	// ends it as timed out: past the 4-minute budget, with room for one
	// slow model call to finish.
	chatStalledAfter = 6 * time.Minute
)

type chatAskRequest struct {
	Question       string  `json:"question"`
	DocumentID     *string `json:"document_id"`
	ConversationID *string `json:"conversation_id"`
	// Picked documents: a selection's first question only (POST /chats).
	DocumentIDs []string `json:"document_ids"`
}

// maxChatSelection is the most documents one selection may pick.
const maxChatSelection = 200

type chatAskResponse struct {
	ConversationID string `json:"conversation_id"`
	TurnID         string `json:"turn_id"`
}

func (s *Server) chatRoutes(owner db.ChatOwner) map[string]methodRoute {
	return map[string]methodRoute{
		http.MethodGet:  {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handleListChats(w, r, owner) }},
		http.MethodPost: {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handleAskChat(w, r, owner) }},
	}
}

// loadChatOwner checks the patient or case is the caller's organisation's
// and live, or answers 404 (or 500) and returns false.
func (s *Server) loadChatOwner(w http.ResponseWriter, r *http.Request, owner db.ChatOwner) bool {
	switch {
	case owner.CaseID != "":
		return s.loadCase(w, r, owner.CaseID) != nil
	case owner.FolderID != "":
		return s.permit(w, r, authz.FolderRead) && s.loadFolder(w, r, owner.FolderID) != nil
	case owner.Selection:
		return true // its conversation is found in the organisation
	}
	return s.loadPatient(w, r, owner.PatientID) != nil
}

// ownsDocument reports whether the question may be asked on the
// document's page: a patient's or case's own document; for a folder or
// picked documents, any of the organisation's (loadDocument checked it),
// read only if it is in the scope.
func ownsDocument(owner db.ChatOwner, doc *db.Document) bool {
	switch {
	case owner.CaseID != "":
		return doc.CaseID != nil && *doc.CaseID == owner.CaseID
	case owner.FolderID != "" || owner.Selection:
		return doc.OrgID != nil
	}
	return doc.PatientID != "" && doc.PatientID == owner.PatientID
}

// chatEvent is an audit event about a conversation's owner: the patient's
// row for a patient, the case's for a case, the folder's for a folder,
// and for picked documents the conversation, with how many were picked.
func (s *Server) chatEvent(r *http.Request, action string, conv *db.ChatConversation) *db.AuditEvent {
	owner := conv.Owner()
	switch {
	case owner.CaseID != "":
		return s.caseEvent(r, action, owner.CaseID)
	case owner.FolderID != "":
		return s.folderEvent(r, action, owner.FolderID)
	case owner.Selection:
		return with(on(s.auditEvent(r, action), targetChat, conv.ID),
			map[string]any{"documents": len(conv.DocumentIDs)})
	}
	return s.patientEvent(r, action, owner.PatientID)
}

func (s *Server) handleAskChat(w http.ResponseWriter, r *http.Request, owner db.ChatOwner) {
	p, _ := principalFromContext(r.Context())
	var req chatAskRequest
	r.Body = http.MaxBytesReader(w, r.Body, 16<<10)
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, "invalid JSON body", http.StatusBadRequest)
		return
	}
	req.Question = strings.TrimSpace(req.Question)
	if req.Question == "" || utf8.RuneCountInString(req.Question) > maxChatQuestion {
		http.Error(w, "a question of 1 to 1000 characters is required", http.StatusBadRequest)
		return
	}
	for _, id := range []*string{req.DocumentID, req.ConversationID} {
		if id != nil && !validUUID(*id) {
			http.Error(w, "invalid id", http.StatusBadRequest)
			return
		}
	}
	if owner.Selection && req.ConversationID == nil {
		if !validSelection(w, req.DocumentIDs) {
			return
		}
	} else if len(req.DocumentIDs) > 0 {
		http.Error(w, "documents are picked only when a conversation begins", http.StatusBadRequest)
		return
	}
	if owner.Selection && req.ConversationID == nil && req.DocumentID != nil {
		http.Error(w, "a selection is not asked on a document's page", http.StatusBadRequest)
		return
	}
	if !s.loadChatOwner(w, r, owner) {
		return
	}
	if req.DocumentID != nil {
		doc := s.loadDocument(w, r, *req.DocumentID)
		if doc == nil {
			return
		}
		if !ownsDocument(owner, doc) {
			http.Error(w, "not found", http.StatusNotFound)
			return
		}
	}
	var conv *db.ChatConversation
	var turnID string
	var err error
	if owner.Selection && req.ConversationID == nil {
		conv, turnID, err = s.db.StartChatSelection(r.Context(), p.OrgID, p.UserID,
			req.DocumentIDs, req.Question, s.now())
	} else {
		conv, turnID, err = s.db.AskChat(r.Context(), p.OrgID, owner, p.UserID,
			req.ConversationID, req.DocumentID, req.Question, s.now())
	}
	if errors.Is(err, db.ErrChatBusy) {
		http.Error(w, "a question is already being answered in this conversation", http.StatusConflict)
		return
	}
	if err != nil {
		log.Printf("AskChat error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if conv == nil {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	if err := s.callInsightsService(r.Context(), "/internal/chat", map[string]string{"turn_id": turnID}); err != nil {
		log.Printf("insights service error (chat): %v", err)
		if err := s.db.EndChatTurn(r.Context(), turnID, "unavailable", "service_unreachable", s.now()); err != nil {
			log.Printf("EndChatTurn error: %v", err)
		}
	}
	writeJSON(w, http.StatusAccepted, chatAskResponse{ConversationID: conv.ID, TurnID: turnID})
}

// validSelection checks a selection's picked documents: 1 to
// maxChatSelection ids, each a UUID, none twice; or answers 400.
func validSelection(w http.ResponseWriter, ids []string) bool {
	if len(ids) == 0 || len(ids) > maxChatSelection {
		http.Error(w, "pick 1 to 200 documents", http.StatusBadRequest)
		return false
	}
	seen := map[string]bool{}
	for _, id := range ids {
		if !validUUID(id) || seen[strings.ToLower(id)] {
			http.Error(w, "invalid or repeated document id", http.StatusBadRequest)
			return false
		}
		seen[strings.ToLower(id)] = true
	}
	return true
}

func (s *Server) handleListChats(w http.ResponseWriter, r *http.Request, owner db.ChatOwner) {
	p, _ := principalFromContext(r.Context())
	if !s.loadChatOwner(w, r, owner) {
		return
	}
	convs, err := s.db.ListChatConversations(r.Context(), p.OrgID, owner, p.UserID)
	if err != nil {
		log.Printf("ListChatConversations error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	// Dates and counts only, no question text: not a read of patient data.
	writeJSON(w, http.StatusOK, convs)
}

// handleChatByID routes /chat/{id}, /chat/{id}/turns/{turn} and
// /chat/{id}/turns/{turn}/cancel.
func (s *Server) handleChatByID(w http.ResponseWriter, r *http.Request) {
	parts := strings.Split(strings.TrimPrefix(r.URL.Path, "/chat/"), "/")
	if parts[0] == "" || len(parts) > 4 {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	for i, part := range parts {
		if (i == 0 || i == 2) && !validUUID(part) {
			http.Error(w, "invalid id", http.StatusBadRequest)
			return
		}
	}
	id := parts[0]
	var routes map[string]methodRoute
	switch {
	case len(parts) == 1:
		routes = map[string]methodRoute{
			http.MethodGet:    {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handleGetChat(w, r, id) }},
			http.MethodDelete: {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handleDeleteChat(w, r, id) }},
		}
	case len(parts) == 3 && parts[1] == "turns":
		turn := parts[2]
		routes = map[string]methodRoute{
			http.MethodGet: {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handlePollChatTurn(w, r, id, turn) }},
		}
	case len(parts) == 4 && parts[1] == "turns" && parts[3] == "cancel":
		turn := parts[2]
		routes = map[string]methodRoute{
			http.MethodPost: {authz.DocumentRead, func(w http.ResponseWriter, r *http.Request) { s.handleCancelChatTurn(w, r, id, turn) }},
		}
	default:
		w.WriteHeader(http.StatusNotFound)
		return
	}
	s.byMethod(routes)(w, r)
}

// loadChat returns the caller's own conversation, with its questions, or
// answers 404 (another account's, another organisation's, deleted) and
// returns nil. A question the AI service stopped working on is ended
// first, so the page never waits on it forever.
func (s *Server) loadChat(w http.ResponseWriter, r *http.Request, id string) (*db.ChatConversation, []db.ChatTurn) {
	p, _ := principalFromContext(r.Context())
	conv, _, err := s.db.GetChatConversation(r.Context(), p.OrgID, id)
	if err == nil && conv != nil && conv.StartedBy != nil && *conv.StartedBy == p.UserID {
		now := s.now()
		err = s.db.ExpireChatTurns(r.Context(), id, now.Add(-chatStalledAfter), now)
		if err == nil {
			var turns []db.ChatTurn
			conv, turns, err = s.db.GetChatConversation(r.Context(), p.OrgID, id)
			if err == nil && conv != nil {
				return conv, turns
			}
		}
	}
	if err != nil {
		log.Printf("GetChatConversation error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return nil, nil
	}
	http.Error(w, "not found", http.StatusNotFound)
	return nil, nil
}

// chatQuestionEvent is a question's audit row: ids, counts, the outcome
// and the time taken; never the question or the answer.
func (s *Server) chatQuestionEvent(r *http.Request, conv *db.ChatConversation, t db.ChatTurn) *db.AuditEvent {
	details := map[string]any{
		"conversation_id": conv.ID,
		"turn_id":         t.ID,
		"outcome":         t.Status,
		"documents_read":  t.DocumentsRead,
		"tools":           t.ToolCalls,
	}
	if t.DocumentID != nil {
		details["document_id"] = *t.DocumentID
	}
	if t.EndedAt != nil {
		details["duration_ms"] = t.EndedAt.Sub(t.CreatedAt).Milliseconds()
	}
	return with(s.chatEvent(r, actChatQuestion, conv), details)
}

// deliver writes the chat_question row of every ended question not yet
// delivered. False (after answering 500) when one couldn't be written.
func (s *Server) deliver(w http.ResponseWriter, r *http.Request, conv *db.ChatConversation, turns []db.ChatTurn) bool {
	for _, t := range turns {
		if !t.Ended() || t.DeliveredAt != nil {
			continue
		}
		if _, err := s.db.DeliverChatTurn(r.Context(), t.ID, s.now(), s.chatQuestionEvent(r, conv, t)); err != nil {
			log.Printf("DeliverChatTurn error: %v", err)
			http.Error(w, "internal error", http.StatusInternalServerError)
			return false
		}
	}
	return true
}

type chatResponse struct {
	*db.ChatConversation
	Turns []db.ChatTurn `json:"turns"`
}

func (s *Server) handleGetChat(w http.ResponseWriter, r *http.Request, id string) {
	conv, turns := s.loadChat(w, r, id)
	if conv == nil || !s.deliver(w, r, conv, turns) {
		return
	}
	ev := with(s.chatEvent(r, actChatConversationRead, conv),
		map[string]any{"conversation_id": conv.ID, "questions": len(turns)})
	if s.recordAudit(w, r, ev) {
		writeJSON(w, http.StatusOK, chatResponse{conv, turns})
	}
}

// chatTurnPending is what a poll returns while a question is open: its
// status and the progress line code wrote, nothing of the answer.
type chatTurnPending struct {
	ID              string  `json:"id"`
	Status          string  `json:"status"`
	Progress        *string `json:"progress"`
	CancelRequested bool    `json:"cancel_requested"`
}

func (s *Server) handlePollChatTurn(w http.ResponseWriter, r *http.Request, id, turnID string) {
	conv, turns := s.loadChat(w, r, id)
	if conv == nil {
		return
	}
	var turn *db.ChatTurn
	for i := range turns {
		if turns[i].ID == turnID {
			turn = &turns[i]
		}
	}
	if turn == nil {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	if !turn.Ended() {
		writeJSON(w, http.StatusOK, chatTurnPending{turn.ID, turn.Status, turn.Progress, turn.CancelRequested})
		return
	}
	if turn.DeliveredAt == nil {
		// The first time its outcome is returned: its audit row, or no answer.
		delivered, err := s.db.DeliverChatTurn(r.Context(), turn.ID, s.now(), s.chatQuestionEvent(r, conv, *turn))
		if err != nil {
			log.Printf("DeliverChatTurn error: %v", err)
			http.Error(w, "internal error", http.StatusInternalServerError)
			return
		}
		if delivered {
			writeJSON(w, http.StatusOK, turn)
			return
		}
	}
	// Returned before: reading it again is a read of the conversation.
	ev := with(s.chatEvent(r, actChatConversationRead, conv),
		map[string]any{"conversation_id": conv.ID, "turn_id": turn.ID})
	if s.recordAudit(w, r, ev) {
		writeJSON(w, http.StatusOK, turn)
	}
}

func (s *Server) handleCancelChatTurn(w http.ResponseWriter, r *http.Request, id, turnID string) {
	conv, _ := s.loadChat(w, r, id)
	if conv == nil {
		return
	}
	stopped, err := s.db.CancelChatTurn(r.Context(), id, turnID, s.now())
	if err != nil {
		log.Printf("CancelChatTurn error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	writeJSON(w, http.StatusOK, map[string]bool{"cancelled": stopped})
}

func (s *Server) handleDeleteChat(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	conv, turns := s.loadChat(w, r, id)
	if conv == nil {
		return
	}
	ev := with(on(s.chatEvent(r, actChatDeleted, conv), targetChat, conv.ID),
		map[string]any{"questions": len(turns)})
	done, err := s.db.SoftDeleteChatConversation(r.Context(), p.OrgID, id, p.UserID, s.now(), ev)
	if err != nil {
		log.Printf("SoftDeleteChatConversation error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	if !done {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}
