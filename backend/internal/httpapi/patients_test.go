package httpapi

import (
	"encoding/json"
	"net/http"
	"strings"
	"testing"
	"time"

	"backend/internal/db"
)

func TestCreatePatient(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")

	rec := e.postJSON("/patients", auth, map[string]any{
		"mrn": " SH-100231 ", "full_name": "  Meera   Iyer ", "date_of_birth": "1967-04-12", "sex": "F",
	})

	if rec.Code != http.StatusCreated {
		t.Fatalf("status = %d: %s", rec.Code, rec.Body)
	}
	p := decodeJSON[db.Patient](t, rec)
	if p.ID == "" || deref(p.MRN) != "SH-100231" || p.FullName != "Meera Iyer" || deref(p.DateOfBirth) != "1967-04-12" ||
		deref(p.Sex) != "F" || p.AgeYears != nil || deref(p.CreatedBy) != me {
		t.Errorf("patient = %+v", p)
	}
	if stored := e.store.patients[p.ID]; stored.OrgID != "org-1" {
		t.Errorf("stored in %q, want the caller's organisation", stored.OrgID)
	}
	if strings.Contains(rec.Body.String(), "org_id") {
		t.Error("the response carries the organisation id")
	}
}

func TestCreatePatientWithAnAgeOnly(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")

	rec := e.postJSON("/patients", auth, map[string]any{"mrn": "SH-2", "full_name": "Kabir Sethi", "age_years": 46})

	p := decodeJSON[db.Patient](t, rec)
	if rec.Code != http.StatusCreated || p.AgeYears == nil || *p.AgeYears != 46 || p.DateOfBirth != nil {
		t.Errorf("%d %+v", rec.Code, p)
	}
}

func TestCreatePatientRejectsBadInput(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	for name, body := range map[string]map[string]any{
		"no name":          {"mrn": "SH-1"},
		"long mrn":         {"mrn": strings.Repeat("1", 65), "full_name": "A"},
		"bad date":         {"mrn": "SH-1", "full_name": "A", "date_of_birth": "12/04/1967"},
		"future birth":     {"mrn": "SH-1", "full_name": "A", "date_of_birth": "2999-01-01"},
		"date and age":     {"mrn": "SH-1", "full_name": "A", "date_of_birth": "1967-04-12", "age_years": 50},
		"negative age":     {"mrn": "SH-1", "full_name": "A", "age_years": -1},
		"unknown sex":      {"mrn": "SH-1", "full_name": "A", "sex": "female"},
		"unknown field":    {"mrn": "SH-1", "full_name": "A", "org_id": "org-2"},
		"mrn not a string": {"mrn": 5, "full_name": "A"},
	} {
		if rec := e.postJSON("/patients", auth, body); rec.Code != http.StatusBadRequest {
			t.Errorf("%s: status = %d, want 400", name, rec.Code)
		}
	}
	if len(e.store.patients) != 0 {
		t.Errorf("%d patients stored", len(e.store.patients))
	}
}

func TestAnMRNIsUniqueInTheOrganisation(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	e.store.addPatient("org-1", "SH-1")
	e.store.addPatient("org-2", "SH-2")

	if rec := e.postJSON("/patients", auth, map[string]any{"mrn": "SH-1", "full_name": "A"}); rec.Code != http.StatusConflict {
		t.Errorf("same MRN: status = %d, want 409", rec.Code)
	}
	if rec := e.postJSON("/patients", auth, map[string]any{"mrn": "SH-2", "full_name": "A"}); rec.Code != http.StatusCreated {
		t.Errorf("another organisation's MRN: status = %d, want 201", rec.Code)
	}
}

func TestListPatientsSearchesTheOrganisationOnly(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	mine := e.store.addPatient("org-1", "SH-100231")
	e.store.addPatient("org-2", "SH-100232")

	all := decodeJSON[[]db.Patient](t, e.do(http.MethodGet, "/patients", auth, nil, ""))
	if len(all) != 1 || all[0].ID != mine.ID {
		t.Errorf("listed %+v, want only the organisation's patient", all)
	}
	found := decodeJSON[[]db.Patient](t, e.do(http.MethodGet, "/patients?q=sh-1002", auth, nil, ""))
	if len(found) != 1 || found[0].ID != mine.ID {
		t.Errorf("search by MRN = %+v", found)
	}
	none := e.do(http.MethodGet, "/patients?q=nobody", auth, nil, "")
	if got := strings.TrimSpace(none.Body.String()); got != "[]" {
		t.Errorf("no match = %q, want []", got)
	}
	if rec := e.do(http.MethodGet, "/patients?q="+strings.Repeat("a", 101), auth, nil, ""); rec.Code != http.StatusBadRequest {
		t.Errorf("long search: status = %d, want 400", rec.Code)
	}
}

