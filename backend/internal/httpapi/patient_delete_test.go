package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"

	"backend/internal/db"
)

// Deleting a patient hides them and their documents everywhere, answers
// 404 afterwards as another organisation's patient would, and keeps only
// counts in the audit row. See
// docs/adr/0015-patient-records-on-the-desktop.md.
func TestDeletingAPatientHidesThemAndTheirDocuments(t *testing.T) {
	e := newTestEnv(t)
	meID, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	kept := e.store.addPatient("org-1", "SH-2")
	d1 := e.store.addDocument(p, meID, "a.pdf")
	d2 := e.store.addDocument(p, meID, "b.pdf")
	other := e.store.addDocument(kept, meID, "c.pdf")
	already := e.store.addDocument(p, meID, "d.pdf")
	e.store.deleted[already] = meID
	before := e.store.eventCount()

	if rec := e.do(http.MethodDelete, "/patients/"+p.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	events := e.store.newEvents(before)
	if len(events) != 1 || events[0].Action != actPatientDeleted || events[0].PatientID == nil ||
		*events[0].PatientID != p.ID || events[0].Details["documents"] != 2 {
		t.Fatalf("audit = %+v", events)
	}
	raw, _ := json.Marshal(events[0].Details)
	if strings.Contains(string(raw), p.FullName) || strings.Contains(string(raw), "SH-1") {
		t.Errorf("audit details hold the patient: %s", raw)
	}
	for _, d := range []string{d1, d2} {
		if e.store.deleted[d] != meID {
			t.Errorf("document %s was not deleted with its patient", d)
		}
	}
	if _, gone := e.store.deleted[other]; gone {
		t.Error("another patient's document was deleted")
	}

	// Gone from every page and list, as another organisation's would be.
	for _, path := range []string{"/patients/" + p.ID, "/patients/" + p.ID + "/documents",
		"/patients/" + p.ID + "/summary", "/documents/" + d1, "/documents/" + d1 + "/record"} {
		if rec := e.do(http.MethodGet, path, auth, nil, ""); rec.Code != http.StatusNotFound {
			t.Errorf("GET %s = %d, want 404", path, rec.Code)
		}
	}
	patients := decodeJSON[[]db.Patient](t, e.do(http.MethodGet, "/patients", auth, nil, ""))
	if len(patients) != 1 || patients[0].ID != kept.ID {
		t.Errorf("patients = %+v", patients)
	}
	docs := decodeJSON[struct {
		Documents []db.DocumentEntry `json:"documents"`
	}](t, e.do(http.MethodGet, "/documents", auth, nil, ""))
	if len(docs.Documents) != 1 || docs.Documents[0].DocumentID != other {
		t.Errorf("documents = %+v", docs.Documents)
	}
	// Nothing can be added to them, and deleting them again finds no one.
	if rec := e.sendJSON(http.MethodPatch, "/patients/"+p.ID, auth, map[string]any{"full_name": "X"}); rec.Code != http.StatusNotFound {
		t.Errorf("PATCH = %d", rec.Code)
	}
	if rec := e.do(http.MethodDelete, "/patients/"+p.ID, auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("second delete = %d", rec.Code)
	}
}

func TestOnlyACliniciansOwnOrganisationsPatientIsDeleted(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	theirs := e.store.addPatient("org-2", "OT-1")
	if rec := e.do(http.MethodDelete, "/patients/"+theirs.ID, auth, nil, ""); rec.Code != http.StatusNotFound {
		t.Errorf("another organisation's patient: %d", rec.Code)
	}
	if _, gone := e.store.deletedPatients[theirs.ID]; gone {
		t.Error("deleted another organisation's patient")
	}
	_, admin := e.loginWith("admin@hospital.test", db.RoleAdmin)
	mine := e.store.addPatient("org-1", "SH-1")
	if rec := e.do(http.MethodDelete, "/patients/"+mine.ID, admin, nil, ""); rec.Code != http.StatusForbidden {
		t.Errorf("an admin without patient.delete: %d", rec.Code)
	}
}

func TestAPatientDeleteFailsClosedWhenItCantBeAudited(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	e.store.failAudit = errTest
	if rec := e.do(http.MethodDelete, "/patients/"+p.ID, auth, nil, ""); rec.Code != http.StatusInternalServerError {
		t.Errorf("status = %d", rec.Code)
	}
	if _, gone := e.store.deletedPatients[p.ID]; gone {
		t.Error("deleted without its audit row")
	}
}
