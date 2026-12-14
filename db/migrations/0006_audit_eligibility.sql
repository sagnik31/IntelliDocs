-- Preserve unsupported draws without claiming a reviewer finished them.
ALTER TABLE audit_samples ADD COLUMN ineligible_reason text;
ALTER TABLE audit_samples ADD CONSTRAINT audit_samples_eligibility
    CHECK (ineligible_reason IS NULL OR
        (ineligible_reason = 'pages_only' AND completed_at IS NULL));

UPDATE audit_samples a SET ineligible_reason = 'pages_only'
FROM pipeline_runs p
WHERE a.run_id = p.id AND a.completed_at IS NULL
  AND (p.pack IN ('other', 'undecided') OR EXISTS (
      SELECT 1 FROM document_records r WHERE r.run_id = a.run_id
      AND r.document_id = a.document_id AND r.record->>'domain' IN ('other', 'undecided')));

DROP INDEX audit_samples_open_idx;
CREATE INDEX audit_samples_open_idx ON audit_samples (document_id) WHERE completed_at IS NULL AND ineligible_reason IS NULL;

CREATE OR REPLACE VIEW audit_sample_outcomes AS
SELECT p.org_id, s.document_id, s.run_id, s.sampled_at, s.completed_at,
       s.completed_at IS NOT NULL AS finished,
       EXISTS (SELECT 1 FROM record_reviews r
               WHERE r.document_id = s.document_id AND r.run_id = s.run_id AND r.audit
                 AND r.action = 'correct' AND r.reviewed_at >= s.sampled_at
                 AND (s.completed_at IS NULL OR r.reviewed_at <= s.completed_at)) AS escaped
FROM audit_samples s
JOIN documents d ON d.id = s.document_id
JOIN document_owners p ON p.document_id = d.id
WHERE s.ineligible_reason IS NULL;
