package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"net/url"
	"strings"
	"time"
	"unicode/utf8"

	"backend/internal/authz"
	"backend/internal/db"
)

// ----- What a person does to folders: create, read, rename, details, filing
// names, labels, merge, split, delete, and a document's move. Every action
// is one transaction with its audit row (folder ids, counts and the domain,
// never a name or a filing key); every change to where a document is filed
// is a person's filing decision. See
// docs/adr/0019-intellidocs-routing-filing-and-folders.md. -----

const (
	actFolderCreated        = "folder_created"
	actFolderViewed         = "folder_viewed"
	actFolderRenamed        = "folder_renamed"
	actFolderDetailsChanged = "folder_details_changed"
	actFolderNameAdded      = "folder_name_added"
	actFolderNameRemoved    = "folder_name_removed"
	actFolderMerged         = "folder_merged"
	actFolderSplit          = "folder_split"
	actFolderDeleted        = "folder_deleted"
	actDocumentMoved        = "document_moved"
	actDocumentLabelled     = "document_labelled"
	actDocumentUnlabelled   = "document_unlabelled"
	targetFolder            = "folder"

	maxFolderBody   = 1 << 15
	maxFolderName   = 200
	maxLabelBatch   = 500
	resolvedOnPlace = "LC-32" // no name could file it: a person chose its folder
)

// handleFolderByID routes /folders/{id} and its sub-paths.
func (s *Server) handleFolderByID(w http.ResponseWriter, r *http.Request) {
	parts := strings.Split(strings.TrimPrefix(r.URL.EscapedPath(), "/folders/"), "/")
	if parts[0] == "" || len(parts) > 3 {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	if !validUUID(parts[0]) {
		http.Error(w, "invalid folder id", http.StatusBadRequest)
		return
	}
	id := parts[0]
	h := func(f func(http.ResponseWriter, *http.Request, string)) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) { f(w, r, id) }
	}
	var routes map[string]methodRoute
	switch {
	case len(parts) == 1:
		routes = map[string]methodRoute{
			http.MethodGet:    {authz.FolderRead, h(s.handleGetFolder)},
			http.MethodPatch:  {authz.FolderWrite, h(s.handleUpdateFolder)},
			http.MethodDelete: {authz.FolderDelete, h(s.handleDeleteFolder)},
		}
	case len(parts) == 2 && parts[1] == "documents":
		routes = map[string]methodRoute{
			http.MethodGet:  {authz.DocumentRead, h(s.handleFolderDocuments)},
			http.MethodPost: {authz.FolderWrite, h(s.handleLabelDocuments)},
		}
	case len(parts) == 3 && parts[1] == "documents" && validUUID(parts[2]):
		doc := parts[2]
		routes = map[string]methodRoute{
			http.MethodDelete: {authz.FolderWrite, func(w http.ResponseWriter, r *http.Request) {
				s.handleUnlabelDocument(w, r, id, doc)
			}},
		}
	case len(parts) == 2 && parts[1] == "names":
		routes = map[string]methodRoute{http.MethodPost: {authz.FolderWrite, h(s.handleAddFolderName)}}
	case len(parts) == 3 && parts[1] == "names":
		key, err := url.PathUnescape(parts[2])
		if err != nil || key == "" {
			http.Error(w, "invalid name key", http.StatusBadRequest)
			return
		}
		routes = map[string]methodRoute{http.MethodDelete: {authz.FolderWrite, func(w http.ResponseWriter, r *http.Request) {
			s.handleRemoveFolderName(w, r, id, key)
		}}}
	case len(parts) == 2 && parts[1] == "summary":
		routes = map[string]methodRoute{
			http.MethodGet:  {authz.SummaryRead, h(s.handleGetFolderSummary)},
			http.MethodPost: {authz.SummaryGenerate, h(s.handleGenerateFolderSummary)},
		}
	case len(parts) == 3 && parts[1] == "summary" && parts[2] == "print":
		routes = map[string]methodRoute{http.MethodGet: {authz.SummaryRead, h(s.handlePrintFolderSummary)}}
	case len(parts) == 2 && parts[1] == "export":
		// document.read here, folder.read in handleExportFolder.
		routes = map[string]methodRoute{http.MethodGet: {authz.DocumentRead, h(s.handleExportFolder)}}
	case len(parts) == 2 && parts[1] == "chats":
		// document.read here, folder.read in loadChatOwner.
		routes = s.chatRoutes(db.ChatOwner{FolderID: id})
	case len(parts) == 2 && parts[1] == "merge":
		routes = map[string]methodRoute{http.MethodPost: {authz.FolderWrite, h(s.handleMergeFolder)}}
	case len(parts) == 2 && parts[1] == "split":
		routes = map[string]methodRoute{http.MethodPost: {authz.FolderWrite, h(s.handleSplitFolder)}}
	default:
		w.WriteHeader(http.StatusNotFound)
		return
	}
	s.byMethod(routes)(w, r)
}

