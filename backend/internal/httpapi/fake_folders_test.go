package httpapi

import (
	"context"
	"sort"
	"strings"
	"time"

	"backend/internal/db"
)

// The fake store's folders (the new model), kept apart from helpers_test.go
// as the cases are. Its maps live in fakeFolders, made on first use.
type fakeFolders struct {
	folders map[string]*db.Folder
	deleted map[string]bool
	names   map[string]db.FolderName       // org|domain|key -> name
	members map[string]map[string]struct{} // folder -> documents
	// The decision trail, by document, oldest first (fake_decisions_test.go).
	decisions map[string][]db.Decision
}

func (f *fakeStore) ff() *fakeFolders {
	if f.folderData == nil {
		f.folderData = &fakeFolders{
			folders:   map[string]*db.Folder{},
			deleted:   map[string]bool{},
			names:     map[string]db.FolderName{},
			members:   map[string]map[string]struct{}{},
			decisions: map[string][]db.Decision{},
		}
	}
	return f.folderData
}

func nameKey(orgID, domain, key string) string { return orgID + "|" + domain + "|" + key }

// folderIn returns the organisation's live folder; call it holding f.mu.
func (f *fakeStore) folderIn(orgID, folderID string) *db.Folder {
	d := f.ff()
	fo, ok := d.folders[folderID]
	if !ok || d.deleted[folderID] || fo.OrgID != orgID {
		return nil
	}
	return fo
}

func (f *fakeStore) fail(ev *db.AuditEvent) error {
	if f.failWith != nil {
		return f.failWith
	}
	if ev != nil && f.failAudit != nil {
		return f.failAudit
	}
	return nil
}

func (f *fakeStore) auditFolder(ev *db.AuditEvent, folderID string) {
	if ev == nil {
		return
	}
	ev.TargetID = &folderID
	ev.FolderID = &folderID
	f.logAudit(ev)
}

func (f *fakeStore) CreateFolder(_ context.Context, orgID, createdBy string, nf db.NewFolder, ev *db.AuditEvent) (*db.Folder, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return nil, err
	}
	d := f.ff()
	if nf.Kind == db.FolderEntity && nf.Key != "" {
		if n, taken := d.names[nameKey(orgID, nf.Domain, nf.Key)]; taken {
			return nil, &db.NameTakenError{FolderID: n.FolderID}
		}
	}
	now := time.Now()
	fo := &db.Folder{ID: f.newID(), OrgID: orgID, Kind: nf.Kind, Name: nf.Name, FolderDetails: nf.Details, CreatedAt: now, UpdatedAt: now}
	if nf.Domain != "" {
		dom := nf.Domain
		fo.Domain = &dom
	}
	if createdBy != "" {
		fo.CreatedBy = &createdBy
	}
	d.folders[fo.ID] = fo
	if nf.Kind == db.FolderEntity && nf.Key != "" {
		n := db.FolderName{FolderID: fo.ID, Domain: nf.Domain, Key: nf.Key, Name: nf.Name, AddedAt: now}
		if createdBy != "" {
			n.AddedBy = &createdBy
		}
		d.names[nameKey(orgID, nf.Domain, nf.Key)] = n
	}
	f.auditFolder(ev, fo.ID)
	copied := *fo
	return &copied, nil
}

func (f *fakeStore) GetFolder(_ context.Context, orgID, folderID string) (*db.Folder, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	fo := f.folderIn(orgID, folderID)
	if fo == nil {
		return nil, nil
	}
	copied := *fo
	return &copied, nil
}

// folderDocCount counts the live documents a folder holds; call it
// holding f.mu.
func (f *fakeStore) folderDocCount(fo *db.Folder) int {
	n := 0
	for id, doc := range f.documents {
		if _, gone := f.deleted[id]; gone {
			continue
		}
		if doc.FolderID != nil && *doc.FolderID == fo.ID {
			n++
			continue
		}
		if _, member := f.ff().members[fo.ID][id]; member && fo.Kind == db.FolderCustom {
			n++
		}
	}
	return n
}

