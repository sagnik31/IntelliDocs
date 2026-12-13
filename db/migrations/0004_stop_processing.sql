-- Migration 0004: a document's processing can be stopped without deleting
-- it. A job, the document's insight and its run each gain the status
-- `stopped`, and a running job records when a person asked to stop it
-- (its worker ends it). See docs/adr/0006-durable-traceable-runs.md.

ALTER TABLE jobs DROP CONSTRAINT jobs_status_check;
ALTER TABLE jobs ADD CONSTRAINT jobs_status_check
    CHECK (status IN ('queued', 'running', 'done', 'failed', 'parked', 'stopped'));
ALTER TABLE jobs ADD COLUMN stop_requested_at timestamptz;

ALTER TABLE insights DROP CONSTRAINT insights_status_check;
ALTER TABLE insights ADD CONSTRAINT insights_status_check
    CHECK (status IN ('processing', 'checks_passed', 'verified',
                      'needs_review', 'failed', 'stopped'));

ALTER TABLE pipeline_runs DROP CONSTRAINT pipeline_runs_end_state_check;
ALTER TABLE pipeline_runs ADD CONSTRAINT pipeline_runs_end_state_check
    CHECK (end_state IN ('checks_passed', 'needs_review', 'failed', 'stopped'));
