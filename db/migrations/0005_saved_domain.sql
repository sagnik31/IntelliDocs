-- Restore the domain of records left behind by interrupted switches.
-- The requested domain remains in the route decision for the next attempt.
UPDATE documents d
SET domain = NULLIF(COALESCE(r.record->>'domain', 'medical'), 'undecided')
FROM document_records r
WHERE r.document_id = d.id
  AND d.domain IS DISTINCT FROM NULLIF(COALESCE(r.record->>'domain', 'medical'), 'undecided');
