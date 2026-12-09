-- Migration 0013: one trace across the API, the AI service and the jobs.
-- A job and a chat question keep the traceparent of the API request that
-- started them, and a run joins that trace as a child of the API's span, so
-- a trace can now hold more than one run: trace_id is no longer unique.
-- See docs/adr/0006-durable-traceable-runs.md.

ALTER TABLE jobs
    ADD COLUMN traceparent text CHECK (traceparent ~ '^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$');

ALTER TABLE chat_turns
    ADD COLUMN traceparent text CHECK (traceparent ~ '^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$');

ALTER TABLE pipeline_runs
    ADD COLUMN parent_span_id text CHECK (parent_span_id ~ '^[0-9a-f]{16}$');
ALTER TABLE pipeline_runs DROP CONSTRAINT pipeline_runs_trace_id_key;
CREATE INDEX pipeline_runs_trace_id_idx ON pipeline_runs (trace_id);
