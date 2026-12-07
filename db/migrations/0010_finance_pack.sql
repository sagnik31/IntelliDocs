-- Migration 0010: the invoice pack is renamed the finance pack. Its cases,
-- the records it built and the runs that read its documents name it
-- 'finance' where they named 'invoices'. A run's pack_version stays as it
-- was recorded: it is history. See docs/adr/0018-domain-packs.md.

ALTER TABLE cases DROP CONSTRAINT cases_domain_check;
UPDATE cases SET domain = 'finance' WHERE domain = 'invoices';
ALTER TABLE cases ADD CONSTRAINT cases_domain_check CHECK (domain IN ('finance'));

UPDATE document_records SET record = jsonb_set(record, '{domain}', '"finance"')
WHERE record ->> 'domain' = 'invoices';

UPDATE pipeline_runs SET pack = 'finance' WHERE pack = 'invoices';
