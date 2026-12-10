-- Migration 0020: only the new model is left. Patients, cases and their
-- summaries go; every document and every chat conversation belongs to its
-- organisation (org_id is required), and the audit log keeps the folder
-- an event was on, not a patient. Rows of the old model are deleted with
-- what hangs off them (an installed database made before the folders is
-- started fresh: docs/desktop.md). The owners views keep only the new
-- model; the views built on document_owners are dropped with it and made
-- again unchanged. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

DROP VIEW chat_conversation_owners;
DROP VIEW document_owners CASCADE;

DROP TRIGGER patients_deleted_hide_chats ON patients;
DROP TRIGGER cases_deleted_hide_chats ON cases;
DROP FUNCTION hide_chats_of_deleted_patient();
DROP FUNCTION hide_chats_of_deleted_case();
DROP TRIGGER documents_deleted_clear_summary ON documents;
DROP TRIGGER documents_deleted_clear_case_summary ON documents;
DROP TRIGGER patients_deleted_clear_summary ON patients;
DROP TRIGGER cases_deleted_clear_summary ON cases;
DROP FUNCTION clear_summary_of_deleted_document();
DROP FUNCTION clear_summary_of_deleted_patient();
DROP FUNCTION clear_case_summary_of_deleted_document();
DROP FUNCTION clear_summary_of_deleted_case();

DELETE FROM chat_conversations WHERE org_id IS NULL;
DELETE FROM documents WHERE org_id IS NULL;

ALTER TABLE chat_conversations DROP CONSTRAINT chat_conversations_one_owner;
ALTER TABLE chat_conversations DROP COLUMN patient_id, DROP COLUMN case_id;
ALTER TABLE chat_conversations ALTER COLUMN org_id SET NOT NULL;
DROP INDEX chat_conversations_org_idx;
CREATE INDEX chat_conversations_org_idx
    ON chat_conversations (org_id, started_by, updated_at)
    WHERE deleted_at IS NULL;

ALTER TABLE documents DROP CONSTRAINT documents_one_owner;
ALTER TABLE documents DROP CONSTRAINT documents_one_model;
ALTER TABLE documents DROP CONSTRAINT documents_new_model_columns;
ALTER TABLE documents DROP COLUMN patient_id, DROP COLUMN case_id;
ALTER TABLE documents ALTER COLUMN org_id SET NOT NULL;
DROP INDEX documents_org_id_idx;
DROP INDEX documents_org_id_sha256_idx;
CREATE INDEX documents_org_id_idx ON documents (org_id, uploaded_at);
CREATE INDEX documents_org_id_sha256_idx ON documents (org_id, sha256, uploaded_at);

ALTER TABLE audit_events DROP COLUMN patient_id;

DROP TABLE patient_summaries;
DROP TABLE case_summaries;
DROP TABLE patients;
DROP TABLE cases;

CREATE VIEW document_owners AS
SELECT d.id        AS document_id,
       d.org_id,
       d.domain,
       d.folder_id
FROM documents d;
CREATE VIEW document_trace_runs AS
SELECT r.document_id,
       p.org_id,
       r.id                                                   AS run_id,
       r.graph_version,
       r.started_at,
       r.ended_at,
       r.end_state,
       r.models_used,
       r.error,
       r.code_version,
       r.code_dirty,
       r.schema_hash,
       r.db_schema_hash,
       (SELECT count(*) FROM pipeline_steps s WHERE s.run_id = r.id)
                                                              AS steps,
       (SELECT count(*) FROM pipeline_steps s
        WHERE s.run_id = r.id AND s.status = 'failed')        AS failed_steps
