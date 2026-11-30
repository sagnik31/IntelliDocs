-- Migration 0002: deleting a patient is soft, as deleting a document is.
-- The patient's row gains deleted_at and deleted_by, and a trigger clears
-- their summary when they are deleted. See
-- docs/adr/0015-patient-records-on-the-desktop.md.

ALTER TABLE patients
    ADD COLUMN deleted_at timestamptz,
    ADD COLUMN deleted_by uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    ADD CHECK (deleted_by IS NULL OR deleted_at IS NOT NULL);

-- Deleting a patient clears their summary page and stops a build under
-- way: moving updated_at on takes the build's claim, so its result is
-- never written, and nothing rebuilds a deleted patient's summary (the AI
-- service won't claim it). Their documents are deleted in the same
-- transaction. The API may not write patient_summaries, so the owner's
-- function does. See docs/adr/0015-patient-records-on-the-desktop.md.
CREATE FUNCTION clear_summary_of_deleted_patient() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.patient_summaries
    SET html = NULL, status = 'completed', error = NULL,
        rerun_requested = false, updated_at = clock_timestamp()
    WHERE patient_id = NEW.id;
    RETURN NULL;
END;
$$;
CREATE TRIGGER patients_deleted_clear_summary
    AFTER UPDATE OF deleted_at ON patients
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
    EXECUTE FUNCTION clear_summary_of_deleted_patient();