// folderEvent is an audit event about one folder.
func (s *Server) folderEvent(r *http.Request, action, folderID string) *db.AuditEvent {
	ev := on(s.auditEvent(r, action), targetFolder, folderID)
	if folderID != "" {
		ev.FolderID = &folderID
	}
	return ev
}

// loadFolder returns the caller's organisation's live folder, or answers
// 404 (or 500) and returns nil.
func (s *Server) loadFolder(w http.ResponseWriter, r *http.Request, id string) *db.Folder {
	p, _ := principalFromContext(r.Context())
	f, err := s.db.GetFolder(r.Context(), p.OrgID, id)
	if err != nil {
		log.Printf("GetFolder error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return nil
	}
	if f == nil {
		http.Error(w, "not found", http.StatusNotFound)
		return nil
	}
	return f
}

// decodeBody reads a small JSON body into v, refusing unknown fields.
func decodeBody(w http.ResponseWriter, r *http.Request, v any) bool {
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxFolderBody))
	dec.DisallowUnknownFields()
	if err := dec.Decode(v); err != nil {
		http.Error(w, "invalid JSON body", http.StatusBadRequest)
		return false
	}
	return true
}

// folderName is a display name with its spaces tidied, or "" and a reason.
func folderName(raw string) (string, string) {
	name := strings.Join(strings.Fields(raw), " ")
	switch {
	case name == "":
		return "", "name is required"
	case utf8.RuneCountInString(name) > maxFolderName:
		return "", "name is too long (max 200 characters)"
	}
	return name, ""
}

// detailsInput is an entity folder's details as a person gives them: a
// patient's MRN, date of birth or age and sex, a vendor's GSTIN. Absent or
// null fields are cleared: details replace the folder's whole set.
type detailsInput struct {
	MRN         *string `json:"mrn"`
	DateOfBirth *string `json:"date_of_birth"`
	AgeYears    *int    `json:"age_years"`
	Sex         *string `json:"sex"`
	GSTIN       *string `json:"gstin"`
}

// details checks the input for a folder of the domain and returns the
// details to store, or a reason they're refused.
func (in detailsInput) details(domain string, today time.Time) (db.FolderDetails, string) {
	var d db.FolderDetails
	tidy := func(p *string) *string {
		if p == nil {
			return nil
		}
		v := strings.Join(strings.Fields(*p), " ")
		if v == "" {
			return nil
		}
		return &v
	}
	switch domain {
	case "medical":
		if in.GSTIN != nil {
			return d, "a patient's folder has no GSTIN"
		}
		f := db.PatientFields{FullName: "x", DateOfBirth: tidy(in.DateOfBirth), AgeYears: in.AgeYears, Sex: tidy(in.Sex)}
		if m := tidy(in.MRN); m != nil {
			f.MRN = *m
		}
		if msg := checkPatientFields(f, today); msg != "" {
			return d, msg
		}
		d.MRN, d.AgeYears, d.Sex = tidy(in.MRN), in.AgeYears, f.Sex
		if f.DateOfBirth != nil {
			dob, _ := time.ParseInLocation("2006-01-02", *f.DateOfBirth, time.UTC)
			d.DateOfBirth = &dob
		}
	case "finance":
		if in.MRN != nil || in.DateOfBirth != nil || in.AgeYears != nil || in.Sex != nil {
			return d, "a vendor's folder has only a GSTIN"
		}
		if g := tidy(in.GSTIN); g != nil {
			v := strings.ToUpper(strings.ReplaceAll(*g, " ", ""))
			if !gstinShape(v) {
				return d, "gstin must be 15 letters and digits"
			}
			d.GSTIN = &v
		}
	default:
		return d, "only a patient's or vendor's folder has details"
	}
	return d, ""
}