FROM pipeline_runs r
JOIN documents d ON d.id = r.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE d.deleted_at IS NULL;
CREATE VIEW document_trace_steps AS
SELECT r.document_id,
       p.org_id,
       s.run_id,
       s.id                                                   AS step_id,
       s.parent_step_id,
       s.seq,
       s.node,
       s.attempt,
       s.page,
       s.status,
       s.model,
       s.model_role,
       s.started_at,
       s.ended_at,
       (extract(epoch FROM (s.ended_at - s.started_at)) * 1000)::bigint
                                                              AS duration_ms,
       s.prompt_tokens,
       s.completion_tokens,
       (SELECT count(*) FROM pipeline_model_calls c
        WHERE c.step_id = s.id)                               AS model_calls,
       s.prompt_name,
       s.prompt_hash,
       s.input,
       s.output,
       s.findings,
       s.error,
       (s.node IN ('transcribe', 'classify', 'parse', 'repair')
        AND s.status <> 'running'
        AND s.output IS NOT NULL
        AND EXISTS (SELECT 1 FROM prompts pr WHERE pr.hash = s.prompt_hash)
        AND (s.node <> 'repair'
             OR (s.prompt_name NOT LIKE '%+tools'
                 AND s.input ? 'repairs' AND s.input ? 'system_prompt_hash')))
                                                              AS replayable
FROM pipeline_steps s
JOIN pipeline_runs r ON r.id = s.run_id
JOIN documents d ON d.id = r.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE d.deleted_at IS NULL;
CREATE VIEW org_pipeline_runs AS
SELECT org_id, run_id, graph_version, started_at, ended_at, end_state,
       models_used, error IS NOT NULL AS has_error, code_version, code_dirty,
       steps, failed_steps
FROM document_trace_runs;
CREATE VIEW org_pipeline_steps AS
SELECT t.org_id, t.run_id, t.step_id, t.parent_step_id, t.seq, t.node,
       t.attempt, t.page, t.status, t.model, t.model_role, t.started_at,
       t.ended_at, t.duration_ms, t.prompt_tokens, t.completion_tokens,
       t.model_calls, t.prompt_name,
       COALESCE((SELECT jsonb_agg(jsonb_build_object(
                     'validator', f ->> 'validator', 'severity', f ->> 'severity',
                     'item_id', f ->> 'item_id', 'field', f ->> 'field'))
                 FROM jsonb_array_elements(t.findings) f
                 WHERE f ->> 'severity' IN ('error', 'flag')), '[]'::jsonb)
                                                              AS failures,
       t.error IS NOT NULL                                    AS has_error,
       t.replayable
FROM document_trace_steps t;
CREATE VIEW review_signal_precision AS
WITH outcomes AS (
    SELECT p.org_id, s.signal, r.document_id, r.run_id, r.item_id,
           bool_or(r.action = 'correct') AS corrected
    FROM record_reviews r
    CROSS JOIN LATERAL unnest(r.signals) AS s (signal)
    JOIN documents d ON d.id = r.document_id
    JOIN document_owners p ON p.document_id = d.id
    WHERE NOT r.audit
    GROUP BY p.org_id, s.signal, r.document_id, r.run_id, r.item_id
)
SELECT org_id, signal,
       count(*)                           AS reviewed,
       count(*) FILTER (WHERE corrected)     AS corrected,
       count(*) FILTER (WHERE NOT corrected) AS confirmed
FROM outcomes
GROUP BY org_id, signal;
CREATE VIEW audit_sample_outcomes AS
SELECT p.org_id, s.document_id, s.run_id, s.sampled_at, s.completed_at,
       s.completed_at IS NOT NULL AS finished,
       EXISTS (SELECT 1 FROM record_reviews r
               WHERE r.document_id = s.document_id AND r.run_id = s.run_id AND r.audit
                 AND r.action = 'correct' AND r.reviewed_at >= s.sampled_at
                 AND (s.completed_at IS NULL OR r.reviewed_at <= s.completed_at)) AS escaped
FROM audit_samples s
JOIN documents d ON d.id = s.document_id
JOIN document_owners p ON p.document_id = d.id;
CREATE VIEW chat_conversation_owners AS
SELECT c.id                                              AS conversation_id,
       c.org_id,
       c.deleted_at                                      AS conversation_deleted_at,
       f.deleted_at                                      AS owner_deleted_at,
       COALESCE(c.folder_id, c.id)                       AS owner_id,
       CASE WHEN c.folder_id IS NOT NULL THEN 'folder'
            ELSE 'selection' END                         AS owner_kind
FROM chat_conversations c
LEFT JOIN folders f ON f.id = c.folder_id;
