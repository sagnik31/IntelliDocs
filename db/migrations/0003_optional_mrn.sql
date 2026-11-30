-- Migration 0003: the MRN is optional, and unique (ignoring case and
-- spaces) only among the organisation's patients not deleted. See
-- docs/adr/0015-patient-records-on-the-desktop.md.

ALTER TABLE patients ALTER COLUMN mrn DROP NOT NULL;
ALTER TABLE patients DROP CONSTRAINT patients_org_id_mrn_key;
DROP INDEX patients_org_id_mrn_key_idx;
CREATE UNIQUE INDEX patients_org_id_mrn_key_idx
    ON patients (org_id, lower(regexp_replace(mrn, '\s', '', 'g')))
    WHERE deleted_at IS NULL AND mrn IS NOT NULL;