func gstinShape(v string) bool {
	if len(v) != 15 {
		return false
	}
	for _, c := range v {
		if (c < '0' || c > '9') && (c < 'A' || c > 'Z') {
			return false
		}
	}
	return true
}

// matchKey asks the AI service for the key a name files documents by in a
// domain (the pack's own rule). "" when the name can't file a document.
func (s *Server) matchKey(r *http.Request, domain, name string) (string, error) {
	var out struct {
		Key *string `json:"key"`
	}
	status, detail, err := s.callInsightsServiceJSON(r.Context(), "/internal/match-key",
		map[string]string{"domain": domain, "name": name}, &out)
	if err != nil {
		return "", err
	}
	if status != http.StatusOK {
		return "", errors.New(detail)
	}
	if out.Key == nil {
		return "", nil
	}
	return *out.Key, nil
}

// nameTaken answers 409 for a filing name that files into another folder,
// naming that folder so the screen can offer a merge.
func nameTaken(w http.ResponseWriter, err error) bool {
	var taken *db.NameTakenError
	if !errors.As(err, &taken) {
		return false
	}
	writeJSON(w, http.StatusConflict, map[string]any{
		"error":     "documents with this name already file into another folder; merge the two instead",
		"folder_id": taken.FolderID,
	})
	return true
}

// folderRefused answers 409 with the rule's own words for a refused action.
func folderRefused(w http.ResponseWriter, err error) bool {
	var refused *db.FolderRuleError
	if !errors.As(err, &refused) {
		return false
	}
	http.Error(w, refused.Msg, http.StatusConflict)
	return true
}

func internalError(w http.ResponseWriter, what string, err error) {
	log.Printf("%s error: %v", what, err)
	http.Error(w, "internal error", http.StatusInternalServerError)
}

type createFolderInput struct {
	Domain  string        `json:"domain"`
	Name    string        `json:"name"`
	Details *detailsInput `json:"details"`
}

// POST /folders: a custom folder ({name}) or an entity folder ({domain,
// name, details}), whose name files documents from the start when it can.
func (s *Server) handleCreateFolder(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	var in createFolderInput
	if !decodeBody(w, r, &in) {
		return
	}
	name, msg := folderName(in.Name)
	if msg != "" {
		http.Error(w, msg, http.StatusBadRequest)
		return
	}
	nf := db.NewFolder{Kind: db.FolderCustom, Name: name}
	if in.Domain != "" {
		if in.Domain != "medical" && !db.KnownCaseDomain(in.Domain) {
			http.Error(w, "unknown domain", http.StatusBadRequest)
			return
		}
		nf.Kind, nf.Domain = db.FolderEntity, in.Domain
		if in.Details != nil {
			d, msg := in.Details.details(in.Domain, s.now())
			if msg != "" {
				http.Error(w, msg, http.StatusBadRequest)
				return
			}
			nf.Details = d
		}
		key, err := s.matchKey(r, in.Domain, name)
		if err != nil {
			log.Printf("match-key error: %v", err)
			http.Error(w, "insights service unavailable", http.StatusBadGateway)
			return
		}
		nf.Key = key
	} else if in.Details != nil {
		http.Error(w, "only a patient's or vendor's folder has details", http.StatusBadRequest)
		return
	}
	details := map[string]any{"kind": nf.Kind, "names": 0}
	if nf.Key != "" {
		details["names"] = 1
	}
	if nf.Domain != "" {
		details["domain"] = nf.Domain
	}
	f, err := s.db.CreateFolder(r.Context(), p.OrgID, p.UserID, nf, with(s.folderEvent(r, actFolderCreated, ""), details))
	switch {
	case nameTaken(w, err):
	case err != nil:
		internalError(w, "CreateFolder", err)
	default:
		writeJSON(w, http.StatusCreated, f)
	}
}

