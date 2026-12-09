// src/patients.js

const SEX_LABELS = { F: "Female", M: "Male", O: "Other" };

// The details a form changed: only the fields that differ from the patient
// it was opened on (null for a cleared one).
export function changedDetails(patient, details) {
  return Object.fromEntries(
    Object.entries(details).filter(([field, value]) => value !== (patient[field] ?? null))
  );
}

// "Female · born 1967-04-12", "Male · 46 years", or "" when neither is known.
export function describePatient(p) {
  const parts = [];
  if (p.sex) parts.push(SEX_LABELS[p.sex] || p.sex);
  if (p.date_of_birth) parts.push(`born ${p.date_of_birth}`);
  else if (p.age_years != null) parts.push(`${p.age_years} years`);
  return parts.join(" · ");
}

// What to ask before deleting a patient. Deleting hides them and their
// documents everywhere and clears their summary; nothing is removed from
// the database or the disk, and the app can't bring them back yet. See
// docs/adr/0015-patient-records-on-the-desktop.md.
export function deletePatientQuestion(patient, documentCount) {
  const docs =
    documentCount === 0
      ? ""
      : ` and ${documentCount === 1 ? "their document" : `their ${documentCount} documents`}`;
  return (
    `Delete ${patient.full_name}${docs}? They will no longer appear anywhere in IntelliDocs, and their summary is ` +
    "cleared. The app can't bring them back, but nothing is erased from this computer: the records and files " +
    "stay in the data folder until it is purged."
  );
}

// What to ask before deleting a document.
export function deleteDocumentQuestion(doc) {
  return `Delete ${doc.original_name}? It will no longer appear for this patient. Nothing is erased from this computer.`;
}

// The warning for a patient just added with the same name and date of
// birth as others: it may be a duplicate, but two people can share both,
// so it isn't refused. "" when there is none.
export function duplicateWarning(sameNameAndBirth) {
  const n = Number(sameNameAndBirth) || 0;
  if (n <= 0) return "";
  const others = n === 1 ? "Another patient has" : `${n} other patients have`;
  return `${others} the same name and date of birth. If this is the same person, delete this record and use the other one.`;
}
