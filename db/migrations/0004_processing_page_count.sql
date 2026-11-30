-- Migration 0004: document_processing_steps gains pages_in_file, the page
-- count the run's open step found, so the app can say "reading page 2 of
-- 5" while a document is processed. A count, never document content. See
-- docs/adr/0006-durable-traceable-runs.md.

CREATE OR REPLACE VIEW document_processing_steps AS
SELECT r.document_id,
       r.id                                                   AS run_id,
       r.graph_version,
       r.started_at                                           AS run_started_at,
       r.ended_at                                             AS run_ended_at,
       r.end_state,
       r.models_used,
       (SELECT count(*) FROM pipeline_runs o
        WHERE o.document_id = r.document_id)                  AS runs,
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
       (SELECT count(*) FROM pipeline_model_calls c
        WHERE c.step_id = s.id)                               AS model_calls,
       COALESCE((SELECT jsonb_agg(jsonb_build_object(
                     'validator', f ->> 'validator', 'severity', f ->> 'severity',
                     'item_id', f ->> 'item_id', 'field', f ->> 'field'))
                 FROM jsonb_array_elements(s.findings) f
                 WHERE f ->> 'severity' IN ('error', 'flag')), '[]'::jsonb)
                                                              AS failures,
       s.error,
       (SELECT (o.output ->> 'pages_in_file')::integer FROM pipeline_steps o
        WHERE o.run_id = r.id AND o.node = 'open' AND o.status = 'ok'
          AND jsonb_typeof(o.output -> 'pages_in_file') = 'number'
        ORDER BY o.seq DESC LIMIT 1)                          AS pages_in_file
FROM pipeline_runs r
JOIN pipeline_steps s ON s.run_id = r.id
WHERE r.id = (SELECT o.id FROM pipeline_runs o
              WHERE o.document_id = r.document_id
              ORDER BY o.started_at DESC, o.id DESC
              LIMIT 1);