// folderView is a folder with the names it files by (an entity folder).
type folderView struct {
	*db.Folder
	Names []db.FolderName `json:"names"`
}

// GET /folders/{id}: the folder, its details and its filing names.
func (s *Server) handleGetFolder(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	f := s.loadFolder(w, r, id)
	if f == nil {
		return
	}
	names, err := s.db.ListFolderNames(r.Context(), p.OrgID, id)
	if err != nil {
		internalError(w, "ListFolderNames", err)
		return
	}
	if !s.recordAudit(w, r, with(s.folderEvent(r, actFolderViewed, id), map[string]any{"names": len(names)})) {
		return
	}
	writeJSON(w, http.StatusOK, folderView{Folder: f, Names: names})
}

// GET /folders/{id}/documents: the documents list scoped to the folder
// (an entity or system folder's filed documents, a custom folder's
// members), with the list's own filters and audit row.
func (s *Server) handleFolderDocuments(w http.ResponseWriter, r *http.Request, id string) {
	if s.loadFolder(w, r, id) == nil {
		return
	}
	scoped := r.Clone(r.Context())
	q := scoped.URL.Query()
	q.Set("folder", id)
	scoped.URL.RawQuery = q.Encode()
	s.handleListDocuments(w, scoped)
}

type updateFolderInput struct {
	Name    *string       `json:"name"`
	Details *detailsInput `json:"details"`
}

// PATCH /folders/{id}: its display name ({name}) or an entity folder's
// details ({details}), one at a time. A rename changes no filing name.
func (s *Server) handleUpdateFolder(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	var in updateFolderInput
	if !decodeBody(w, r, &in) {
		return
	}
	if (in.Name == nil) == (in.Details == nil) {
		http.Error(w, "give a name or details", http.StatusBadRequest)
		return
	}
	f := s.loadFolder(w, r, id)
	if f == nil {
		return
	}
	var u db.FolderUpdate
	var ev *db.AuditEvent
	if in.Name != nil {
		if f.Kind == db.FolderSystem {
			http.Error(w, "the Unassigned and Other documents folders keep their names", http.StatusConflict)
			return
		}
		name, msg := folderName(*in.Name)
		if msg != "" {
			http.Error(w, msg, http.StatusBadRequest)
			return
		}
		u.Name = &name
		ev = with(s.folderEvent(r, actFolderRenamed, id), map[string]any{"kind": f.Kind})
	} else {
		if f.Kind != db.FolderEntity {
			http.Error(w, "only a patient's or vendor's folder has details", http.StatusConflict)
			return
		}
		d, msg := in.Details.details(deref(f.Domain), s.now())
		if msg != "" {
			http.Error(w, msg, http.StatusBadRequest)
			return
		}
		u.Details = &d
		ev = with(s.folderEvent(r, actFolderDetailsChanged, id), map[string]any{"domain": deref(f.Domain)})
	}
	got, err := s.db.UpdateFolder(r.Context(), p.OrgID, id, u, ev)
	switch {
	case err != nil:
		internalError(w, "UpdateFolder", err)
	case got == nil:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		if u.Details != nil {
			// The patient-match check compares each placed document with them.
			s.recheckPlaced(r.Context(), p.OrgID, id)
		}
		writeJSON(w, http.StatusOK, got)
	}
}

