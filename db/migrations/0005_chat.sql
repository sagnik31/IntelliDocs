-- Migration 0005: the chat's tables, for questions about a patient's
-- records: conversations, their questions and answers, and every model
-- call a question makes; and the trigger that hides a deleted patient's
-- conversations. See docs/adr/0017-questions-on-a-patients-records.md.

-- -------------------------------------------------------------------
-- Questions about a patient's records (the chat). A conversation is about
-- one patient, chosen by where it was opened, and belongs to the account
-- that started it; it records the document it was opened on, if any.
-- Questions and answers, and every model call a question makes, are
-- clinical, kept as a document run's are. Deleting a conversation hides
-- it (soft delete); deleting the patient hides their conversations
-- (trigger below); the purge at the database removes them with the
-- patient (cascade). Not part of a patient's export.
-- See docs/adr/0017-questions-on-a-patients-records.md.
-- -------------------------------------------------------------------
CREATE TABLE chat_conversations (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    patient_id  uuid NOT NULL REFERENCES patients (id) ON DELETE CASCADE,
    -- The document page it was opened on; null on the patient page.
    document_id uuid REFERENCES documents (id) ON DELETE CASCADE,
    started_by  uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    deleted_at  timestamptz,
    deleted_by  uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    CHECK (deleted_by IS NULL OR deleted_at IS NOT NULL)
);
CREATE INDEX chat_conversations_patient_idx
    ON chat_conversations (patient_id, started_by, updated_at)
    WHERE deleted_at IS NULL;

-- One question and its answer. The API adds the row (queued) and hands it
-- to the AI service, which claims it (running), writes the code-built
-- progress line while it works and its outcome when it ends; the page
-- polls. answer holds the checked model text, shown only when status is
-- answered; the other outcomes are fixed sentences shown by code.
-- citations are built by code: each cited line range with its document,
-- item and review state. documents_read and tool_calls are ids and counts
-- for the chat_question audit row, which the API writes when it first
-- returns the finished answer (delivered_at); no answer is returned unless
-- that row is written.
CREATE TABLE chat_turns (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id  uuid NOT NULL REFERENCES chat_conversations (id) ON DELETE CASCADE,
    seq              integer NOT NULL CHECK (seq >= 1),
    -- The document page the question was asked on; null on the patient page.
    document_id      uuid REFERENCES documents (id) ON DELETE CASCADE,
    asked_by         uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    question         text NOT NULL CHECK (question <> '' AND length(question) <= 1000),
    status           text NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued', 'running', 'answered', 'abstained',
                                       'refused', 'failed', 'unavailable',
                                       'timed_out', 'cancelled')),
    answer           text,
    citations        jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(citations) = 'array'),
    progress         text,            -- written by code from the tool calls
    -- How many of the patient's documents were left out: still processing,
    -- failed or never started.
    left_out         integer NOT NULL DEFAULT 0 CHECK (left_out >= 0),
    documents_read   jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(documents_read) = 'array'),
    tool_calls       jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(tool_calls) = 'object'),
    failure          text,            -- why it failed: a kind, never content
    cancel_requested boolean NOT NULL DEFAULT false,
    created_at       timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    ended_at         timestamptz,
    updated_at       timestamptz NOT NULL DEFAULT now(),
    delivered_at     timestamptz,
    UNIQUE (conversation_id, seq),
    CHECK ((status = 'answered') = (answer IS NOT NULL)),
    CHECK ((status IN ('queued', 'running')) = (ended_at IS NULL)),
    CHECK (delivered_at IS NULL OR ended_at IS NOT NULL)
);
-- At most one open question per conversation.
CREATE UNIQUE INDEX chat_turns_open_idx ON chat_turns (conversation_id)
    WHERE status IN ('queued', 'running');
CREATE INDEX chat_turns_waiting_idx ON chat_turns (created_at)
    WHERE status IN ('queued', 'running');

-- Every model call a question makes, in full, as a document run's calls are
-- (docs/adr/0006-durable-traceable-runs.md): the options sent (with the
-- seed), the messages sent and their hash, the reply and its tool calls,
-- tokens and timings.
CREATE TABLE chat_model_calls (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    turn_id        uuid NOT NULL REFERENCES chat_turns (id) ON DELETE CASCADE,
    seq            integer NOT NULL CHECK (seq >= 1),  -- order within the question
    started_at     timestamptz NOT NULL,
    ended_at       timestamptz NOT NULL,
    provider       text NOT NULL,
    model          text NOT NULL,
    model_digest   text,
    role           text NOT NULL CHECK (role IN ('primary', 'fallback')),
    request        jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(request) = 'object'),
    prompt_hash    text NOT NULL CHECK (prompt_hash ~ '^[0-9a-f]{64}$'),
    messages       jsonb NOT NULL CHECK (jsonb_typeof(messages) = 'array'),
    reply          text NOT NULL DEFAULT '',
    reply_tool_calls jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(reply_tool_calls) = 'array'),
    status         text NOT NULL CHECK (status IN ('ok', 'capped', 'failed')),
    error_type     text,
    input_tokens   integer CHECK (input_tokens >= 0),
    output_tokens  integer CHECK (output_tokens >= 0),
    total_ms       integer CHECK (total_ms >= 0),
    load_ms        integer CHECK (load_ms >= 0),
    prompt_eval_ms integer CHECK (prompt_eval_ms >= 0),
    eval_ms        integer CHECK (eval_ms >= 0),
    first_token_ms integer CHECK (first_token_ms >= 0),
    wall_ms        integer NOT NULL CHECK (wall_ms >= 0),
    UNIQUE (turn_id, seq),
    CHECK (ended_at >= started_at),
    CHECK ((status = 'failed') = (error_type IS NOT NULL))
);

-- Deleting a patient hides their conversations and cancels a question
-- under way, so nothing about a deleted patient is answered or listed.
-- The owner's function, so the patient delete needs no grant on the chat
-- tables beyond the API's own. See
-- docs/adr/0017-questions-on-a-patients-records.md.
CREATE FUNCTION hide_chats_of_deleted_patient() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    UPDATE public.chat_turns t
    SET cancel_requested = true, updated_at = clock_timestamp()
    FROM public.chat_conversations c
    WHERE t.conversation_id = c.id AND c.patient_id = NEW.id
      AND t.status IN ('queued', 'running');
    UPDATE public.chat_conversations
    SET deleted_at = NEW.deleted_at, deleted_by = NEW.deleted_by
    WHERE patient_id = NEW.id AND deleted_at IS NULL;
    RETURN NULL;
END;
$$;
CREATE TRIGGER patients_deleted_hide_chats
    AFTER UPDATE OF deleted_at ON patients
    FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND NEW.deleted_at IS NOT NULL)
    EXECUTE FUNCTION hide_chats_of_deleted_patient();
