-- Migration 0011: a summary for each case of another domain pack (a folder
-- of invoices), stored and cleared as the patient summary is.
-- See docs/adr/0018-domain-packs.md.

-- A case's summary (a folder's, for the finance pack), built by the AI
-- service through the case's pack, by the patient summary's rules: no row
-- until one is first asked for; status 'processing' while a run holds the
-- claim, whose result and failure are written only while updated_at still
-- equals the claim it set; rerun_requested when a request arrives during a
-- run. See docs/adr/0018-domain-packs.md.
CREATE TABLE case_summaries (
    case_id         uuid PRIMARY KEY REFERENCES cases (id) ON DELETE CASCADE,
    html            text,            -- the summary page, kept while a new one is built
    status          text NOT NULL CHECK (status IN ('processing', 'completed', 'failed')),
    error           text,            -- masked; set when status is failed
    rerun_requested boolean NOT NULL DEFAULT false,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Deleting a case's document takes the case's summary page with it, and
-- deleting a case clears its summary and stops a build under way, as for a
-- patient (above). The API may not write case_summaries, so the owner's
-- functions do. See docs/adr/0018-domain-packs.md.
CREATE FUNCTION clear_case_summary_of_deleted_document() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.case_summaries
    SET html = NULL, rerun_requested = (status = 'processing')
    WHERE case_id = NEW.case_id;
    RETURN NULL;
END;
$$;
CREATE TRIGGER documents_deleted_clear_case_summary
    AFTER UPDATE OF deleted_at ON documents
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL
                       AND NEW.case_id IS NOT NULL)
    EXECUTE FUNCTION clear_case_summary_of_deleted_document();

CREATE FUNCTION clear_summary_of_deleted_case() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.case_summaries
    SET html = NULL, status = 'completed', error = NULL,
        rerun_requested = false, updated_at = clock_timestamp()
    WHERE case_id = NEW.id;
    RETURN NULL;
END;
$$;
CREATE TRIGGER cases_deleted_clear_summary
    AFTER UPDATE OF deleted_at ON cases
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
    EXECUTE FUNCTION clear_summary_of_deleted_case();
