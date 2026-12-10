-- Migration 0003: traces in the app. A table for the spans no row holds
-- (trace_spans), a view deriving the others from the rows there are
-- (trace_row_spans), when a job was first claimed, and the trace ids the
-- app links from a run and a summary. Jobs claimed before this have no
-- claim time, so their traces show no wait.
-- See docs/adr/0006-durable-traceable-runs.md.

ALTER TABLE jobs ADD COLUMN claimed_at timestamptz;
ALTER TABLE folder_summaries ADD COLUMN trace_id text
    CONSTRAINT folder_summaries_trace_id_check CHECK (trace_id ~ '^[0-9a-f]{32}$');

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
        WHERE s.run_id = r.id AND s.status = 'failed')        AS failed_steps,
       r.trace_id
FROM pipeline_runs r
JOIN documents d ON d.id = r.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE d.deleted_at IS NULL;

CREATE OR REPLACE VIEW org_pipeline_runs AS
SELECT org_id, run_id, graph_version, started_at, ended_at, end_state,
       models_used, error IS NOT NULL AS has_error, code_version, code_dirty,
       steps, failed_steps, trace_id
FROM document_trace_runs;

-- -------------------------------------------------------------------
-- Traces in the app. trace_spans holds the spans no other row does: the
-- API's requests and its calls to the AI service, and the AI service's
-- summary builds (with their model calls) and re-checks. trace_row_spans
-- derives the rest from the rows that already exist: a job's wait in the
-- queue, a run, its steps and model calls, a chat question and its model
-- calls. Together they are a trace.
--
-- attributes has only keys from the exporters' lists (ids, routes, models,
-- statuses, counts): never a value, a name, a prompt or a reply. The API
-- deletes spans older than INTELLIDOCS_TRACE_RETENTION_DAYS.
-- See docs/adr/0006-durable-traceable-runs.md.
-- -------------------------------------------------------------------
CREATE TABLE trace_spans (
    trace_id       text NOT NULL CONSTRAINT trace_spans_trace_id_check CHECK (trace_id ~ '^[0-9a-f]{32}$'),
    span_id        text NOT NULL CONSTRAINT trace_spans_span_id_check CHECK (span_id ~ '^[0-9a-f]{16}$'),
    parent_span_id text CONSTRAINT trace_spans_parent_check CHECK (parent_span_id ~ '^[0-9a-f]{16}$'),
    org_id         uuid NOT NULL REFERENCES organizations (id),
    service        text NOT NULL CONSTRAINT trace_spans_service_check CHECK (service IN ('api', 'ai')),
    name           text NOT NULL,
    kind           text NOT NULL CONSTRAINT trace_spans_kind_check CHECK (kind IN ('server', 'client', 'internal')),
    started_at     timestamptz NOT NULL,
    ended_at       timestamptz NOT NULL,
    status         text NOT NULL CONSTRAINT trace_spans_status_check CHECK (status IN ('ok', 'failed')),
    attributes     jsonb NOT NULL DEFAULT '{}'
                   CONSTRAINT trace_spans_attributes_check CHECK (jsonb_typeof(attributes) = 'object'),
    PRIMARY KEY (trace_id, span_id)
);
CREATE INDEX trace_spans_org_started_idx ON trace_spans (org_id, started_at);
CREATE INDEX trace_spans_started_idx ON trace_spans (started_at);

