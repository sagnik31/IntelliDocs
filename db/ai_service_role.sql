-- The AI service's own Postgres role: intellidocs_ai, with only what the service
-- needs, so a leaked DATABASE_URL can't read accounts, sessions or password
-- hashes, or drop or alter a table.
--
-- Run it as a superuser (or the schema's owner, with CREATEROLE) on the
-- service's database, after db/schema.sql:
--
--     psql -U postgres -d intellidocs -f db/ai_service_role.sql
--     psql -U postgres -d intellidocs -c "\password intellidocs_ai"
--
-- It creates the role without a password (it can't log in until one is
-- set) and grants its privileges. It is safe to run again; python -m
-- reset_db runs it after reloading the schema whenever the role exists,
-- since dropping the tables drops their grants.
--
-- What the service does with each table, and so what it is granted:
--   documents          reads them; writes the transcription (extracted_markdown),
--                      and a new-model document's routed domain, its
--                      app-made folder and placed flag (routing and filing)
--   folders, folder_names  reads them; creates entity and system folders and
--                      their filing names (filing); never changes or deletes one
--   folder_documents   reads a custom folder's members
--   patients           reads the details the patient-match check compares a
--                      document with (name, sex, date of birth or age, MRN),
--                      and whether they were deleted; and the organisation,
--                      so the chat's other-patient rule reads the names of
--                      the patient's own organisation only;
--                      never writes them
--   cases, document_owners  reads a document's case: its organisation,
--                      its domain (which picks the pack) and whether it
--                      was deleted; never a case's name, never writes
--   patient_summaries  reads and writes (claims, results and failures)
--   case_summaries     reads and writes, as patient_summaries
--   folder_summaries   reads and writes, as patient_summaries
--   staff_users        reads id and full_name (who uploaded a document, kept
--                      on its record); nothing else of an account
--   insights, jobs, document_records, pipeline_runs, pipeline_steps,
--   pipeline_model_calls  reads and writes (no deletes: rows go with their
--                      document, through ON DELETE CASCADE)
--   prompts            reads and adds (a prompt's text is written once, on
--                      first use, and never changed)
--   pipeline_* views   reads
--   audit_samples      adds them (a share of checks_passed runs, sampled for audit);
--                      never reads or changes one
--   review_signal_precision, audit_sample_outcomes  reads (counts and
--                      ids for the review report; record_reviews itself,
--                      which holds clinical values, is not granted)
--   chat_conversations reads them (the API starts them), and
--   chat_conversation_owners  each one's case and domain
--   chat_conversation_documents  reads a selection's documents
--   chat_turns         reads them; claims a question, writes its progress
--                      line and its outcome (answer, citations, the ids and
--                      counts its audit row needs); never adds one
--   chat_model_calls   adds and reads them (no deletes: rows go with their
--                      question, through ON DELETE CASCADE)
--   decisions          adds and reads them (routing and filing decisions;
--                      append-only, so never changes or deletes one)
--   audit_events       adds a row for each decision a rule or model made;
--                      never reads, changes or deletes one
--   langgraph schema   creates and migrates its checkpoint tables, and reads,
--                      writes and deletes checkpoints
-- Nothing on organizations, sessions, one_time_tokens or record_reviews,
-- and only INSERT on audit_events.
-- Keep this list in step with the service's queries; tests/test_ai_service_role.py
-- runs the service's database work as this role.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intellidocs_ai') THEN
        CREATE ROLE intellidocs_ai LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO intellidocs_ai', current_database());
END
$$;

-- Earlier grants are revoked first, so a privilege removed here is removed
-- from the database too when this runs again.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM intellidocs_ai;
GRANT USAGE ON SCHEMA public TO intellidocs_ai;

GRANT SELECT ON documents TO intellidocs_ai;
GRANT UPDATE (extracted_markdown, updated_at, domain, folder_id, placed) ON documents TO intellidocs_ai;
GRANT SELECT, INSERT ON folders, folder_names TO intellidocs_ai;
GRANT SELECT ON folder_documents TO intellidocs_ai;

GRANT SELECT (id, org_id, full_name, sex, date_of_birth, age_years, mrn, deleted_at) ON patients TO intellidocs_ai;
GRANT SELECT (id, org_id, domain, deleted_at) ON cases TO intellidocs_ai;
GRANT SELECT ON document_owners TO intellidocs_ai;
GRANT SELECT, INSERT, UPDATE ON patient_summaries, case_summaries, folder_summaries TO intellidocs_ai;
GRANT SELECT (id, full_name) ON staff_users TO intellidocs_ai;

GRANT SELECT, INSERT, UPDATE
    ON insights, jobs, document_records,
       pipeline_runs, pipeline_steps, pipeline_model_calls
    TO intellidocs_ai;

GRANT SELECT, INSERT ON prompts TO intellidocs_ai;

GRANT SELECT ON chat_conversations, chat_conversation_owners, chat_conversation_documents TO intellidocs_ai;
GRANT SELECT ON chat_turns TO intellidocs_ai;
GRANT UPDATE (status, answer, citations, progress, left_out, documents_read, tool_calls,
              failure, started_at, ended_at, updated_at, traceparent)
    ON chat_turns TO intellidocs_ai;
GRANT SELECT, INSERT ON chat_model_calls TO intellidocs_ai;
GRANT INSERT ON audit_samples TO intellidocs_ai;
GRANT SELECT, INSERT ON decisions TO intellidocs_ai;
GRANT INSERT ON audit_events TO intellidocs_ai;
GRANT SELECT ON review_signal_precision, audit_sample_outcomes TO intellidocs_ai;

GRANT SELECT
    ON pipeline_run_model_totals, pipeline_document_model_totals,
       pipeline_node_model_baseline, pipeline_model_baseline
    TO intellidocs_ai;

-- Checkpoints: the service creates and migrates these tables itself
-- (pipeline.checkpoints.setup), so it may create in this schema; tables the
-- owner created (python -m reset_db) are granted to it here and by default.
GRANT USAGE, CREATE ON SCHEMA langgraph TO intellidocs_ai;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA langgraph TO intellidocs_ai;
ALTER DEFAULT PRIVILEGES IN SCHEMA langgraph
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO intellidocs_ai;