// DELETE /folders/{id}: a custom folder with its labels, an entity folder
// only when empty, a system folder never.
func (s *Server) handleDeleteFolder(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	found, err := s.db.DeleteFolder(r.Context(), p.OrgID, id, p.UserID, s.now(), s.folderEvent(r, actFolderDeleted, id))
	switch {
	case folderRefused(w, err):
	case err != nil:
		internalError(w, "DeleteFolder", err)
	case !found:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		w.WriteHeader(http.StatusNoContent)
	}
}

// POST /folders/{id}/names {name}: one more name the entity folder files
// documents by, keyed by the pack's rule.
func (s *Server) handleAddFolderName(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	var in struct {
		Name string `json:"name"`
	}
	if !decodeBody(w, r, &in) {
		return
	}
	name, msg := folderName(in.Name)
	if msg != "" {
		http.Error(w, msg, http.StatusBadRequest)
		return
	}
	f := s.loadFolder(w, r, id)
	if f == nil {
		return
	}
	if f.Kind != db.FolderEntity {
		http.Error(w, "only a patient's or vendor's folder files documents by name", http.StatusConflict)
		return
	}
	key, err := s.matchKey(r, deref(f.Domain), name)
	if err != nil {
		log.Printf("match-key error: %v", err)
		http.Error(w, "insights service unavailable", http.StatusBadGateway)
		return
	}
	if key == "" {
		http.Error(w, "this name can't file a document (it has no words of a name)", http.StatusBadRequest)
		return
	}
	found, err := s.db.AddFolderName(r.Context(), p.OrgID, id, key, name, p.UserID,
		with(s.folderEvent(r, actFolderNameAdded, id), map[string]any{"domain": deref(f.Domain)}))
	var taken *db.NameTakenError
	switch {
	case errors.As(err, &taken) && taken.FolderID == id:
		http.Error(w, "the folder already files documents by this name", http.StatusConflict)
	case nameTaken(w, err):
	case err != nil:
		internalError(w, "AddFolderName", err)
	case !found:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		writeJSON(w, http.StatusCreated, map[string]string{"folder_id": id, "key": key, "name": name})
	}
}

// DELETE /folders/{id}/names/{key}: the folder no longer files by the name.
func (s *Server) handleRemoveFolderName(w http.ResponseWriter, r *http.Request, id, key string) {
	p, _ := principalFromContext(r.Context())
	removed, err := s.db.RemoveFolderName(r.Context(), p.OrgID, id, key, s.folderEvent(r, actFolderNameRemoved, id))
	switch {
	case err != nil:
		internalError(w, "RemoveFolderName", err)
	case !removed:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		w.WriteHeader(http.StatusNoContent)
	}
}

// POST /folders/{id}/documents {document_ids}: label documents of any
// domain with a custom folder.
func (s *Server) handleLabelDocuments(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	var in struct {
		DocumentIDs []string `json:"document_ids"`
	}
	if !decodeBody(w, r, &in) {
		return
	}
	if len(in.DocumentIDs) == 0 || len(in.DocumentIDs) > maxLabelBatch {
		http.Error(w, "give between 1 and 500 document_ids", http.StatusBadRequest)
		return
	}
	for _, d := range in.DocumentIDs {
		if !validUUID(d) {
			http.Error(w, "invalid document id", http.StatusBadRequest)
			return
		}
	}
	f := s.loadFolder(w, r, id)
	if f == nil {
		return
	}
	if f.Kind != db.FolderCustom {
		http.Error(w, "only a custom folder labels documents; move a document into a patient's or vendor's folder", http.StatusConflict)
		return
	}
	found, added, err := s.db.AddFolderDocuments(r.Context(), p.OrgID, id, in.DocumentIDs, p.UserID,
		s.folderEvent(r, actDocumentLabelled, id))
	switch {
	case err != nil:
		internalError(w, "AddFolderDocuments", err)
	case !found:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		writeJSON(w, http.StatusOK, map[string]any{"folder_id": id, "added": added})
	}
}

