-- Migration 0008: questions about a case's documents. A conversation is
-- about a patient or, now, another domain pack's case (a folder of
-- invoices), exactly one of the two; deleting a case hides its
-- conversations, as deleting a patient hides theirs.
-- See docs/adr/0018-domain-packs.md.

ALTER TABLE chat_conversations
    ALTER COLUMN patient_id DROP NOT NULL,
    ADD COLUMN case_id uuid REFERENCES cases (id) ON DELETE CASCADE,
    ADD CONSTRAINT chat_conversations_one_owner CHECK (num_nonnulls(patient_id, case_id) = 1);
CREATE INDEX chat_conversations_case_idx
    ON chat_conversations (case_id, started_by, updated_at)
    WHERE deleted_at IS NULL;

-- Deleting a case does the same for the case's conversations.
-- See docs/adr/0018-domain-packs.md.
CREATE FUNCTION hide_chats_of_deleted_case() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.chat_turns t
    SET cancel_requested = true, updated_at = clock_timestamp()
    FROM public.chat_conversations c
    WHERE t.conversation_id = c.id AND c.case_id = NEW.id
      AND t.status IN ('queued', 'running');
    UPDATE public.chat_conversations
    SET deleted_at = NEW.deleted_at, deleted_by = NEW.deleted_by
    WHERE case_id = NEW.id AND deleted_at IS NULL;
    RETURN NULL;
END;
$$;
CREATE TRIGGER cases_deleted_hide_chats
    AFTER UPDATE OF deleted_at ON cases
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
    EXECUTE FUNCTION hide_chats_of_deleted_case();
