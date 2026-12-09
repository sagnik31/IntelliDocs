-- Migration 0018: summaries per folder. A patient's or a vendor's folder
-- has its summary, built by the AI service through the folder's pack by
-- the patient summary's rules. Deleting a document clears its folder's
-- page, as does moving a document into or out of the folder (a person's
-- move, a merge or split, or filing again after a correction), and
-- deleting the folder clears its summary and stops a build under way.

CREATE TABLE folder_summaries (
    folder_id       uuid PRIMARY KEY REFERENCES folders (id) ON DELETE CASCADE,
    html            text,
    status          text NOT NULL CHECK (status IN ('processing', 'completed', 'failed')),
    error           text,
    rerun_requested boolean NOT NULL DEFAULT false,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION clear_folder_summary_of_document() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.folder_summaries
    SET html = NULL, rerun_requested = (status = 'processing')
    WHERE folder_id IN (OLD.folder_id, NEW.folder_id);
    RETURN NULL;
END;
$$;
CREATE TRIGGER documents_deleted_clear_folder_summary
    AFTER UPDATE OF deleted_at ON documents
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL
                       AND NEW.folder_id IS NOT NULL)
    EXECUTE FUNCTION clear_folder_summary_of_document();
CREATE TRIGGER documents_moved_clear_folder_summary
    AFTER UPDATE OF folder_id ON documents
    FOR EACH ROW WHEN (OLD.folder_id IS DISTINCT FROM NEW.folder_id)
    EXECUTE FUNCTION clear_folder_summary_of_document();

CREATE FUNCTION clear_summary_of_deleted_folder() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.folder_summaries
    SET html = NULL, status = 'completed', error = NULL,
        rerun_requested = false, updated_at = clock_timestamp()
    WHERE folder_id = NEW.id;
    RETURN NULL;
END;
$$;
CREATE TRIGGER folders_deleted_clear_summary
    AFTER UPDATE OF deleted_at ON folders
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
    EXECUTE FUNCTION clear_summary_of_deleted_folder();