// DELETE /folders/{id}/documents/{doc}: take a document's label off.
func (s *Server) handleUnlabelDocument(w http.ResponseWriter, r *http.Request, id, docID string) {
	p, _ := principalFromContext(r.Context())
	removed, err := s.db.RemoveFolderDocument(r.Context(), p.OrgID, id, docID,
		with(s.folderEvent(r, actDocumentUnlabelled, id), map[string]any{"document_id": docID}))
	switch {
	case err != nil:
		internalError(w, "RemoveFolderDocument", err)
	case !removed:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		w.WriteHeader(http.StatusNoContent)
	}
}

// POST /folders/{id}/merge {into}: everything the folder holds moves into
// another of its kind and domain, and it is deleted. The surviving folder
// keeps its own name and details.
func (s *Server) handleMergeFolder(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	var in struct {
		Into string `json:"into"`
	}
	if !decodeBody(w, r, &in) {
		return
	}
	if !validUUID(in.Into) {
		http.Error(w, "into must be a folder id", http.StatusBadRequest)
		return
	}
	effect, err := s.db.MergeFolders(r.Context(), p.OrgID, id, in.Into, p.UserID, s.now(), s.folderEvent(r, actFolderMerged, id))
	switch {
	case folderRefused(w, err):
	case err != nil:
		internalError(w, "MergeFolders", err)
	case effect == nil:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		s.recheckAll(r.Context(), effect.Moved, recheckFiled)
		s.refreshFolderSummaries(r, p.OrgID, effect.FolderID)
		writeJSON(w, http.StatusOK, effect)
	}
}

// POST /folders/{id}/split {name, document_ids, keys}: a new entity folder
// of the same domain with the chosen documents and filing names.
func (s *Server) handleSplitFolder(w http.ResponseWriter, r *http.Request, id string) {
	p, _ := principalFromContext(r.Context())
	var in struct {
		Name        string   `json:"name"`
		DocumentIDs []string `json:"document_ids"`
		Keys        []string `json:"keys"`
	}
	if !decodeBody(w, r, &in) {
		return
	}
	name, msg := folderName(in.Name)
	if msg != "" {
		http.Error(w, msg, http.StatusBadRequest)
		return
	}
	if len(in.DocumentIDs) > maxLabelBatch {
		http.Error(w, "too many document_ids (max 500)", http.StatusBadRequest)
		return
	}
	for _, d := range in.DocumentIDs {
		if !validUUID(d) {
			http.Error(w, "invalid document id", http.StatusBadRequest)
			return
		}
	}
	f, effect, err := s.db.SplitFolder(r.Context(), p.OrgID, db.SplitRequest{
		FolderID: id, Name: name, DocumentIDs: in.DocumentIDs, Keys: in.Keys, ActorID: p.UserID,
	}, s.folderEvent(r, actFolderSplit, id))
	switch {
	case folderRefused(w, err):
	case err != nil:
		internalError(w, "SplitFolder", err)
	case f == nil:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		s.recheckAll(r.Context(), effect.Moved, recheckFiled)
		s.refreshFolderSummaries(r, p.OrgID, id)
		writeJSON(w, http.StatusCreated, map[string]any{"folder": f, "moved": effect})
	}
}

