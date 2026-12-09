package httpapi

import (
	"log"
	"net/http"

	"backend/internal/db"
)

// ----- App-made folders. See docs/adr/0019-intellidocs-routing-filing-and-folders.md. -----

const actFoldersListed = "folders_listed"

var folderKinds = map[string]bool{db.FolderEntity: true, db.FolderCustom: true, db.FolderSystem: true}

// GET /folders?kind=&domain=: the organisation's live folders, by kind and
// name, each with how many documents it holds and how many need attention.
// The upload dialog's "For patient" picker lists the patient folders
// (kind=entity&domain=medical). A system folder is listed only when it
// holds a document. Audited with the folders' ids, never their names.
func (s *Server) handleListFolders(w http.ResponseWriter, r *http.Request) {
	p, _ := principalFromContext(r.Context())
	q := r.URL.Query()
	kind, domain := q.Get("kind"), q.Get("domain")
	if kind != "" && !folderKinds[kind] {
		http.Error(w, "kind is entity, custom or system", http.StatusBadRequest)
		return
	}
	if domain != "" && domain != "medical" && !db.KnownCaseDomain(domain) {
		http.Error(w, "unknown domain", http.StatusBadRequest)
		return
	}
	all, err := s.db.ListFolders(r.Context(), p.OrgID, kind, domain)
	if err != nil {
		log.Printf("ListFolders error: %v", err)
		http.Error(w, "internal error", http.StatusInternalServerError)
		return
	}
	folders := make([]db.Folder, 0, len(all))
	ids := make([]string, 0, len(all))
	for _, f := range all {
		if f.Kind == db.FolderSystem && (f.Documents == nil || *f.Documents == 0) {
			continue
		}
		folders = append(folders, f)
		ids = append(ids, f.ID)
	}
	details := map[string]any{"folders": len(folders), "folder_ids": ids}
	if kind != "" {
		details["kind"] = kind
	}
	if domain != "" {
		details["domain"] = domain
	}
	if !s.recordAudit(w, r, with(s.auditEvent(r, actFoldersListed), details)) {
		return
	}
	writeJSON(w, http.StatusOK, folders)
}
