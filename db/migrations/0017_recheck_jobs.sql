-- Migration 0017: re-check jobs. A job either processes its document or
-- re-checks it without a model after something its checks depend on
-- changed (a correction, a filing change, a delete, a folder's details).
-- At most one open processing job per document, and one waiting re-check.

ALTER TABLE jobs
    ADD COLUMN kind text NOT NULL DEFAULT 'process' CONSTRAINT jobs_kind_check
        CHECK (kind IN ('process', 'recheck')),
    ADD COLUMN reason text CONSTRAINT jobs_reason_check
        CHECK (reason IN ('corrected', 'filed', 'deleted', 'details')),
    ADD CONSTRAINT jobs_reason_kind_check CHECK ((kind = 'recheck') = (reason IS NOT NULL));

DROP INDEX jobs_open_document_idx;
CREATE UNIQUE INDEX jobs_open_document_idx ON jobs (document_id)
    WHERE kind = 'process' AND status IN ('queued', 'running');
CREATE UNIQUE INDEX jobs_queued_recheck_idx ON jobs (document_id)
    WHERE kind = 'recheck' AND status = 'queued';
