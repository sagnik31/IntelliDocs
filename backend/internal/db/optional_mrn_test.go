package db

import (
	"context"
	"errors"
	"testing"
	"time"
)

// The MRN is optional, and unique only among patients not deleted; the
// same name and date of birth is warned about, not refused. See
// docs/adr/0015-patient-records-on-the-desktop.md.
func TestTheMRNIsOptionalAndUniqueOnlyAmongLivePatients(t *testing.T) {
	s := store(t)
	ctx := context.Background()
	me := mustUser(t, s, "me@hospital.test")
	born := strPtr("1967-04-12")
	a, err := s.CreatePatient(ctx, me.OrgID, me.ID, PatientFields{FullName: "Asha Rao", DateOfBirth: born}, nil)
	if err != nil || a.MRN != nil || a.SameNameAndBirth != 0 {
		t.Fatalf("no MRN: %+v, %v", a, err)
	}
	// A second patient without an MRN, with the same name and birth date.
	b, err := s.CreatePatient(ctx, me.OrgID, me.ID, PatientFields{FullName: "asha  RAO", DateOfBirth: born}, nil)
	if err != nil || b.SameNameAndBirth != 1 {
		t.Fatalf("same name and birth: %+v, %v", b, err)
	}
	if c, _ := s.CreatePatient(ctx, me.OrgID, me.ID, PatientFields{FullName: "Asha Rao"}, nil); c.SameNameAndBirth != 0 {
		t.Errorf("warned without a date of birth: %+v", c)
	}
	if got, _ := s.GetPatient(ctx, me.OrgID, b.ID); got.SameNameAndBirth != 0 {
		t.Errorf("the warning is only for the patient just added: %+v", got)
	}

	// An MRN given later, then cleared.
	up, err := s.UpdatePatient(ctx, me.OrgID, a.ID, a.UpdatedAt, PatientFields{MRN: "SH-1", FullName: "Asha Rao", DateOfBirth: born}, nil)
	if err != nil || up.MRN == nil || *up.MRN != "SH-1" {
		t.Fatalf("given an MRN: %+v, %v", up, err)
	}
	if _, err := s.CreatePatient(ctx, me.OrgID, me.ID, PatientFields{MRN: "sh-1", FullName: "X"}, nil); !errors.Is(err, ErrMRNTaken) {
		t.Errorf("a live patient's MRN: %v", err)
	}
	up, err = s.UpdatePatient(ctx, me.OrgID, a.ID, up.UpdatedAt, PatientFields{FullName: "Asha Rao", DateOfBirth: born}, nil)
	if err != nil || up.MRN != nil {
		t.Fatalf("MRN cleared: %+v, %v", up, err)
	}

	// A deleted patient's MRN can be given to a new record.
	d, _ := s.CreatePatient(ctx, me.OrgID, me.ID, PatientFields{MRN: "SH-2", FullName: "D"}, nil)
	if _, ok, err := s.SoftDeletePatient(ctx, me.OrgID, d.ID, me.ID, time.Now(), nil); err != nil || !ok {
		t.Fatal(err)
	}
	if _, err := s.CreatePatient(ctx, me.OrgID, me.ID, PatientFields{MRN: "SH-2", FullName: "E"}, nil); err != nil {
		t.Errorf("a deleted patient's MRN: %v", err)
	}
	// A search by MRN skips the patients without one.
	if list, _ := s.ListPatients(ctx, me.OrgID, "SH-2"); len(list) != 1 || list[0].FullName != "E" {
		t.Errorf("search = %+v", list)
	}
}
