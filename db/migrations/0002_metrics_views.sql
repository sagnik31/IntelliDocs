-- Migration 0002: the metrics views (metrics_jobs, metrics_steps,
-- metrics_model_calls, metrics_runs, metrics_decisions, metrics_rechecks)
-- the API's metrics page counts from. New views only; no table changes.
-- See docs/adr/0006-durable-traceable-runs.md.

-- -------------------------------------------------------------------
-- Metrics: what the metrics page counts, one row per job, step, model
-- call, run, decision and re-check, each with its organisation and its
-- time. The API filters by organisation and window and takes the counts
-- and percentiles in its own query. Ids, statuses, names of nodes, models
-- and signals, timings and token counts only: no view reads a record, a
-- value or a name. Work done for a document deleted since still counts.
-- The API reads these views and none of the tables under them.
-- See docs/adr/0006-durable-traceable-runs.md.
-- -------------------------------------------------------------------
CREATE VIEW metrics_jobs AS
SELECT d.org_id, j.id AS job_id, j.kind, j.status, j.attempts, j.created_at, j.updated_at
FROM jobs j
JOIN documents d ON d.id = j.document_id;

CREATE VIEW metrics_steps AS
SELECT d.org_id, s.node, s.status, s.started_at, s.ended_at,
       extract(epoch FROM (s.ended_at - s.started_at)) * 1000 AS duration_ms
FROM pipeline_steps s
JOIN pipeline_runs r ON r.id = s.run_id
JOIN documents d ON d.id = r.document_id
WHERE s.ended_at IS NOT NULL;

-- source: run (reading, parsing, routing a document) or chat.
CREATE VIEW metrics_model_calls AS
SELECT d.org_id, 'run' AS source, c.model, c.role, c.status, c.ended_at,
       c.wall_ms, c.input_tokens, c.output_tokens
FROM pipeline_model_calls c
JOIN pipeline_runs r ON r.id = c.run_id
JOIN documents d ON d.id = r.document_id
UNION ALL
SELECT v.org_id, 'chat', c.model, c.role, c.status, c.ended_at,
       c.wall_ms, c.input_tokens, c.output_tokens
FROM chat_model_calls c
JOIN chat_turns t ON t.id = c.turn_id
JOIN chat_conversations v ON v.id = t.conversation_id;

-- Each finished run, its document's domain (undecided when none is chosen)
-- and the ids of the signals its finish step raised that send a document
-- to review: LC- and a number. The others only inform.
CREATE VIEW metrics_runs AS
SELECT d.org_id, r.document_id, r.id AS run_id, r.started_at, r.ended_at, r.end_state,
       COALESCE(d.domain, 'undecided') AS domain,
       ARRAY(SELECT DISTINCT h ->> 'signal'
             FROM pipeline_steps s
             CROSS JOIN LATERAL jsonb_array_elements(
                 CASE WHEN jsonb_typeof(s.output -> 'signals') = 'array'
                      THEN s.output -> 'signals' ELSE '[]'::jsonb END) h
             WHERE s.run_id = r.id AND s.node = 'finish' AND s.status = 'ok'
               AND h ->> 'signal' ~ '^LC-[0-9]+$'
             ORDER BY 1) AS signals
FROM pipeline_runs r
JOIN documents d ON d.id = r.document_id
WHERE r.ended_at IS NOT NULL;

-- Each decision, with the one it supersedes: what it was and who made it.
CREATE VIEW metrics_decisions AS
SELECT d.org_id, x.document_id, x.id AS decision_id, x.kind, x.outcome, x.decided_by,
       x.evidence ->> 'source' AS source, x.created_at,
       p.outcome AS previous_outcome, p.decided_by AS previous_decided_by
FROM decisions x
JOIN documents d ON d.id = x.document_id
LEFT JOIN decisions p ON p.id = x.supersedes;

-- Each re-check job and how many documents' status it changed, from the
-- audit rows it wrote.
CREATE VIEW metrics_rechecks AS
SELECT d.org_id, j.id AS job_id, j.reason, j.status, j.updated_at,
       (SELECT count(*) FROM audit_events a
        WHERE a.org_id = d.org_id AND a.action = 'document_rechecked'
          AND a.at >= j.created_at AND a.details ->> 'job_id' = j.id::text
          AND a.details ->> 'status_from' IS DISTINCT FROM a.details ->> 'status_to')
                                                              AS status_changes
FROM jobs j
JOIN documents d ON d.id = j.document_id
WHERE j.kind = 'recheck';
