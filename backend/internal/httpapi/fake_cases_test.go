package httpapi

import (
	"context"
	"sort"
	"time"

	"backend/internal/db"
)

// The fake store's cases, kept here so helpers_test.go stays about
// patients. Its maps are made on first use.

// caseIn returns the organisation's live case; call it holding f.mu.
func (f *fakeStore) caseIn(orgID, caseID string) *db.Case {
	c, ok := f.cases[caseID]
	if _, gone := f.deletedCases[caseID]; !ok || gone || c.OrgID != orgID {
		return nil
	}
	return c
}

func (f *fakeStore) CreateCase(_ context.Context, orgID, createdBy, domain, name string, ev *db.AuditEvent) (*db.Case, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	if ev != nil && f.failAudit != nil {
		return nil, f.failAudit
	}
	if f.cases == nil {
		f.cases = map[string]*db.Case{}
	}
	c := &db.Case{ID: f.newID(), OrgID: orgID, Domain: domain, Name: name, CreatedAt: time.Now()}
	if createdBy != "" {
		c.CreatedBy = &createdBy
	}
	f.cases[c.ID] = c
	if ev != nil {
		ev.TargetID = &c.ID
		f.logAudit(ev)
	}
	copied := *c
	return &copied, nil
}

// GetCaseSummary follows the real method: a live case of the
// organisation, else an empty summary.
func (f *fakeStore) GetCaseSummary(_ context.Context, orgID, caseID string) (*db.PatientSummary, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	if s, ok := f.caseSummaries[caseID]; ok && f.caseIn(orgID, caseID) != nil {
		copied := *s
		return &copied, nil
	}
	return &db.PatientSummary{}, nil
}

func (f *fakeStore) GetCase(_ context.Context, orgID, caseID string) (*db.Case, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	c := f.caseIn(orgID, caseID)
	if c == nil {
		return nil, nil
	}
	copied := *c
	return &copied, nil
}

func (f *fakeStore) ListCases(_ context.Context, orgID, domain string) ([]db.Case, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	out := []db.Case{}
	for id, c := range f.cases {
		if f.caseIn(orgID, id) == nil || c.Domain != domain {
			continue
		}
		docs, attention := 0, 0
		for did, d := range f.documents {
			if d.CaseID == nil || *d.CaseID != id || f.documentIn(orgID, did) == nil {
				continue
			}
			docs++
			if ins := f.insights[did]; ins != nil && (ins.Status == "needs_review" || ins.Status == "failed") {
				attention++
			}
		}
		listed := *c
		listed.Documents, listed.Attention = &docs, &attention
		out = append(out, listed)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID > out[j].ID })
	return out, nil
}

// SoftDeleteCase follows the real method: the live case and each of its
// live documents are marked deleted, with the count in the event.
func (f *fakeStore) SoftDeleteCase(_ context.Context, orgID, caseID, deletedBy string, _ time.Time, ev *db.AuditEvent) (int, bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return 0, false, f.failWith
	}
	if ev != nil && f.failAudit != nil {
		return 0, false, f.failAudit
	}
	if f.caseIn(orgID, caseID) == nil {
		return 0, false, nil
	}
	n := 0
	for id, d := range f.documents {
		if _, gone := f.deleted[id]; d.CaseID != nil && *d.CaseID == caseID && !gone {
			f.deleted[id] = deletedBy
			n++
		}
	}
	if f.deletedCases == nil {
		f.deletedCases = map[string]string{}
	}
	f.deletedCases[caseID] = deletedBy
	if ev != nil {
		ev.Details = map[string]any{"documents": n}
	}
	f.logAudit(ev)
	return n, true, nil
}

func (f *fakeStore) ListCaseDocuments(_ context.Context, orgID, caseID string) ([]db.Document, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.failWith != nil {
		return nil, f.failWith
	}
	docs := []db.Document{}
	for id, d := range f.documents {
		if d.CaseID == nil || *d.CaseID != caseID || f.documentIn(orgID, id) == nil {
			continue
		}
		copied := *d
		copied.DuplicateOf = f.duplicateOf(d)
		copied.InsightStatus = "not_started"
		if ins, ok := f.insights[d.ID]; ok {
			copied.InsightStatus = ins.Status
		}
		docs = append(docs, copied)
	}
	sort.Slice(docs, func(i, j int) bool { return docs[i].ID > docs[j].ID })
	return docs, nil
}