func (f *fakeStore) ListFolders(_ context.Context, orgID, kind, domain string) ([]db.Folder, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	out := []db.Folder{}
	for id := range f.ff().folders {
		fo := f.folderIn(orgID, id)
		if fo == nil || (kind != "" && fo.Kind != kind) || (domain != "" && (fo.Domain == nil || *fo.Domain != domain)) {
			continue
		}
		copied := *fo
		docs, attention := f.folderDocCount(fo), 0
		copied.Documents, copied.Attention = &docs, &attention
		out = append(out, copied)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Kind != out[j].Kind {
			return out[i].Kind < out[j].Kind
		}
		return strings.ToLower(out[i].Name) < strings.ToLower(out[j].Name)
	})
	return out, nil
}

func (f *fakeStore) UpdateFolder(_ context.Context, orgID, folderID string, u db.FolderUpdate, ev *db.AuditEvent) (*db.Folder, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return nil, err
	}
	fo := f.folderIn(orgID, folderID)
	if fo == nil {
		return nil, nil
	}
	if u.Name != nil {
		fo.Name = *u.Name
	}
	if u.Details != nil {
		fo.FolderDetails = *u.Details
	}
	fo.UpdatedAt = time.Now()
	f.auditFolder(ev, fo.ID)
	copied := *fo
	return &copied, nil
}

func (f *fakeStore) SoftDeleteFolder(_ context.Context, orgID, folderID, _ string, _ time.Time, ev *db.AuditEvent) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return false, err
	}
	if f.folderIn(orgID, folderID) == nil {
		return false, nil
	}
	f.ff().deleted[folderID] = true
	f.auditFolder(ev, folderID)
	return true, nil
}

func (f *fakeStore) ListFolderNames(_ context.Context, orgID, folderID string) ([]db.FolderName, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	out := []db.FolderName{}
	if f.folderIn(orgID, folderID) == nil {
		return out, nil
	}
	for _, n := range f.ff().names {
		if n.FolderID == folderID {
			out = append(out, n)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Key < out[j].Key })
	return out, nil
}

func (f *fakeStore) AddFolderName(_ context.Context, orgID, folderID, key, name, addedBy string, ev *db.AuditEvent) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return false, err
	}
	fo := f.folderIn(orgID, folderID)
	if fo == nil || fo.Kind != db.FolderEntity {
		return false, nil
	}
	k := nameKey(orgID, *fo.Domain, key)
	if n, taken := f.ff().names[k]; taken {
		return true, &db.NameTakenError{FolderID: n.FolderID}
	}
	n := db.FolderName{FolderID: folderID, Domain: *fo.Domain, Key: key, Name: name, AddedAt: time.Now()}
	if addedBy != "" {
		n.AddedBy = &addedBy
	}
	f.ff().names[k] = n
	f.auditFolder(ev, folderID)
	return true, nil
}

func (f *fakeStore) RemoveFolderName(_ context.Context, orgID, folderID, key string, ev *db.AuditEvent) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return false, err
	}
	fo := f.folderIn(orgID, folderID)
	if fo == nil || fo.Domain == nil {
		return false, nil
	}
	k := nameKey(orgID, *fo.Domain, key)
	if n, ok := f.ff().names[k]; !ok || n.FolderID != folderID {
		return false, nil
	}
	delete(f.ff().names, k)
	f.auditFolder(ev, folderID)
	return true, nil
}

func (f *fakeStore) AddFolderDocuments(_ context.Context, orgID, folderID string, docIDs []string, _ string, ev *db.AuditEvent) (bool, int, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return false, 0, err
	}
	fo := f.folderIn(orgID, folderID)
	if fo == nil || fo.Kind != db.FolderCustom {
		return false, 0, nil
	}
	m := f.ff().members[folderID]
	if m == nil {
		m = map[string]struct{}{}
		f.ff().members[folderID] = m
	}
	added := 0
	for _, id := range docIDs {
		if f.documentIn(orgID, id) == nil {
			continue
		}
		if _, in := m[id]; in {
			continue
		}
		m[id] = struct{}{}
		added++
	}
	if ev != nil {
		if ev.Details == nil {
			ev.Details = map[string]any{}
		}
		ev.Details["documents"] = added
	}
	f.auditFolder(ev, folderID)
	return true, added, nil
}

func (f *fakeStore) RemoveFolderDocument(_ context.Context, orgID, folderID, docID string, ev *db.AuditEvent) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return false, err
	}
	if f.folderIn(orgID, folderID) == nil {
		return false, nil
	}
	if _, in := f.ff().members[folderID][docID]; !in {
		return false, nil
	}
	delete(f.ff().members[folderID], docID)
	f.auditFolder(ev, folderID)
	return true, nil
}
