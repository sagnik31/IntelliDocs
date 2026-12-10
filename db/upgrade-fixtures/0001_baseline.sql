-- Upgrade fixture: an installed copy's database as it stands at migration
-- 0001 (the baseline of IntelliDocs' fresh start), with synthetic data. The
-- release's self-test (intellidocs.exe --selftest --upgrade-from) and the Go
-- migrate tests load it into a database migrated to 0001, upgrade it to the
-- current schema (nothing to apply until a migration after 0001 ships) and
-- check that 0001_baseline.json still holds: the folders the API lists and
-- the live documents with their status. Every later migration runs over
-- it, so it needs no change when one is added; a fixture for a later
-- version is a new pair of files named after that migration. Synthetic
-- only: no real person, no real document. See docs/adr/0014-desktop-release.md.

INSERT INTO organizations (id, name, created_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000001', 'This computer', '2026-12-10 09:00:00+00');

-- The desktop owner, as the launcher created it (an unusable password:
-- the owner signs in through launch tokens).
INSERT INTO staff_users (id, org_id, email, full_name, roles, status, password_hash,
                         password_changed_at, created_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000002', '0f1e0000-0000-4000-8000-000000000001',
     'owner@desktop.invalid', 'Owner', '{clinician,admin}', 'active',
     '$argon2id$v=19$m=65536,t=3,p=4$Zml4dHVyZS1zYWx0LTAwMQ$Zml4dHVyZS1oYXNoLW5vdC1hLXJlYWwtcGFzc3dvcmQ',
     '2026-12-10 09:00:00+00', '2026-12-10 09:00:00+00');

-- A folder of each kind: two patients' and a vendor's (entity), a custom
-- folder, and both system folders (Other documents holds one document;
-- Unassigned holds one too). A deleted custom folder must stay hidden.
INSERT INTO folders (id, org_id, kind, domain, system_key, name, mrn, date_of_birth, age_years, sex,
                     gstin, created_by, created_at, updated_at, deleted_at, deleted_by) VALUES
    ('0f1e0000-0000-4000-8000-000000000101', '0f1e0000-0000-4000-8000-000000000001', 'entity', 'medical', NULL, 'Fixture Patient One', 'FX-0001', '1961-04-12', NULL, 'F',
     NULL, '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:05:00+00', '2026-12-10 09:05:00+00', NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000102', '0f1e0000-0000-4000-8000-000000000001', 'entity', 'medical', NULL, 'Fixture Patient Two', NULL, NULL, 47, 'M',
     NULL, '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:06:00+00', '2026-12-10 09:06:00+00', NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000103', '0f1e0000-0000-4000-8000-000000000001', 'entity', 'finance', NULL, 'Fixture Supplies Pvt Ltd', NULL, NULL, NULL, NULL,
     '27AAAAA0000A1Z5', '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:07:00+00', '2026-12-10 09:07:00+00', NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000104', '0f1e0000-0000-4000-8000-000000000001', 'custom', NULL, NULL, 'Fixture follow-up', NULL, NULL, NULL, NULL,
     NULL, '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:08:00+00', '2026-12-10 09:08:00+00', NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000105', '0f1e0000-0000-4000-8000-000000000001', 'system', NULL, 'unassigned', 'Unassigned', NULL, NULL, NULL, NULL,
     NULL, NULL, '2026-12-10 09:00:00+00', '2026-12-10 09:00:00+00', NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000106', '0f1e0000-0000-4000-8000-000000000001', 'system', NULL, 'other', 'Other documents', NULL, NULL, NULL, NULL,
     NULL, NULL, '2026-12-10 09:00:00+00', '2026-12-10 09:00:00+00', NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000107', '0f1e0000-0000-4000-8000-000000000001', 'custom', NULL, NULL, 'Fixture deleted folder', NULL, NULL, NULL, NULL,
     NULL, '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:09:00+00', '2026-12-10 09:51:00+00', '2026-12-10 09:51:00+00', '0f1e0000-0000-4000-8000-000000000002');

INSERT INTO folder_names (folder_id, org_id, domain, key, name, added_by, added_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000101', '0f1e0000-0000-4000-8000-000000000001', 'medical', 'fixture patient one', 'Fixture Patient One', '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:05:00+00'),
    ('0f1e0000-0000-4000-8000-000000000102', '0f1e0000-0000-4000-8000-000000000001', 'medical', 'fixture patient two', 'Fixture Patient Two', '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:06:00+00'),
    ('0f1e0000-0000-4000-8000-000000000103', '0f1e0000-0000-4000-8000-000000000001', 'finance', 'fixture supplies', 'Fixture Supplies Pvt Ltd', NULL, '2026-12-10 09:07:00+00');

-- Eight documents: a lab report that passed every check (with an open
-- audit sample), one flagged for review, a signed-off discharge summary, a
-- deleted one (hidden), an invoice, a letter of the other domain, one
-- that failed in Unassigned, and one not yet started (no domain yet).
INSERT INTO documents (id, org_id, domain, folder_id, hint_folder_id, placed, uploaded_by, original_name,
                       content_type, storage_path, uploaded_at, updated_at, sha256, deleted_at, deleted_by) VALUES
    ('0f1e0000-0000-4000-8000-000000000201', '0f1e0000-0000-4000-8000-000000000001', 'medical', '0f1e0000-0000-4000-8000-000000000101', NULL, false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-blood-count.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000201.pdf',
     '2026-12-10 09:10:00+00', '2026-12-10 09:20:00+00', repeat('a1', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000202', '0f1e0000-0000-4000-8000-000000000001', 'medical', '0f1e0000-0000-4000-8000-000000000101', NULL, false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-lipids.png', 'image/png',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000202.png',
     '2026-12-10 09:11:00+00', '2026-12-10 09:30:00+00', repeat('b2', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000203', '0f1e0000-0000-4000-8000-000000000001', 'medical', '0f1e0000-0000-4000-8000-000000000102', '0f1e0000-0000-4000-8000-000000000102', false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-discharge.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000203.pdf',
     '2026-12-10 09:12:00+00', '2026-12-10 09:40:00+00', repeat('c3', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000204', '0f1e0000-0000-4000-8000-000000000001', 'medical', '0f1e0000-0000-4000-8000-000000000102', NULL, false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-deleted.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000204.pdf',
     '2026-12-10 09:13:00+00', '2026-12-10 09:50:00+00', repeat('d4', 32),
     '2026-12-10 09:50:00+00', '0f1e0000-0000-4000-8000-000000000002'),
    ('0f1e0000-0000-4000-8000-000000000205', '0f1e0000-0000-4000-8000-000000000001', 'finance', '0f1e0000-0000-4000-8000-000000000103', NULL, false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-invoice.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000205.pdf',
     '2026-12-10 09:14:00+00', '2026-12-10 09:24:00+00', repeat('e5', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000206', '0f1e0000-0000-4000-8000-000000000001', 'other', '0f1e0000-0000-4000-8000-000000000106', NULL, false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-letter.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000206.pdf',
     '2026-12-10 09:15:00+00', '2026-12-10 09:18:00+00', repeat('f6', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000207', '0f1e0000-0000-4000-8000-000000000001', 'medical', '0f1e0000-0000-4000-8000-000000000105', NULL, false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-unreadable.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000207.pdf',
     '2026-12-10 09:16:00+00', '2026-12-10 09:19:00+00', repeat('a7', 32), NULL, NULL),
    ('0f1e0000-0000-4000-8000-000000000208', '0f1e0000-0000-4000-8000-000000000001', NULL, NULL, NULL, false, '0f1e0000-0000-4000-8000-000000000002', 'fixture-new.pdf', 'application/pdf',
     'C:\fixture\uploads\0f1e0000-0000-4000-8000-000000000208.pdf',
     '2026-12-10 09:55:00+00', '2026-12-10 09:55:00+00', repeat('b8', 32), NULL, NULL);

INSERT INTO folder_documents (folder_id, document_id, added_by, added_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000104', '0f1e0000-0000-4000-8000-000000000201', '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:45:00+00'),
    ('0f1e0000-0000-4000-8000-000000000104', '0f1e0000-0000-4000-8000-000000000205', '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:45:00+00'),
    ('0f1e0000-0000-4000-8000-000000000107', '0f1e0000-0000-4000-8000-000000000202', '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:46:00+00');

INSERT INTO pipeline_runs (id, trace_id, document_id, graph_version, started_at, ended_at, end_state,
                           models_used, code_version) VALUES
    ('0f1e0000-0000-4000-8000-000000000301', '0f1e000000004000800000000000a301', '0f1e0000-0000-4000-8000-000000000201', 'fixture',
     '2026-12-10 09:10:05+00', '2026-12-10 09:20:00+00', 'checks_passed', '{qwen3.5:4b}', 'v2026.12.10'),
    ('0f1e0000-0000-4000-8000-000000000302', '0f1e000000004000800000000000a302', '0f1e0000-0000-4000-8000-000000000202', 'fixture',
     '2026-12-10 09:11:05+00', '2026-12-10 09:30:00+00', 'needs_review', '{qwen3.5:4b}', 'v2026.12.10'),
    ('0f1e0000-0000-4000-8000-000000000303', '0f1e000000004000800000000000a303', '0f1e0000-0000-4000-8000-000000000203', 'fixture',
     '2026-12-10 09:12:05+00', '2026-12-10 09:25:00+00', 'checks_passed', '{qwen3.5:4b}', 'v2026.12.10'),
    ('0f1e0000-0000-4000-8000-000000000304', '0f1e000000004000800000000000a304', '0f1e0000-0000-4000-8000-000000000204', 'fixture',
     '2026-12-10 09:13:05+00', '2026-12-10 09:15:00+00', 'failed', '{qwen3.5:4b}', 'v2026.12.10'),
    ('0f1e0000-0000-4000-8000-000000000305', '0f1e000000004000800000000000a305', '0f1e0000-0000-4000-8000-000000000205', 'fixture',
     '2026-12-10 09:14:05+00', '2026-12-10 09:24:00+00', 'checks_passed', '{qwen3.5:4b}', 'v2026.12.10'),
    ('0f1e0000-0000-4000-8000-000000000306', '0f1e000000004000800000000000a306', '0f1e0000-0000-4000-8000-000000000206', 'fixture',
     '2026-12-10 09:15:05+00', '2026-12-10 09:18:00+00', 'checks_passed', '{qwen3.5:4b}', 'v2026.12.10'),
    ('0f1e0000-0000-4000-8000-000000000307', '0f1e000000004000800000000000a307', '0f1e0000-0000-4000-8000-000000000207', 'fixture',
     '2026-12-10 09:16:05+00', '2026-12-10 09:19:00+00', 'failed', '{qwen3.5:4b}', 'v2026.12.10');

INSERT INTO pipeline_steps (id, run_id, seq, node, started_at, ended_at, status, page) VALUES
    ('0f1e0000-0000-4000-8000-000000000311', '0f1e0000-0000-4000-8000-000000000301', 1, 'transcribe', '2026-12-10 09:10:06+00', '2026-12-10 09:15:00+00', 'ok', 1),
    ('0f1e0000-0000-4000-8000-000000000312', '0f1e0000-0000-4000-8000-000000000301', 2, 'parse', '2026-12-10 09:15:01+00', '2026-12-10 09:20:00+00', 'ok', NULL),
    ('0f1e0000-0000-4000-8000-000000000313', '0f1e0000-0000-4000-8000-000000000305', 1, 'route', '2026-12-10 09:14:06+00', '2026-12-10 09:14:07+00', 'ok', NULL),
    ('0f1e0000-0000-4000-8000-000000000314', '0f1e0000-0000-4000-8000-000000000305', 2, 'file', '2026-12-10 09:23:00+00', '2026-12-10 09:23:01+00', 'ok', NULL);

-- The invoice's decision trail: routed by a rule, filed into its vendor's
-- folder by the name printed on it. Evidence holds rule names and hashes,
-- never a value.
INSERT INTO decisions (id, document_id, kind, outcome, target_id, decided_by, evidence, run_id, step_id,
                       actor_id, supersedes, created_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000321', '0f1e0000-0000-4000-8000-000000000205', 'route', 'finance', NULL, 'rule', '{"rules": ["gstin_printed"]}',
     '0f1e0000-0000-4000-8000-000000000305', '0f1e0000-0000-4000-8000-000000000313', NULL, NULL, '2026-12-10 09:14:07+00'),
    ('0f1e0000-0000-4000-8000-000000000322', '0f1e0000-0000-4000-8000-000000000205', 'file', 'folder', '0f1e0000-0000-4000-8000-000000000103', 'rule', '{"score": 1.0}',
     '0f1e0000-0000-4000-8000-000000000305', '0f1e0000-0000-4000-8000-000000000314', NULL, NULL, '2026-12-10 09:23:01+00');

INSERT INTO insights (id, document_id, status, html_insights, error_message, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000401', '0f1e0000-0000-4000-8000-000000000201', 'checks_passed', '<p>Fixture page one.</p>', NULL, '2026-12-10 09:10:00+00', '2026-12-10 09:20:00+00'),
    ('0f1e0000-0000-4000-8000-000000000402', '0f1e0000-0000-4000-8000-000000000202', 'needs_review', '<p>Fixture page two.</p>', NULL, '2026-12-10 09:11:00+00', '2026-12-10 09:30:00+00'),
    ('0f1e0000-0000-4000-8000-000000000403', '0f1e0000-0000-4000-8000-000000000203', 'verified', '<p>Fixture page three.</p>', NULL, '2026-12-10 09:12:00+00', '2026-12-10 09:40:00+00'),
    ('0f1e0000-0000-4000-8000-000000000404', '0f1e0000-0000-4000-8000-000000000204', 'failed', NULL, 'fixture failure', '2026-12-10 09:13:00+00', '2026-12-10 09:15:00+00'),
    ('0f1e0000-0000-4000-8000-000000000405', '0f1e0000-0000-4000-8000-000000000205', 'checks_passed', '<p>Fixture invoice.</p>', NULL, '2026-12-10 09:14:00+00', '2026-12-10 09:24:00+00'),
    ('0f1e0000-0000-4000-8000-000000000406', '0f1e0000-0000-4000-8000-000000000206', 'checks_passed', '<p>Fixture letter.</p>', NULL, '2026-12-10 09:15:00+00', '2026-12-10 09:18:00+00'),
    ('0f1e0000-0000-4000-8000-000000000407', '0f1e0000-0000-4000-8000-000000000207', 'failed', NULL, 'fixture failure', '2026-12-10 09:16:00+00', '2026-12-10 09:19:00+00');

INSERT INTO document_records (document_id, schema_version, record, run_id, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000201', 1, '{"schema_version": 1, "document": {"type": "lab_report", "derived": {"document_date": "2026-10-02"}}}',
     '0f1e0000-0000-4000-8000-000000000301', '2026-12-10 09:20:00+00', '2026-12-10 09:20:00+00'),
    ('0f1e0000-0000-4000-8000-000000000203', 1, '{"schema_version": 1, "document": {"type": "discharge_summary", "derived": {"document_date": "2026-09-14"}}}',
     '0f1e0000-0000-4000-8000-000000000303', '2026-12-10 09:25:00+00', '2026-12-10 09:40:00+00');

INSERT INTO record_reviews (id, document_id, run_id, item_id, field, action, reviewer_id, reviewed_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000501', '0f1e0000-0000-4000-8000-000000000203', '0f1e0000-0000-4000-8000-000000000303', 'obs-1', NULL, 'confirm', '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:39:00+00');

INSERT INTO audit_samples (run_id, document_id, sampled_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000301', '0f1e0000-0000-4000-8000-000000000201', '2026-12-10 09:20:00+00');

INSERT INTO jobs (id, document_id, status, attempts, run_id, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000601', '0f1e0000-0000-4000-8000-000000000201', 'done', 1, '0f1e0000-0000-4000-8000-000000000301', '2026-12-10 09:10:00+00', '2026-12-10 09:20:00+00'),
    ('0f1e0000-0000-4000-8000-000000000602', '0f1e0000-0000-4000-8000-000000000202', 'done', 1, '0f1e0000-0000-4000-8000-000000000302', '2026-12-10 09:11:00+00', '2026-12-10 09:30:00+00'),
    ('0f1e0000-0000-4000-8000-000000000603', '0f1e0000-0000-4000-8000-000000000203', 'done', 1, '0f1e0000-0000-4000-8000-000000000303', '2026-12-10 09:12:00+00', '2026-12-10 09:25:00+00'),
    ('0f1e0000-0000-4000-8000-000000000604', '0f1e0000-0000-4000-8000-000000000204', 'failed', 1, '0f1e0000-0000-4000-8000-000000000304', '2026-12-10 09:13:00+00', '2026-12-10 09:15:00+00'),
    ('0f1e0000-0000-4000-8000-000000000605', '0f1e0000-0000-4000-8000-000000000205', 'done', 1, '0f1e0000-0000-4000-8000-000000000305', '2026-12-10 09:14:00+00', '2026-12-10 09:24:00+00'),
    ('0f1e0000-0000-4000-8000-000000000606', '0f1e0000-0000-4000-8000-000000000206', 'done', 1, '0f1e0000-0000-4000-8000-000000000306', '2026-12-10 09:15:00+00', '2026-12-10 09:18:00+00'),
    ('0f1e0000-0000-4000-8000-000000000607', '0f1e0000-0000-4000-8000-000000000207', 'failed', 1, '0f1e0000-0000-4000-8000-000000000307', '2026-12-10 09:16:00+00', '2026-12-10 09:19:00+00');

INSERT INTO folder_summaries (folder_id, html, status, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000101', '<p>Fixture summary.</p>', 'completed', '2026-12-10 09:45:00+00');

-- Two conversations: one about the vendor's folder with an answered
-- question, one about documents picked by hand.
INSERT INTO chat_conversations (id, org_id, folder_id, document_id, started_by, created_at, updated_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000701', '0f1e0000-0000-4000-8000-000000000001', '0f1e0000-0000-4000-8000-000000000103', NULL, '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:47:00+00', '2026-12-10 09:48:00+00'),
    ('0f1e0000-0000-4000-8000-000000000702', '0f1e0000-0000-4000-8000-000000000001', NULL, NULL, '0f1e0000-0000-4000-8000-000000000002', '2026-12-10 09:49:00+00', '2026-12-10 09:49:00+00');

INSERT INTO chat_conversation_documents (conversation_id, document_id) VALUES
    ('0f1e0000-0000-4000-8000-000000000702', '0f1e0000-0000-4000-8000-000000000201'),
    ('0f1e0000-0000-4000-8000-000000000702', '0f1e0000-0000-4000-8000-000000000203');

INSERT INTO chat_turns (id, conversation_id, seq, asked_by, question, status, answer, citations,
                        created_at, started_at, ended_at, updated_at, delivered_at) VALUES
    ('0f1e0000-0000-4000-8000-000000000711', '0f1e0000-0000-4000-8000-000000000701', 1, '0f1e0000-0000-4000-8000-000000000002', 'What is the invoice total?', 'answered',
     'The total is in the cited line.', '[]',
     '2026-12-10 09:47:00+00', '2026-12-10 09:47:01+00', '2026-12-10 09:48:00+00',
     '2026-12-10 09:48:00+00', '2026-12-10 09:48:01+00');

INSERT INTO audit_events (at, org_id, actor_id, action, target_type, target_id, folder_id, outcome, details) VALUES
    ('2026-12-10 09:05:00+00', '0f1e0000-0000-4000-8000-000000000001', '0f1e0000-0000-4000-8000-000000000002', 'folder_created', 'folder', '0f1e0000-0000-4000-8000-000000000101', '0f1e0000-0000-4000-8000-000000000101', 'success',
     '{"fields": ["name", "mrn"]}');