// The unsearched list shows every patient's name, so its audit row keeps
// their ids, which the log's patient filter matches; a searched list keeps
// only the count, as the search text can be a name. See
// docs/adr/0010-staff-access-and-security.md.
func TestTheUnsearchedPatientListIsAuditedWithItsPatients(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	a, b := e.store.addPatient("org-1", "SH-1"), e.store.addPatient("org-1", "SH-2")

	e.do(http.MethodGet, "/patients", auth, nil, "")
	ev := e.store.audit[len(e.store.audit)-1]
	ids, _ := ev.Details["patient_ids"].([]string)
	if ev.Action != actPatientsListed || len(ids) != 2 || !listsPatient(ev.Details, a.ID) || !listsPatient(ev.Details, b.ID) {
		t.Errorf("unsearched list: %s %v", ev.Action, ev.Details)
	}

	e.do(http.MethodGet, "/patients?q=sh-1", auth, nil, "")
	ev = e.store.audit[len(e.store.audit)-1]
	if _, ok := ev.Details["patient_ids"]; ok || ev.Details["searched"] != true {
		t.Errorf("searched list: %v", ev.Details)
	}
}

// Each listed patient carries how many of their documents need attention:
// flagged or failed, not passed, verified or deleted ones.
func TestThePatientListCountsWhatNeedsAttention(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	for name, status := range map[string]string{"a.pdf": "needs_review", "b.pdf": "failed", "c.pdf": "checks_passed",
		"d.pdf": "verified", "e.pdf": "needs_review"} {
		id := e.store.addDocument(p, me, name)
		e.store.insights[id] = &db.Insight{DocumentID: id, Status: status}
		if name == "e.pdf" {
			e.store.deleted[id] = me
		}
	}
	all := decodeJSON[[]db.Patient](t, e.do(http.MethodGet, "/patients", auth, nil, ""))
	if len(all) != 1 || all[0].Attention == nil || *all[0].Attention != 2 {
		t.Fatalf("listed %+v, want 2 needing attention", all)
	}
}

func TestUpdatePatientChangesOnlyTheGivenFields(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	e.store.patients[p.ID].Sex = strPtr("F")
	e.store.patients[p.ID].DateOfBirth = strPtr("1967-04-12")

	rec := e.sendJSON(http.MethodPatch, "/patients/"+p.ID, auth, map[string]any{"full_name": "Meera Iyer"})
	got := decodeJSON[db.Patient](t, rec)
	if rec.Code != http.StatusOK || got.FullName != "Meera Iyer" || deref(got.MRN) != "SH-1" || deref(got.Sex) != "F" ||
		deref(got.DateOfBirth) != "1967-04-12" {
		t.Errorf("%d %+v", rec.Code, got)
	}

	// Switching to an age needs the date cleared in the same request.
	if rec := e.sendJSON(http.MethodPatch, "/patients/"+p.ID, auth, map[string]any{"age_years": 58}); rec.Code != http.StatusBadRequest {
		t.Errorf("age beside a date: status = %d, want 400", rec.Code)
	}
	rec = e.sendJSON(http.MethodPatch, "/patients/"+p.ID, auth, map[string]any{"age_years": 58, "date_of_birth": nil})
	got = decodeJSON[db.Patient](t, rec)
	if rec.Code != http.StatusOK || got.DateOfBirth != nil || got.AgeYears == nil || *got.AgeYears != 58 {
		t.Errorf("%d %+v", rec.Code, got)
	}
	// The MRN is optional: it can be cleared.
	rec = e.sendJSON(http.MethodPatch, "/patients/"+p.ID, auth, map[string]any{"mrn": nil})
	if got = decodeJSON[db.Patient](t, rec); rec.Code != http.StatusOK || got.MRN != nil {
		t.Errorf("clearing the MRN: %d %+v", rec.Code, got)
	}
}

