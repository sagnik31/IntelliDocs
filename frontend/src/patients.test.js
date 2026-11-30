import { test } from "node:test";
import assert from "node:assert/strict";
import { changedDetails, deleteDocumentQuestion, deletePatientQuestion, duplicateWarning } from "./patients.js";

const patient = { id: "p", mrn: "S-100", full_name: "Asha Rao", date_of_birth: "1967-04-12", age_years: null, sex: "F" };
const details = { mrn: "S-100", full_name: "Asha Rao", date_of_birth: "1967-04-12", age_years: null, sex: "F" };

test("an edit sends only the fields it changed, so another clinician's edit stays", () => {
  assert.deepEqual(changedDetails(patient, details), {});
  assert.deepEqual(changedDetails(patient, { ...details, full_name: "Asha R." }), { full_name: "Asha R." });
  assert.deepEqual(changedDetails(patient, { ...details, sex: null }), { sex: null });
  assert.deepEqual(changedDetails(patient, { ...details, date_of_birth: null, age_years: 59 }), {
    date_of_birth: null,
    age_years: 59,
  });
  // The API may leave an empty field out.
  assert.deepEqual(changedDetails({ mrn: "S-100", full_name: "Asha Rao", date_of_birth: "1967-04-12", sex: "F" }, details), {});
});

test("deleting asks first, says what goes and that nothing is erased", () => {
  const p = { full_name: "Asha Rao" };
  assert.match(deletePatientQuestion(p, 3), /^Delete Asha Rao and their 3 documents\?/);
  assert.match(deletePatientQuestion(p, 1), /^Delete Asha Rao and their document\?/);
  assert.match(deletePatientQuestion(p, 0), /^Delete Asha Rao\?/);
  assert.match(deletePatientQuestion(p, 0), /nothing is erased/);
  assert.match(deleteDocumentQuestion({ original_name: "cbc.pdf" }), /^Delete cbc\.pdf\?.*Nothing is erased/);
});

test("a patient with the same name and date of birth is warned about, not refused", () => {
  assert.equal(duplicateWarning(0), "");
  assert.equal(duplicateWarning(undefined), "");
  assert.match(duplicateWarning(1), /^Another patient has the same name and date of birth/);
  assert.match(duplicateWarning(2), /^2 other patients have/);
});

test("clearing the MRN sends it as null", () => {
  assert.deepEqual(changedDetails({ mrn: "SH-1" }, { mrn: null }), { mrn: null });
  assert.deepEqual(changedDetails({ mrn: null }, { mrn: null }), {});
});