// POST /documents/{id}/move {folder_id}: a person puts a document into a
// patient's or vendor's folder of its domain. Out of Unassigned, that
// decision resolves the signal that sent it there (LC-32), in the same
// write.
func (s *Server) handleMoveDocument(w http.ResponseWriter, r *http.Request, docID string) {
	ctx := r.Context()
	p, _ := principalFromContext(ctx)
	var in struct {
		FolderID string `json:"folder_id"`
	}
	if err := json.NewDecoder(io.LimitReader(r.Body, maxFolderBody)).Decode(&in); err != nil {
		http.Error(w, "invalid JSON body", http.StatusBadRequest)
		return
	}
	if !validUUID(in.FolderID) {
		http.Error(w, "folder_id must be a folder id", http.StatusBadRequest)
		return
	}
	doc := s.loadDocument(w, r, docID)
	if doc == nil {
		return
	}
	decisionID, err := newDecisionID()
	if err != nil {
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	resolved, ok := s.resolveOnPlace(w, r, doc, decisionID)
	if !ok {
		return
	}
	id, err := s.db.MoveDocument(ctx, p.OrgID, db.MoveRequest{
		DocumentID: doc.ID, FolderID: in.FolderID, ActorID: p.UserID, DecisionID: decisionID, Resolved: resolved,
	}, s.documentEvent(r, actDocumentMoved, doc))
	switch {
	case folderRefused(w, err):
	case errors.Is(err, db.ErrReviewConflict):
		http.Error(w, "the record changed since you opened it; reload the page", http.StatusConflict)
	case err != nil:
		internalError(w, "MoveDocument", err)
	case id == nil:
		http.Error(w, "not found", http.StatusNotFound)
	default:
		s.requestRecheck(ctx, doc.ID, recheckFiled)
		s.refreshFolderSummaries(r, p.OrgID, deref(doc.FolderID), in.FolderID)
		out := map[string]any{"document_id": doc.ID, "decision_id": *id, "folder_id": in.FolderID}
		if resolved != nil {
			out["status"] = resolved.EndState
		}
		writeJSON(w, http.StatusOK, out)
	}
}

// recheckAll queues a re-check of each document for reason.
func (s *Server) recheckAll(ctx context.Context, docIDs []string, reason string) {
	for _, d := range docIDs {
		s.requestRecheck(ctx, d, reason)
	}
}

// recheckPlaced queues a re-check of each document a person placed in the
// folder, after its details changed.
func (s *Server) recheckPlaced(ctx context.Context, orgID, folderID string) {
	ids, err := s.db.PlacedDocuments(ctx, orgID, folderID)
	if err != nil {
		log.Printf("could not list the documents placed in folder %s: %v", folderID, err)
		return
	}
	s.recheckAll(ctx, ids, recheckDetails)
}

// resolveOnPlace asks the AI service to resolve LC-32 on the record of a
// processed document in Unassigned, for the move to store. nil (and ok)
// when the document isn't in Unassigned, has no record, or its record
// carries no such signal; it answers and returns false on a failure.
func (s *Server) resolveOnPlace(w http.ResponseWriter, r *http.Request, doc *db.Document, decisionID string) (*db.Resolution, bool) {
	ctx := r.Context()
	p, _ := principalFromContext(ctx)
	if doc.FolderID == nil {
		return nil, true
	}
	from, err := s.db.GetFolder(ctx, p.OrgID, *doc.FolderID)
	if err != nil {
		internalError(w, "GetFolder", err)
		return nil, false
	}
	if from == nil || deref(from.SystemKey) != db.SystemUnassigned {
		return nil, true
	}
	ins, err := s.db.GetInsightByDocumentID(ctx, p.OrgID, doc.ID)
	if err != nil {
		internalError(w, "GetInsightByDocumentID", err)
		return nil, false
	}
	if ins == nil || !insightEnded(ins.Status) {
		http.Error(w, "the document is being processed; move it when it is done", http.StatusConflict)
		return nil, false
	}
	rec, err := s.db.GetDocumentRecord(ctx, p.OrgID, doc.ID)
	if err != nil {
		internalError(w, "GetDocumentRecord", err)
		return nil, false
	}
	if rec == nil {
		return nil, true
	}
	var out resolved
	status, _, err := s.callInsightsWith(s.reviewClient, ctx, "/internal/resolve", map[string]any{
		"record": rec.Record, "signal_id": resolvedOnPlace, "decision_id": decisionID,
	}, &out)
	if err != nil {
		log.Printf("resolve error for document %s: %v", doc.ID, err)
		http.Error(w, "insights service unavailable", http.StatusBadGateway)
		return nil, false
	}
	if status == http.StatusUnprocessableEntity {
		return nil, true // nothing to resolve: the record doesn't carry it
	}
	return &db.Resolution{Record: out.Record, HTML: out.HTML, EndState: out.EndState, RecordUpdatedAt: rec.UpdatedAt}, true
}
