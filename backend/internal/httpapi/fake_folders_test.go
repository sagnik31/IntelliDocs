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
	// Entity folders' summaries, by folder.
	summaries map[string]*db.PatientSummary
}

func (f *fakeStore) ff() *fakeFolders {
	if f.folderData == nil {
		f.folderData = &fakeFolders{
			folders:   map[string]*db.Folder{},
			deleted:   map[string]bool{},
			names:     map[string]db.FolderName{},
			members:   map[string]map[string]struct{}{},
			decisions: map[string][]db.Decision{},
			summaries: map[string]*db.PatientSummary{},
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
	if nf.Kind == db.FolderSystem {
		key := nf.Key // a system folder's key is its system_key here
		fo.SystemKey = &key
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

func (f *fakeStore) OrgDomains(_ context.Context, orgID string) ([]string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	seen := map[string]bool{}
	for id, d := range f.documents {
		if _, gone := f.deleted[id]; !gone && d.Domain != "" && d.OrgID != nil && *d.OrgID == orgID {
			seen[d.Domain] = true
		}
	}
	out := []string{}
	for d := range seen {
		out = append(out, d)
	}
	sort.Strings(out)
	return out, nil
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

func refusal(msg string) error { return &db.FolderRuleError{Msg: msg} }

// fileByPerson records a person's filing decision and moves the document;
// hold f.mu.
func (f *fakeStore) fileByPerson(docID, target, actorID string) string {
	var sup *string
	trail := f.ff().decisions[docID]
	for i := len(trail) - 1; i >= 0; i-- {
		if trail[i].Kind == "file" {
			s := trail[i].ID
			sup = &s
			break
		}
	}
	actor, to := actorID, target
	id := f.addDecision(docID, db.Decision{Kind: "file", Outcome: "folder", TargetID: &to, DecidedBy: "user",
		Evidence: []byte(`{"source":"moved"}`), ActorID: &actor, Supersedes: sup})
	d := f.documents[docID]
	d.FolderID, d.Placed = &to, true
	return id
}

func (f *fakeStore) MoveDocument(_ context.Context, orgID string, m db.MoveRequest, ev *db.AuditEvent) (*string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return nil, err
	}
	d := f.documentIn(orgID, m.DocumentID)
	if d == nil {
		return nil, nil
	}
	ins := f.insights[d.ID]
	switch {
	case d.OrgID == nil:
		return nil, refusal("old model")
	case ins != nil && ins.Status == "processing":
		return nil, refusal("processing")
	case d.Domain == "" || d.Domain == "other":
		return nil, refusal("choose its domain first")
	}
	to := f.folderIn(orgID, m.FolderID)
	if to == nil {
		return nil, nil
	}
	switch {
	case to.Kind != db.FolderEntity:
		return nil, refusal("not an entity folder")
	case deref(to.Domain) != d.Domain:
		return nil, refusal("another domain")
	case deref(d.FolderID) == to.ID:
		return nil, refusal("already there")
	}
	if r := m.Resolved; r != nil {
		rec := f.records[d.ID]
		if rec == nil || !rec.UpdatedAt.Equal(r.RecordUpdatedAt) {
			return nil, db.ErrReviewConflict
		}
		updated := *rec
		updated.Record, updated.UpdatedAt = r.Record, time.Now()
		f.records[d.ID] = &updated
		if ins != nil {
			ins.Status, ins.HTMLInsights = r.EndState, r.HTML
		}
	}
	from := deref(d.FolderID)
	id := f.fileByPerson(d.ID, to.ID, m.ActorID)
	if m.DecisionID != "" {
		trail := f.ff().decisions[d.ID]
		trail[len(trail)-1].ID = m.DecisionID
		id = m.DecisionID
	}
	if ev != nil {
		details := map[string]any{"decision_id": id, "to_folder": to.ID, "domain": d.Domain}
		if from != "" {
			details["from_folder"] = from
		}
		f.logAudit(with(ev, details))
	}
	return &id, nil
}

func (f *fakeStore) MergeFolders(_ context.Context, orgID, fromID, intoID, actorID string, _ time.Time, ev *db.AuditEvent) (*db.FolderEffect, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return nil, err
	}
	if fromID == intoID {
		return nil, refusal("itself")
	}
	from, into := f.folderIn(orgID, fromID), f.folderIn(orgID, intoID)
	if from == nil || into == nil {
		return nil, nil
	}
	switch {
	case from.Kind == db.FolderSystem || into.Kind == db.FolderSystem:
		return nil, refusal("system")
	case from.Kind != into.Kind:
		return nil, refusal("kind")
	case deref(from.Domain) != deref(into.Domain):
		return nil, refusal("domain")
	}
	effect := &db.FolderEffect{FolderID: into.ID}
	d := f.ff()
	if from.Kind == db.FolderCustom {
		if d.members[into.ID] == nil {
			d.members[into.ID] = map[string]struct{}{}
		}
		for doc := range d.members[from.ID] {
			if _, ok := d.members[into.ID][doc]; !ok {
				d.members[into.ID][doc] = struct{}{}
				effect.Documents++
			}
		}
		delete(d.members, from.ID)
	} else {
		for id, doc := range f.documents {
			if deref(doc.FolderID) == from.ID {
				f.fileByPerson(id, into.ID, actorID)
				effect.Documents++
				effect.Moved = append(effect.Moved, id)
			}
		}
		for k, n := range d.names {
			if n.FolderID == from.ID {
				n.FolderID = into.ID
				d.names[k] = n
				effect.Names++
			}
		}
	}
	d.deleted[from.ID] = true
	if ev != nil {
		f.auditFolder(with(ev, map[string]any{"into_folder": into.ID, "kind": from.Kind,
			"documents": effect.Documents, "names": effect.Names}), from.ID)
	}
	return effect, nil
}

func (f *fakeStore) SplitFolder(_ context.Context, orgID string, sr db.SplitRequest, ev *db.AuditEvent) (*db.Folder, *db.FolderEffect, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return nil, nil, err
	}
	from := f.folderIn(orgID, sr.FolderID)
	if from == nil {
		return nil, nil, nil
	}
	if from.Kind != db.FolderEntity {
		return nil, nil, refusal("only an entity folder")
	}
	if len(sr.DocumentIDs) == 0 {
		return nil, nil, refusal("no documents")
	}
	for _, id := range sr.DocumentIDs {
		if doc := f.documents[id]; doc == nil || deref(doc.FolderID) != from.ID {
			return nil, nil, refusal("not in the folder")
		}
	}
	d := f.ff()
	for _, k := range sr.Keys {
		if n, ok := d.names[nameKey(orgID, deref(from.Domain), k)]; !ok || n.FolderID != from.ID {
			return nil, nil, refusal("not its name")
		}
	}
	created := &db.Folder{ID: f.newID(), OrgID: orgID, Kind: db.FolderEntity, Domain: from.Domain, Name: sr.Name,
		CreatedAt: time.Now(), UpdatedAt: time.Now()}
	d.folders[created.ID] = created
	for _, id := range sr.DocumentIDs {
		f.fileByPerson(id, created.ID, sr.ActorID)
	}
	for _, k := range sr.Keys {
		key := nameKey(orgID, deref(from.Domain), k)
		n := d.names[key]
		n.FolderID = created.ID
		d.names[key] = n
	}
	effect := &db.FolderEffect{FolderID: created.ID, Documents: len(sr.DocumentIDs), Names: len(sr.Keys),
		Moved: append([]string(nil), sr.DocumentIDs...)}
	if ev != nil {
		f.auditFolder(with(ev, map[string]any{"new_folder": created.ID, "documents": effect.Documents,
			"names": effect.Names, "domain": deref(from.Domain)}), from.ID)
	}
	copied := *created
	return &copied, effect, nil
}

func (f *fakeStore) DeleteFolder(_ context.Context, orgID, folderID, _ string, _ time.Time, ev *db.AuditEvent) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.fail(ev); err != nil {
		return false, err
	}
	fo := f.folderIn(orgID, folderID)
	if fo == nil {
		return false, nil
	}
	d := f.ff()
	switch fo.Kind {
	case db.FolderSystem:
		return true, refusal("system")
	case db.FolderEntity:
		for _, doc := range f.documents {
			if deref(doc.FolderID) == fo.ID {
				return true, refusal("the folder still holds documents")
			}
		}
		for k, n := range d.names {
			if n.FolderID == fo.ID {
				delete(d.names, k)
			}
		}
	case db.FolderCustom:
		delete(d.members, fo.ID)
	}
	d.deleted[fo.ID] = true
	if ev != nil {
		f.auditFolder(with(ev, map[string]any{"kind": fo.Kind}), fo.ID)
	}
	return true, nil
}

func (f *fakeStore) PlacedDocuments(_ context.Context, orgID, folderID string) ([]string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	var ids []string
	for id, d := range f.documents {
		if d.OrgID != nil && *d.OrgID == orgID && deref(d.FolderID) == folderID && d.Placed {
			if _, gone := f.deleted[id]; gone {
				continue
			}
			ids = append(ids, id)
		}
	}
	sort.Strings(ids)
	return ids, nil
}

// GetFolderSummary follows the real method: a live entity folder of the
// organisation, else an empty summary.
func (f *fakeStore) GetFolderSummary(_ context.Context, orgID, folderID string) (*db.PatientSummary, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	fo := f.folderIn(orgID, folderID)
	if s, ok := f.ff().summaries[folderID]; ok && fo != nil && fo.Kind == "entity" {
		copied := *s
		return &copied, nil
	}
	return &db.PatientSummary{}, nil
}

// FolderStatuses follows the real method: each live document filed in
// the organisation's folder, with its status.
func (f *fakeStore) FolderStatuses(_ context.Context, orgID, folderID string) (map[string]string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	out := map[string]string{}
	if f.folderIn(orgID, folderID) == nil {
		return out, nil
	}
	for _, d := range f.documents {
		if d.FolderID != nil && *d.FolderID == folderID && d.OrgID != nil && *d.OrgID == orgID && f.deleted[d.ID] == "" {
			status := "not_started"
			if ins, ok := f.insights[d.ID]; ok {
				status = ins.Status
			}
			out[d.ID] = status
		}
	}
	return out, nil
}

func (f *fakeStore) DocumentFolders(_ context.Context, orgID, docID string) (*db.FolderRef, []db.FolderRef, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	doc, ok := f.documents[docID]
	labels := []db.FolderRef{}
	if !ok {
		return nil, labels, nil
	}
	ref := func(fo *db.Folder) db.FolderRef {
		return db.FolderRef{ID: fo.ID, Name: fo.Name, Kind: fo.Kind, Domain: fo.Domain}
	}
	var filed *db.FolderRef
	for _, fo := range f.ff().folders {
		if fo.OrgID != orgID {
			continue
		}
		if doc.FolderID != nil && *doc.FolderID == fo.ID {
			r := ref(fo)
			filed = &r
		} else if _, in := f.ff().members[fo.ID][docID]; in && fo.Kind == db.FolderCustom {
			labels = append(labels, ref(fo))
		}
	}
	sort.Slice(labels, func(i, j int) bool { return labels[i].Name < labels[j].Name })
	return filed, labels, nil
}

// exportDocs lists the organisation's live documents that keep says to,
// newest first, with their status, as the store's export queries do.
func (f *fakeStore) exportDocs(orgID string, keep func(id string, d *db.Document) bool) []db.Document {
	docs := []db.Document{}
	for id, d := range f.documents {
		if f.documentIn(orgID, id) == nil || !keep(id, d) {
			continue
		}
		copied := *d
		copied.DuplicateOf = f.duplicateOf(d)
		copied.InsightStatus = "not_started"
		if ins, ok := f.insights[id]; ok {
			copied.InsightStatus = ins.Status
		}
		docs = append(docs, copied)
	}
	sort.Slice(docs, func(i, j int) bool {
		if !docs[i].UploadedAt.Equal(docs[j].UploadedAt) {
			return docs[i].UploadedAt.After(docs[j].UploadedAt)
		}
		return docs[i].ID < docs[j].ID
	})
	return docs
}

func (f *fakeStore) ListFolderDocumentsForExport(_ context.Context, orgID, folderID string) ([]db.Document, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	return f.exportDocs(orgID, func(id string, d *db.Document) bool {
		_, member := f.ff().members[folderID][id]
		return member || (d.FolderID != nil && *d.FolderID == folderID)
	}), nil
}

func (f *fakeStore) ListDocumentsByID(_ context.Context, orgID string, ids []string) ([]db.Document, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	want := map[string]bool{}
	for _, id := range ids {
		want[id] = true
	}
	return f.exportDocs(orgID, func(id string, _ *db.Document) bool { return want[id] }), nil
}