// The MRN is optional, like the date of birth or age and the sex; a blank
// one is none. A patient with the same name and date of birth as another
// is warned about, not refused. See
// docs/adr/0015-patient-records-on-the-desktop.md.
func TestAPatientNeedsOnlyAName(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	for _, body := range []map[string]any{
		{"full_name": "Asha Rao", "date_of_birth": "1967-04-12"},
		{"mrn": "  ", "full_name": "Asha  rao", "date_of_birth": "1967-04-12"},
		{"mrn": nil, "full_name": "Kabir Sethi"},
	} {
		rec := e.postJSON("/patients", auth, body)
		if rec.Code != http.StatusCreated {
			t.Fatalf("%v: status = %d: %s", body, rec.Code, rec.Body)
		}
		if strings.Contains(rec.Body.String(), `"mrn":""`) {
			t.Errorf("a blank MRN was stored: %s", rec.Body)
		}
	}
	if len(e.store.patients) != 3 {
		t.Fatalf("%d patients stored", len(e.store.patients))
	}
	var raw map[string]any
	rec := e.postJSON("/patients", auth, map[string]any{"full_name": "ASHA RAO", "date_of_birth": "1967-04-12"})
	if err := json.Unmarshal(rec.Body.Bytes(), &raw); err != nil || rec.Code != http.StatusCreated {
		t.Fatalf("%d %s", rec.Code, rec.Body)
	}
	if raw["mrn"] != nil || raw["same_name_and_birth"] != float64(2) {
		t.Errorf("response = %v", raw)
	}
	// Another birth date, or none: no warning.
	rec = e.postJSON("/patients", auth, map[string]any{"full_name": "Asha Rao", "date_of_birth": "1970-01-01"})
	if strings.Contains(rec.Body.String(), "same_name_and_birth") {
		t.Errorf("warned for another date of birth: %s", rec.Body)
	}
}

func TestADeletedPatientsMRNCanBeGivenAgain(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	first := decodeJSON[db.Patient](t, e.postJSON("/patients", auth, map[string]any{"mrn": "SH-9", "full_name": "A"}))
	if rec := e.postJSON("/patients", auth, map[string]any{"mrn": "sh - 9", "full_name": "B"}); rec.Code != http.StatusConflict {
		t.Fatalf("a live patient's MRN: status = %d", rec.Code)
	}
	if rec := e.do(http.MethodDelete, "/patients/"+first.ID, auth, nil, ""); rec.Code != http.StatusNoContent {
		t.Fatalf("delete: %d", rec.Code)
	}
	if rec := e.postJSON("/patients", auth, map[string]any{"mrn": "SH-9", "full_name": "B"}); rec.Code != http.StatusCreated {
		t.Errorf("a deleted patient's MRN: status = %d", rec.Code)
	}
}

func TestAnMRNThatDiffersOnlyInCaseOrSpacingIsTaken(t *testing.T) {
	e := newTestEnv(t)
	_, session := e.login("me@hospital.test")
	e.store.addPatient("org-1", "SYN-123")
	for _, mrn := range []string{"syn-123", "SYN -123", " SYN\u00a0-123 "} {
		rec := e.postJSON("/patients", session, map[string]any{"mrn": mrn, "full_name": "Other"})
		if rec.Code != http.StatusConflict {
			t.Errorf("%q: status = %d, want 409", mrn, rec.Code)
		}
	}
}

// A form left open sends every field, so saving it would undo a change made
// since. So would an update that read the patient just before another wrote.
func TestAPatientChangedMeanwhileIsNotSavedOver(t *testing.T) {
	e := newTestEnv(t)
	_, session := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	patch := func(body string) int {
		return e.do(http.MethodPatch, "/patients/"+p.ID, session, strings.NewReader(body), "application/json").Code
	}
	opened := `"updated_at":"` + p.UpdatedAt.Format(time.RFC3339Nano) + `"`

	if code := patch(`{"mrn":"SH-2",` + opened + `}`); code != http.StatusOK {
		t.Fatalf("first save = %d", code)
	}
	if code := patch(`{"mrn":"SH-1","full_name":"New Name",` + opened + `}`); code != http.StatusConflict {
		t.Errorf("a save from the older page = %d, want 409", code)
	}

	e.store.beforeWrite = func() { // another update, after this one read the patient
		e.store.beforeWrite = nil
		e.store.patients[p.ID].UpdatedAt = p.UpdatedAt.Add(time.Hour)
	}
	if code := patch(`{"full_name":"New Name"}`); code != http.StatusConflict {
		t.Errorf("a save another overtook = %d, want 409", code)
	}
	if got := e.store.patients[p.ID]; deref(got.MRN) != "SH-2" || got.FullName == "New Name" {
		t.Errorf("patient = %+v", got)
	}
}

