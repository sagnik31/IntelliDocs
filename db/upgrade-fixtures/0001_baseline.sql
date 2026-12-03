-- Upgrade fixture: an installed copy's database as it stood at migration
-- 0001 (the first desktop release), with synthetic data. The release's
-- self-test (medsum.exe --selftest --upgrade-from) and the Go migrate tests
-- load it into a database migrated to 0001 only, then upgrade it to the
-- current schema and check that 0001_baseline.json still holds. Every
-- migration after 0001 runs over it, so it needs no change when one is
-- added; a fixture for a later version is a new pair of files named after
-- that migration. Synthetic only: no real person, no real document.
-- See docs/adr/0014-desktop-release.md.

INSERT INTO organizations (id, name, created_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000001', 'This computer', '2026-11-29 09:00:00+00');

-- The desktop owner, as the launcher created it (an unusable password:
-- the owner signs in through launch tokens).
INSERT INTO staff_users (id, org_id, email, full_name, roles, status, password_hash,
                         password_changed_at, created_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000002', '0f1e0000-0000-4000-8000-000000000001',
     'owner@desktop.invalid', 'Owner', '{clinician,admin}', 'active',
     '$argon2id$v=19$m=65536,t=3,p=4$Zml4dHVyZS1zYWx0LTAwMQ$Zml4dHVyZS1oYXNoLW5vdC1hLXJlYWwtcGFzc3dvcmQ',
     '2026-11-29 09:00:00+00', '2026-11-29 09:00:00+00');

INSERT INTO patients (id, org_id, mrn, full_name, date_of_birth, age_years, sex, created_by, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000101', '0f1e0000-0000-4000-8000-000000000001',
     'FX-0001', 'Fixture Patient One', '1961-04-12', NULL, 'F',
     '0f1e0000-0000-4000-8000-000000000002', '2026-11-29 09:05:00+00', '2026-11-29 09:05:00+00'),
    ('0f1e0000-0000-4000-8000-000000000102', '0f1e0000-0000-4000-8000-000000000001',
     'FX-0002', 'Fixture Patient Two', NULL, 47, 'M',
     '0f1e0000-0000-4000-8000-000000000002', '2026-11-29 09:06:00+00', '2026-11-29 09:06:00+00');

-- Four documents: passed every check (with an open audit sample), flagged
-- for review, signed off, and one deleted, which must stay hidden.
INSERT INTO documents (id, patient_id, uploaded_by, original_name, content_type, storage_path,
                       uploaded_at, updated_at, sha256, deleted_at, deleted_by) VALUES
    ('0f1e0000-0000-4000-8000-000000000201', '0f1e0000-0000-4000-8000-000000000101',
     '0f1e0000-0000-4000-8000-000000000002', 'fixture-blood-count.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000201.pdf',
     '2026-11-29 09:10:00+00', '2026-11-29 09:20:00+00', repeat('a1', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000202', '0f1e0000-0000-4000-8000-000000000101',
     '0f1e0000-0000-4000-8000-000000000002', 'fixture-lipids.png', 'image/png',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000202.png',
     '2026-11-29 09:11:00+00', '2026-11-29 09:30:00+00', repeat('b2', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000203', '0f1e0000-0000-4000-8000-000000000102',
     '0f1e0000-0000-4000-8000-000000000002', 'fixture-discharge.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000203.pdf',
     '2026-11-29 09:12:00+00', '2026-11-29 09:40:00+00', repeat('c3', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000204', '0f1e0000-0000-4000-8000-000000000102',
     '0f1e0000-0000-4000-8000-000000000002', 'fixture-deleted.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000204.pdf',
     '2026-11-29 09:13:00+00', '2026-11-29 09:50:00+00', repeat('d4', 32),
     '2026-11-29 09:50:00+00', '0f1e0000-0000-4000-8000-000000000002');

INSERT INTO pipeline_runs (id, trace_id, document_id, graph_version, started_at, ended_at, end_state,
                           models_used, code_version) VALUES
    ('0f1e0000-0000-4000-8000-000000000301', '0f1e000000004000800000000000a301',
     '0f1e0000-0000-4000-8000-000000000201', 'fixture', '2026-11-29 09:10:05+00',
     '2026-11-29 09:20:00+00', 'checks_passed', '{qwen3.5:4b}', 'v2026.11.29'),
    ('0f1e0000-0000-4000-8000-000000000302', '0f1e000000004000800000000000a302',
     '0f1e0000-0000-4000-8000-000000000202', 'fixture', '2026-11-29 09:11:05+00',
     '2026-11-29 09:30:00+00', 'needs_review', '{qwen3.5:4b}', 'v2026.11.29'),
    ('0f1e0000-0000-4000-8000-000000000303', '0f1e000000004000800000000000a303',
     '0f1e0000-0000-4000-8000-000000000203', 'fixture', '2026-11-29 09:12:05+00',
     '2026-11-29 09:25:00+00', 'checks_passed', '{qwen3.5:4b}', 'v2026.11.29'),
    ('0f1e0000-0000-4000-8000-000000000304', '0f1e000000004000800000000000a304',
     '0f1e0000-0000-4000-8000-000000000204', 'fixture', '2026-11-29 09:13:05+00',
     '2026-11-29 09:15:00+00', 'failed', '{qwen3.5:4b}', 'v2026.11.29');

INSERT INTO pipeline_steps (id, run_id, seq, node, started_at, ended_at, status, page) VALUES
    ('0f1e0000-0000-4000-8000-000000000311', '0f1e0000-0000-4000-8000-000000000301', 1, 'transcribe',
     '2026-11-29 09:10:06+00', '2026-11-29 09:15:00+00', 'ok', 1),
    ('0f1e0000-0000-4000-8000-000000000312', '0f1e0000-0000-4000-8000-000000000301', 2, 'parse',
     '2026-11-29 09:15:01+00', '2026-11-29 09:20:00+00', 'ok', NULL);

INSERT INTO insights (id, document_id, status, html_insights, error_message, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000401', '0f1e0000-0000-4000-8000-000000000201', 'checks_passed',
     '<p>Fixture page one.</p>', NULL, '2026-11-29 09:10:00+00', '2026-11-29 09:20:00+00'),
    ('0f1e0000-0000-4000-8000-000000000402', '0f1e0000-0000-4000-8000-000000000202', 'needs_review',
     '<p>Fixture page two.</p>', NULL, '2026-11-29 09:11:00+00', '2026-11-29 09:30:00+00'),
    ('0f1e0000-0000-4000-8000-000000000403', '0f1e0000-0000-4000-8000-000000000203', 'verified',
     '<p>Fixture page three.</p>', NULL, '2026-11-29 09:12:00+00', '2026-11-29 09:40:00+00'),
    ('0f1e0000-0000-4000-8000-000000000404', '0f1e0000-0000-4000-8000-000000000204', 'failed',
     NULL, 'fixture failure', '2026-11-29 09:13:00+00', '2026-11-29 09:15:00+00');

INSERT INTO document_records (document_id, schema_version, record, run_id, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000201', 1,
     '{"schema_version": 1, "document": {"type": "lab_report", "derived": {"document_date": "2026-10-02"}}}',
     '0f1e0000-0000-4000-8000-000000000301', '2026-11-29 09:20:00+00', '2026-11-29 09:20:00+00'),
    ('0f1e0000-0000-4000-8000-000000000203', 1,
     '{"schema_version": 1, "document": {"type": "discharge_summary", "derived": {"document_date": "2026-09-14"}}}',
     '0f1e0000-0000-4000-8000-000000000303', '2026-11-29 09:25:00+00', '2026-11-29 09:40:00+00');

INSERT INTO record_reviews (id, document_id, run_id, item_id, field, action, reviewer_id, reviewed_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000501', '0f1e0000-0000-4000-8000-000000000203',
     '0f1e0000-0000-4000-8000-000000000303', 'obs-1', NULL, 'confirm',
     '0f1e0000-0000-4000-8000-000000000002', '2026-11-29 09:39:00+00');

INSERT INTO audit_samples (run_id, document_id, sampled_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000301', '0f1e0000-0000-4000-8000-000000000201', '2026-11-29 09:20:00+00');

INSERT INTO jobs (id, document_id, status, attempts, run_id, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000601', '0f1e0000-0000-4000-8000-000000000201', 'done', 1,
     '0f1e0000-0000-4000-8000-000000000301', '2026-11-29 09:10:00+00', '2026-11-29 09:20:00+00'),
    ('0f1e0000-0000-4000-8000-000000000602', '0f1e0000-0000-4000-8000-000000000202', 'done', 1,
     '0f1e0000-0000-4000-8000-000000000302', '2026-11-29 09:11:00+00', '2026-11-29 09:30:00+00'),
    ('0f1e0000-0000-4000-8000-000000000603', '0f1e0000-0000-4000-8000-000000000203', 'done', 1,
     '0f1e0000-0000-4000-8000-000000000303', '2026-11-29 09:12:00+00', '2026-11-29 09:25:00+00'),
    ('0f1e0000-0000-4000-8000-000000000604', '0f1e0000-0000-4000-8000-000000000204', 'failed', 1,
     '0f1e0000-0000-4000-8000-000000000304', '2026-11-29 09:13:00+00', '2026-11-29 09:15:00+00');

INSERT INTO patient_summaries (patient_id, html, status, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000101', '<p>Fixture summary.</p>', 'completed', '2026-11-29 09:45:00+00');

INSERT INTO audit_events (at, org_id, actor_id, action, target_type, target_id, patient_id, outcome, details) VALUES
    ('2026-11-29 09:05:00+00', '0f1e0000-0000-4000-8000-000000000001', '0f1e0000-0000-4000-8000-000000000002',
     'patient_created', 'patient', '0f1e0000-0000-4000-8000-000000000101',
     '0f1e0000-0000-4000-8000-000000000101', 'success', '{"fields": ["mrn", "full_name"]}');
