-- The Go API's own Postgres role: intellidocs_api, with the rows the API's
-- queries need and nothing else, so a leaked DATABASE_URL can't alter or
-- drop a table, rewrite the audit log, hard-delete patient data or read
-- the AI service's pipeline tables.
--
-- Run it as a superuser (or the schema's owner, with CREATEROLE) on the
-- API's database, after db/schema.sql:
--
--     psql -U postgres -d intellidocs -f db/api_role.sql
--     psql -U postgres -d intellidocs -c "\password intellidocs_api"
--
-- It creates the role without a password (it can't log in until one is
-- set) and grants its privileges. It is safe to run again; python -m
-- reset_db runs it after reloading the schema whenever the role exists,
-- since dropping the tables drops their grants. intellidocsctl and reset_db
-- keep connecting as the schema's owner.
--
-- What the API does with each table, and so what it is granted:
--   organizations      reads them (intellidocsctl creates them)
--   staff_users        reads, creates and changes accounts (logins, staff
--                      management, passwords); never deletes one
--   sessions           reads, creates, touches and deletes sessions
--   one_time_tokens    reads, creates, uses and replaces setup and reset links
--   audit_events       adds rows and reads them; never changes or deletes one
--   documents          reads and uploads them, and deletes softly
--                      (deleted_at, deleted_by); never deletes a row;
--                      sets a new-model document's domain, folder and
--                      placed flag when a person chooses or moves it
--   folders            reads, creates and changes folders, and deletes
--                      softly; never deletes a row
--   folder_names, folder_documents  reads, adds and removes an entity
--                      folder's filing names and a custom folder's members;
--                      moves a name to another folder (a merge or a split)
--   decisions          reads them, and adds a person's (append-only)
--   document_owners    reads it: each document's organisation, domain and
--                      app-made folder
--   insights, document_records  reads them (the AI service writes them);
--                      stores a review: the reviewed record, the
--                      page built from it and the verified status (a review
--                      or a sign-off)
--   record_reviews     adds review rows and reads them; never changes one
--   audit_samples      reads them (the AI service adds them); finishes an
--                      audit (completed_at, completed_by)
--   document_processing_steps  reads it (the latest run's steps, with no
--                      document content); none of the pipeline tables under it
--   document_trace_runs, document_trace_steps, document_trace_prompts
--                      reads them: a document's runs in full, for reviewers
--   org_pipeline_runs, org_pipeline_steps  reads them: the same runs with no
--                      document content, for admins
--   metrics_* views    reads them: jobs, steps, model calls, end states and
--                      decisions without content, for the metrics page
--   trace_spans        adds its own requests' spans, reads an organisation's and
--                      deletes those past their retention; never changes one
--   trace_row_spans    reads it: the spans derived from runs, jobs and questions
--   folder_summaries   reads them (the AI service writes them)
--   chat_conversations reads and starts conversations, and deletes softly
--   chat_conversation_documents  reads and adds a selection's documents
--   chat_turns         adds questions and reads them; cancels one, ends one
--                      the AI service stopped answering, and marks an answer
--                      delivered (its audit row written); never writes an
--                      answer, its citations or its progress
-- Nothing on chat_model_calls.
-- Nothing on jobs, prompts, the pipeline tables and their other views, or the
-- langgraph schema. Keep this list in step with the API's queries;
-- backend/internal/db/role_test.go runs them as this role.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intellidocs_api') THEN
        CREATE ROLE intellidocs_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO intellidocs_api', current_database());
END
$$;

-- Earlier grants are revoked first, so a privilege removed here is removed
-- from the database too when this runs again.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM intellidocs_api;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM intellidocs_api;
GRANT USAGE ON SCHEMA public TO intellidocs_api;

GRANT SELECT ON organizations TO intellidocs_api;

GRANT SELECT, INSERT ON staff_users TO intellidocs_api;
GRANT UPDATE (full_name, registration_no, roles, status, password_hash, password_changed_at,
              failed_logins, locked_until, last_login_at)
    ON staff_users TO intellidocs_api;

GRANT SELECT, INSERT, DELETE ON sessions TO intellidocs_api;
GRANT UPDATE (last_seen_at) ON sessions TO intellidocs_api;

GRANT SELECT, INSERT, DELETE ON one_time_tokens TO intellidocs_api;
GRANT UPDATE (used_at) ON one_time_tokens TO intellidocs_api;

GRANT SELECT, INSERT ON audit_events TO intellidocs_api;

GRANT SELECT, INSERT ON documents TO intellidocs_api;
GRANT UPDATE (deleted_at, deleted_by, updated_at, domain, folder_id, placed) ON documents TO intellidocs_api;
GRANT SELECT, INSERT ON folders TO intellidocs_api;
GRANT UPDATE (name, mrn, date_of_birth, age_years, sex, gstin, updated_at, deleted_at, deleted_by)
    ON folders TO intellidocs_api;
GRANT SELECT, INSERT, DELETE ON folder_names, folder_documents TO intellidocs_api;
GRANT UPDATE (folder_id) ON folder_names TO intellidocs_api;
GRANT SELECT, INSERT ON decisions TO intellidocs_api;
GRANT SELECT ON document_owners TO intellidocs_api;

GRANT SELECT ON insights, document_records, folder_summaries TO intellidocs_api;
GRANT UPDATE (html_insights, status, updated_at) ON insights TO intellidocs_api;
GRANT UPDATE (record, updated_at, reviewed_document_date, document_date_reviewed) ON document_records TO intellidocs_api;

GRANT SELECT, INSERT ON record_reviews TO intellidocs_api;
GRANT SELECT ON audit_samples TO intellidocs_api;
GRANT UPDATE (completed_at, completed_by) ON audit_samples TO intellidocs_api;

GRANT SELECT, INSERT ON chat_conversations, chat_conversation_documents TO intellidocs_api;
GRANT UPDATE (updated_at, deleted_at, deleted_by) ON chat_conversations TO intellidocs_api;
GRANT SELECT, INSERT ON chat_turns TO intellidocs_api;
GRANT UPDATE (status, failure, cancel_requested, ended_at, updated_at, delivered_at)
    ON chat_turns TO intellidocs_api;

GRANT SELECT ON document_processing_steps TO intellidocs_api;
GRANT SELECT ON document_trace_runs, document_trace_steps, document_trace_prompts,
    org_pipeline_runs, org_pipeline_steps TO intellidocs_api;
GRANT SELECT ON metrics_jobs, metrics_steps, metrics_model_calls, metrics_runs,
    metrics_decisions, metrics_rechecks TO intellidocs_api;
GRANT SELECT, INSERT, DELETE ON trace_spans TO intellidocs_api;
GRANT SELECT ON trace_row_spans TO intellidocs_api;
