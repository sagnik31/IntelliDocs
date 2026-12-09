-- Migration 0012: a view of each chat conversation's case and domain, so
-- the AI service reads which pack's chat answers a question from the
-- database, as it reads a document's from document_owners.
-- See docs/adr/0018-domain-packs.md.

-- A chat conversation's case, as document_owners gives a document's: its
-- patient (the medical pack) or its case of another pack, the case's
-- organisation and delete, the conversation's delete, and the domain whose
-- chat answers it. See docs/adr/0018-domain-packs.md.
CREATE VIEW chat_conversation_owners AS
SELECT c.id                                 AS conversation_id,
       COALESCE(p.org_id, k.org_id)         AS org_id,
       c.deleted_at                         AS conversation_deleted_at,
       COALESCE(p.deleted_at, k.deleted_at) AS owner_deleted_at,
       COALESCE(c.patient_id, c.case_id)    AS owner_id,
       COALESCE(k.domain, 'medical')        AS domain
FROM chat_conversations c
LEFT JOIN patients p ON p.id = c.patient_id
LEFT JOIN cases k ON k.id = c.case_id;