func TestUpdatePatientToATakenMRNConflicts(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	e.store.addPatient("org-1", "SH-2")

	if rec := e.sendJSON(http.MethodPatch, "/patients/"+p.ID, auth, map[string]any{"mrn": "SH-2"}); rec.Code != http.StatusConflict {
		t.Errorf("status = %d, want 409", rec.Code)
	}
}

// A patient of another organisation answers 404 on every patient route,
// and nothing reaches the AI service or the store.
func TestAnotherOrganisationsPatientIsNotFoundOnEveryRoute(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	theirs := e.store.addPatient("org-2", "SH-1")
	e.store.summaries[theirs.ID] = &db.PatientSummary{HTML: strPtr("<p>private</p>"), Status: strPtr("completed")}
	body, ct := multipartFile(t, "file", "cbc.pdf", pdfBytes)

	for _, r := range []struct{ method, path string }{
		{http.MethodGet, "/patients/" + theirs.ID},
		{http.MethodGet, "/patients/" + theirs.ID + "/documents"},
		{http.MethodGet, "/patients/" + theirs.ID + "/summary"},
		{http.MethodPost, "/patients/" + theirs.ID + "/summary"},
	} {
		rec := e.do(r.method, r.path, auth, nil, "")
		if rec.Code != http.StatusNotFound || strings.Contains(rec.Body.String(), "private") {
			t.Errorf("%s %s = %d %q, want 404", r.method, r.path, rec.Code, rec.Body)
		}
	}
	if rec := e.sendJSON(http.MethodPatch, "/patients/"+theirs.ID, auth, map[string]any{"full_name": "X"}); rec.Code != http.StatusNotFound {
		t.Errorf("PATCH = %d, want 404", rec.Code)
	}
	if rec := e.do(http.MethodPost, "/patients/"+theirs.ID+"/documents", auth, body, ct); rec.Code != http.StatusNotFound {
		t.Errorf("upload = %d, want 404", rec.Code)
	}
	if e.store.patients[theirs.ID].FullName == "X" {
		t.Error("another organisation's patient was changed")
	}
	if len(e.store.documents) != 0 || len(e.ai.received()) != 0 {
		t.Error("an upload to another organisation's patient was stored or processed")
	}
}

func TestPatientRouting(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	for _, tt := range []struct {
		method, path string
		want         int
	}{
		{http.MethodGet, "/patients/not-a-uuid", http.StatusBadRequest},
		{http.MethodGet, "/patients/", http.StatusNotFound},
		{http.MethodGet, "/patients/" + unknownID, http.StatusNotFound},
		{http.MethodGet, "/patients/" + p.ID + "/other", http.StatusNotFound},
		{http.MethodGet, "/patients/" + p.ID + "/documents/extra", http.StatusNotFound},
		{http.MethodPut, "/patients", http.StatusMethodNotAllowed},
		{http.MethodDelete, "/patients/" + p.ID + "/summary", http.StatusMethodNotAllowed},
	} {
		if rec := e.do(tt.method, tt.path, auth, nil, ""); rec.Code != tt.want {
			t.Errorf("%s %s = %d, want %d", tt.method, tt.path, rec.Code, tt.want)
		}
	}
}

func TestListPatientDocuments(t *testing.T) {
	e := newTestEnv(t)
	me, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	other := e.store.addPatient("org-1", "SH-2")
	mine := e.store.addDocument(p, me, "a.pdf")
	e.store.addDocument(other, me, "b.pdf")
	e.store.insights[mine] = &db.Insight{DocumentID: mine, Status: "verified"}

	empty := e.do(http.MethodGet, "/patients/"+e.store.addPatient("org-1", "SH-3").ID+"/documents", auth, nil, "")
	if got := strings.TrimSpace(empty.Body.String()); got != "[]" {
		t.Errorf("no documents = %q, want []", got)
	}
	rec := e.do(http.MethodGet, "/patients/"+p.ID+"/documents", auth, nil, "")
	docs := decodeJSON[[]db.Document](t, rec)
	if len(docs) != 1 || docs[0].ID != mine || docs[0].InsightStatus != "verified" {
		t.Errorf("listed %+v, want only %s, verified", docs, mine)
	}
	if strings.Contains(rec.Body.String(), "a.pdf") {
		t.Error("response leaks the storage path")
	}
}

