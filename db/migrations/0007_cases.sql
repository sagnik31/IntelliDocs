-- Migration 0007: cases of the domain packs other than the medical one.
-- A case is what a pack's documents are uploaded to: a folder of invoices
-- for the invoice pack. A patient stays the medical pack's case, in its
-- own table; a document belongs to exactly one patient or one case, and
-- its case's domain chooses the pack that reads it. Deleting a case is
-- soft, as deleting a patient is. Every view that scoped a document to an
-- organisation through its patient now does so through document_owners,
-- and a run records the pack that read its document.
-- See docs/adr/0018-domain-packs.md.

CREATE TABLE cases (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id      uuid NOT NULL REFERENCES organizations (id),
    domain      text NOT NULL CHECK (domain IN ('invoices')),
    name        text NOT NULL CHECK (name <> '' AND name = btrim(name) AND length(name) <= 200),
    created_by  uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    deleted_at  timestamptz,
    deleted_by  uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    CHECK (deleted_by IS NULL OR deleted_at IS NOT NULL)
);
CREATE INDEX cases_org_id_idx ON cases (org_id, domain, created_at);

ALTER TABLE documents
    ALTER COLUMN patient_id DROP NOT NULL,
    ADD COLUMN case_id uuid REFERENCES cases (id) ON DELETE CASCADE,
    ADD CONSTRAINT documents_one_owner CHECK (num_nonnulls(patient_id, case_id) = 1);
CREATE INDEX documents_case_id_idx ON documents (case_id, uploaded_at);
CREATE INDEX documents_case_id_sha256_idx ON documents (case_id, sha256, uploaded_at);

-- Who a document belongs to, for every query that scopes a document to an
-- organisation: its patient's or its case's organisation, whether that
-- owner was deleted, and the domain pack that reads it (a patient's is
-- the medical pack). Queries join it where they joined patients.
CREATE VIEW document_owners AS
SELECT d.id                                 AS document_id,
       COALESCE(p.org_id, c.org_id)         AS org_id,
       COALESCE(p.deleted_at, c.deleted_at) AS deleted_at,
       d.patient_id,
       d.case_id,
       COALESCE(c.domain, 'medical')        AS domain
FROM documents d
LEFT JOIN patients p ON p.id = d.patient_id
LEFT JOIN cases c ON c.id = d.case_id;

ALTER TABLE pipeline_runs
    ADD COLUMN pack text NOT NULL DEFAULT 'medical',
    ADD COLUMN pack_version text;

CREATE OR REPLACE VIEW document_trace_runs AS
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

CREATE OR REPLACE VIEW document_trace_steps AS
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

CREATE OR REPLACE VIEW review_signal_precision AS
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

CREATE OR REPLACE VIEW audit_sample_outcomes AS
SELECT p.org_id, s.document_id, s.run_id, s.sampled_at, s.completed_at,
       s.completed_at IS NOT NULL AS finished,
       EXISTS (SELECT 1 FROM record_reviews r
               WHERE r.document_id = s.document_id AND r.run_id = s.run_id AND r.audit
                 AND r.action = 'correct' AND r.reviewed_at >= s.sampled_at
                 AND (s.completed_at IS NULL OR r.reviewed_at <= s.completed_at)) AS escaped
FROM audit_samples s
JOIN documents d ON d.id = s.document_id
JOIN document_owners p ON p.document_id = d.id;