-- A row's span id: the first 16 hex characters of the SHA-256 of its uuid
-- (with a prefix where a row has two spans), as the AI service's exporter
-- derives it (observability/tracecontext.py). One fixture tests both.
CREATE FUNCTION trace_span_id(key text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT AS
$$ SELECT left(encode(sha256(convert_to(key, 'UTF8')), 'hex'), 16) $$;

-- The trace of work a request started: its traceparent's, or one derived
-- from the row's id when no request started it.
CREATE FUNCTION trace_id_of(traceparent text, key text) RETURNS text
LANGUAGE sql IMMUTABLE AS
$$ SELECT COALESCE(substr(traceparent, 4, 32),
                   left(encode(sha256(convert_to('trace:' || key, 'UTF8')), 'hex'), 32)) $$;

-- ended_at is null and status is running for work still going on. Nothing
-- of a deleted document or conversation, as on the runs page.
CREATE VIEW trace_row_spans AS
SELECT d.org_id, trace_id_of(j.traceparent, j.id::text) AS trace_id,
       trace_span_id('wait:' || j.id) AS span_id, substr(j.traceparent, 37, 16) AS parent_span_id,
       'ai' AS service, 'queue wait' AS name, 'internal' AS kind,
       j.created_at AS started_at, j.claimed_at AS ended_at,
       CASE WHEN j.claimed_at IS NULL THEN 'running' ELSE 'ok' END AS status,
       jsonb_strip_nulls(jsonb_build_object(
           'intellidocs.job_id', j.id, 'intellidocs.document_id', j.document_id,
           'intellidocs.reason', j.reason)) AS attributes
FROM jobs j
JOIN documents d ON d.id = j.document_id
WHERE d.deleted_at IS NULL AND j.traceparent IS NOT NULL
  AND (j.claimed_at IS NOT NULL OR j.status = 'queued')
UNION ALL
SELECT d.org_id, r.trace_id, trace_span_id(r.id::text), r.parent_span_id,
       'ai', 'pipeline run', 'internal', r.started_at, r.ended_at,
       CASE WHEN r.ended_at IS NULL THEN 'running' WHEN r.end_state = 'failed' THEN 'failed' ELSE 'ok' END,
       jsonb_strip_nulls(jsonb_build_object(
           'intellidocs.run_id', r.id, 'intellidocs.document_id', r.document_id,
           'intellidocs.pack', r.pack, 'intellidocs.pack_version', r.pack_version,
           'intellidocs.graph_version', r.graph_version, 'intellidocs.end_state', r.end_state))
FROM pipeline_runs r
JOIN documents d ON d.id = r.document_id
WHERE d.deleted_at IS NULL
UNION ALL
SELECT d.org_id, r.trace_id, trace_span_id(s.id::text),
       trace_span_id(COALESCE(s.parent_step_id, s.run_id)::text),
       'ai', s.node, 'internal', s.started_at, s.ended_at,
       CASE WHEN s.status = 'failed' THEN 'failed' WHEN s.ended_at IS NULL THEN 'running' ELSE 'ok' END,
       jsonb_strip_nulls(jsonb_build_object(
           'intellidocs.run_id', s.run_id, 'intellidocs.node', s.node,
           'intellidocs.status', s.status, 'intellidocs.attempt', s.attempt,
           'intellidocs.page', s.page))
FROM pipeline_steps s
JOIN pipeline_runs r ON r.id = s.run_id
JOIN documents d ON d.id = r.document_id
WHERE d.deleted_at IS NULL
UNION ALL
SELECT d.org_id, r.trace_id, trace_span_id(c.id::text), trace_span_id(c.step_id::text),
       'ai', CASE c.role WHEN 'router' THEN 'embeddings ' ELSE 'chat ' END || c.model, 'client', c.started_at, c.ended_at,
       CASE WHEN c.status = 'failed' THEN 'failed' ELSE 'ok' END,
       jsonb_strip_nulls(jsonb_build_object(
           'intellidocs.run_id', c.run_id,
           'gen_ai.operation.name', CASE c.role WHEN 'router' THEN 'embeddings' ELSE 'chat' END,
           'gen_ai.provider.name', c.provider,
           'gen_ai.request.model', c.model, 'gen_ai.usage.input_tokens', c.input_tokens,
           'gen_ai.usage.output_tokens', c.output_tokens, 'intellidocs.model_role', c.role,
           'intellidocs.capped', c.status = 'capped', 'intellidocs.status', c.status))
FROM pipeline_model_calls c
JOIN pipeline_runs r ON r.id = c.run_id
JOIN documents d ON d.id = r.document_id
WHERE d.deleted_at IS NULL
UNION ALL
SELECT v.org_id, trace_id_of(t.traceparent, t.id::text), trace_span_id(t.id::text),
       substr(t.traceparent, 37, 16),
       'ai', 'chat question', 'internal', t.started_at, t.ended_at,
       CASE WHEN t.ended_at IS NULL THEN 'running' WHEN t.status = 'failed' THEN 'failed' ELSE 'ok' END,
       jsonb_build_object('intellidocs.turn_id', t.id, 'intellidocs.status', t.status)
FROM chat_turns t
JOIN chat_conversations v ON v.id = t.conversation_id
WHERE v.deleted_at IS NULL AND t.started_at IS NOT NULL
UNION ALL
SELECT v.org_id, trace_id_of(t.traceparent, t.id::text), trace_span_id(c.id::text),
       trace_span_id(t.id::text),
       'ai', 'chat ' || c.model, 'client', c.started_at, c.ended_at,
       CASE WHEN c.status = 'failed' THEN 'failed' ELSE 'ok' END,
       jsonb_strip_nulls(jsonb_build_object(
           'gen_ai.operation.name', 'chat', 'gen_ai.provider.name', c.provider,
           'gen_ai.request.model', c.model, 'gen_ai.usage.input_tokens', c.input_tokens,
           'gen_ai.usage.output_tokens', c.output_tokens, 'intellidocs.model_role', c.role,
           'intellidocs.capped', c.status = 'capped', 'intellidocs.status', c.status))
FROM chat_model_calls c
JOIN chat_turns t ON t.id = c.turn_id
JOIN chat_conversations v ON v.id = t.conversation_id
WHERE v.deleted_at IS NULL;
