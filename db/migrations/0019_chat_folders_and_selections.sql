-- Migration 0019: questions over any folder or over picked documents. A
-- conversation of the new model belongs to its organisation (org_id) and
-- is about one folder (folder_id) or about the documents picked when it
-- began (chat_conversation_documents); one of the old model stays about a
-- patient or a case. The owners view gives each conversation's kind of
-- owner. Deleting a folder hides its conversations, as deleting a patient
-- does.

ALTER TABLE chat_conversations
    ADD COLUMN org_id    uuid REFERENCES organizations (id),
    ADD COLUMN folder_id uuid REFERENCES folders (id) ON DELETE CASCADE;
ALTER TABLE chat_conversations DROP CONSTRAINT chat_conversations_one_owner;
ALTER TABLE chat_conversations ADD CONSTRAINT chat_conversations_one_owner CHECK (
    num_nonnulls(patient_id, case_id, folder_id) <= 1
    AND (num_nonnulls(patient_id, case_id) = 1) = (org_id IS NULL));
CREATE INDEX chat_conversations_folder_idx
    ON chat_conversations (folder_id, started_by, updated_at)
    WHERE deleted_at IS NULL;
CREATE INDEX chat_conversations_org_idx
    ON chat_conversations (org_id, started_by, updated_at)
    WHERE deleted_at IS NULL AND org_id IS NOT NULL;

CREATE TABLE chat_conversation_documents (
    conversation_id uuid NOT NULL REFERENCES chat_conversations (id) ON DELETE CASCADE,
    document_id     uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    PRIMARY KEY (conversation_id, document_id)
);
CREATE INDEX chat_conversation_documents_document_idx
    ON chat_conversation_documents (document_id);

CREATE FUNCTION chat_selection_same_org() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM chat_conversations c
                     JOIN documents d ON d.org_id = c.org_id
                    WHERE c.id = NEW.conversation_id AND c.folder_id IS NULL
                      AND d.id = NEW.document_id) THEN
        RAISE EXCEPTION 'only a selection conversation picks documents, of its own organisation';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER chat_conversation_documents_same_org
    BEFORE INSERT OR UPDATE ON chat_conversation_documents
    FOR EACH ROW EXECUTE FUNCTION chat_selection_same_org();

CREATE OR REPLACE VIEW chat_conversation_owners AS
SELECT c.id                                              AS conversation_id,
       COALESCE(p.org_id, k.org_id, c.org_id)            AS org_id,
       c.deleted_at                                      AS conversation_deleted_at,
       COALESCE(p.deleted_at, k.deleted_at, f.deleted_at) AS owner_deleted_at,
       COALESCE(c.patient_id, c.case_id, c.folder_id, c.id) AS owner_id,
       CASE WHEN c.patient_id IS NOT NULL THEN 'medical'
            WHEN c.case_id IS NOT NULL THEN k.domain END AS domain,
       CASE WHEN c.patient_id IS NOT NULL THEN 'patient'
            WHEN c.case_id IS NOT NULL THEN 'case'
            WHEN c.folder_id IS NOT NULL THEN 'folder'
            ELSE 'selection' END                         AS owner_kind
FROM chat_conversations c
LEFT JOIN patients p ON p.id = c.patient_id
LEFT JOIN cases k ON k.id = c.case_id
LEFT JOIN folders f ON f.id = c.folder_id;

CREATE FUNCTION hide_chats_of_deleted_folder() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.chat_turns t
    SET cancel_requested = true, updated_at = clock_timestamp()
    FROM public.chat_conversations c
    WHERE t.conversation_id = c.id AND c.folder_id = NEW.id
      AND t.status IN ('queued', 'running');
    UPDATE public.chat_conversations
    SET deleted_at = NEW.deleted_at, deleted_by = NEW.deleted_by
    WHERE folder_id = NEW.id AND deleted_at IS NULL;
    RETURN NULL;
END;
$$;
CREATE TRIGGER folders_deleted_hide_chats
    AFTER UPDATE OF deleted_at ON folders
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
    EXECUTE FUNCTION hide_chats_of_deleted_folder();