// ----- The patient summary -----

func TestGetPatientSummaryReportsItsStatus(t *testing.T) {
	tests := []struct {
		name     string
		summary  *db.PatientSummary
		want     string
		wantHTML string
		wantErr  string
	}{
		{"never requested", nil, "none", "", ""},
		{"completed", &db.PatientSummary{HTML: strPtr("<p>s</p>"), Status: strPtr("completed")}, "completed", "<p>s</p>", ""},
		{"regenerating keeps the last summary", &db.PatientSummary{HTML: strPtr("<p>old</p>"), Status: strPtr("processing")}, "processing", "<p>old</p>", ""},
		{"failed", &db.PatientSummary{Status: strPtr("failed"), Error: strPtr("no documents")}, "failed", "", "no documents"},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			e := newTestEnv(t)
			_, auth := e.login("me@hospital.test")
			p := e.store.addPatient("org-1", "SH-1")
			if tt.summary != nil {
				e.store.summaries[p.ID] = tt.summary
			}

			resp := decodeJSON[patientSummaryResponse](t, e.do(http.MethodGet, "/patients/"+p.ID+"/summary", auth, nil, ""))

			if resp.Status != tt.want || resp.PatientID != p.ID {
				t.Errorf("response = %+v, want status %q", resp, tt.want)
			}
			if got := deref(resp.InsightsHTML); got != tt.wantHTML {
				t.Errorf("insights_html = %q, want %q", got, tt.wantHTML)
			}
			if got := deref(resp.ErrorMessage); got != tt.wantErr {
				t.Errorf("error_message = %q, want %q", got, tt.wantErr)
			}
		})
	}
}

func TestPatientSummaryIsRequestedForThatPatient(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")

	// A patient_id in the body must not change whose summary is built.
	rec := e.do(http.MethodPost, "/patients/"+p.ID+"/summary", auth,
		strings.NewReader(`{"patient_id": "someone-else"}`), "application/json")

	if rec.Code != http.StatusAccepted {
		t.Fatalf("status = %d, want 202", rec.Code)
	}
	calls := e.ai.received()
	if len(calls) != 1 || calls[0].Path != "/internal/generate-summary" ||
		calls[0].Token != testInternalToken || calls[0].Body["owner_id"] != p.ID || calls[0].Body["domain"] != "medical" {
		t.Errorf("AI calls = %+v, want one for %s", calls, p.ID)
	}
}

func TestPatientSummaryReportsAnUnavailableAIService(t *testing.T) {
	e := newTestEnv(t)
	_, auth := e.login("me@hospital.test")
	p := e.store.addPatient("org-1", "SH-1")
	e.ai.status = http.StatusServiceUnavailable

	if rec := e.do(http.MethodPost, "/patients/"+p.ID+"/summary", auth, nil, ""); rec.Code != http.StatusBadGateway {
		t.Errorf("status = %d, want 502", rec.Code)
	}
}

// A date of birth is compared with today's date where the API runs, not
// with UTC midnight against the clock.
func TestADateOfBirthIsCheckedAgainstTheLocalDate(t *testing.T) {
	dob := func(s string) db.PatientFields {
		return db.PatientFields{FullName: "A", DateOfBirth: &s}
	}
	ist := time.FixedZone("IST", 5*3600+1800)
	early := time.Date(2026, 12, 5, 1, 0, 0, 0, ist)
	if msg := checkPatientFields(dob("2026-12-05"), early); msg != "" {
		t.Errorf("today's date at 01:00 IST refused: %s", msg)
	}
	if msg := checkPatientFields(dob("2026-12-06"), early); msg == "" {
		t.Error("tomorrow's date accepted at 01:00 IST")
	}
	west := time.FixedZone("UTC-8", -8*3600)
	evening := time.Date(2026, 12, 4, 20, 0, 0, 0, west)
	if msg := checkPatientFields(dob("2026-12-05"), evening); msg == "" {
		t.Error("tomorrow's date accepted at 20:00 in UTC-8")
	}
	if msg := checkPatientFields(dob("2026-12-04"), evening); msg != "" {
		t.Errorf("today's date at 20:00 in UTC-8 refused: %s", msg)
	}
}
