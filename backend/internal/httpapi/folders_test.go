package httpapi

import (
	"context"
	"net/http"
	"testing"

	"backend/internal/db"
)

func TestTheFolderListShowsTheOrganisationsFoldersAndIsAudited(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	mine := e.patientFolder("org-1", "asha rao")
	e.patientFolder("org-2", "ravi kumar")
	empty, _ := e.store.CreateFolder(context.Background(), "org-1", "", db.NewFolder{
		Kind: db.FolderSystem, Key: db.SystemUnassigned, Name: "Unassigned"}, nil)
	before := e.store.eventCount()

	rec := e.do(http.MethodGet, "/folders?kind=entity&domain=medical", auth, nil, "")
	if rec.Code != http.StatusOK {
		t.Fatalf("list = %d", rec.Code)
	}
	got := decodeJSON[[]db.Folder](t, rec)
	if len(got) != 1 || got[0].ID != mine.ID {
		t.Errorf("folders = %+v", got)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actFoldersListed {
		t.Fatalf("audit = %+v", events)
	}
	for _, v := range events[0].Details {
		if v == "asha rao" {
			t.Error("a folder's name reached the audit log")
		}
	}
	// An empty system folder isn't listed.
	for _, f := range decodeJSON[[]db.Folder](t, e.do(http.MethodGet, "/folders", auth, nil, "")) {
		if f.ID == empty.ID {
			t.Error("an empty system folder was listed")
		}
	}
	for _, bad := range []string{"?kind=x", "?domain=recipes"} {
		if rec := e.do(http.MethodGet, "/folders"+bad, auth, nil, ""); rec.Code != http.StatusBadRequest {
			t.Errorf("%s = %d", bad, rec.Code)
		}
	}
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	if rec := e.do(http.MethodGet, "/folders", admin, nil, ""); rec.Code != http.StatusForbidden {
		t.Errorf("admin = %d", rec.Code)
	}
}
