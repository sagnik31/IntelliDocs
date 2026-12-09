-- Migration 0014: the decision trail, a record of every routing and filing
-- decision with its evidence and who made it.
-- See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

-- -------------------------------------------------------------------
-- The decision trail: every routing and filing decision about a document,
-- what it was, on what evidence and who made it (a rule, a model or a
-- person), in which run and step. Append-only, as audit_events is: a later
-- decision of the same kind supersedes the earlier one by a new row, and
-- the current decision of a kind is its latest row. evidence holds rule
-- names, scores, margins, model tags and digests, hashes and citations
-- (page and lines), never a value or a name. target_id is the folder a
-- filing decision chose, once folders exist. A document's hard delete
-- takes its decisions with it, and a deleted run, step or account leaves
-- its decisions with that reference cleared; nothing else may change or
-- remove a row. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
-- -------------------------------------------------------------------
CREATE TABLE decisions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('route', 'file')),
    outcome     text NOT NULL CHECK (outcome ~ '^[a-z_]+$'),
    target_id   uuid,
    decided_by  text NOT NULL CHECK (decided_by IN ('rule', 'model', 'user')),
    evidence    jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(evidence) = 'object'),
    run_id      uuid REFERENCES pipeline_runs (id) ON DELETE SET NULL,
    step_id     uuid REFERENCES pipeline_steps (id) ON DELETE SET NULL,
    actor_id    uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    supersedes  uuid REFERENCES decisions (id),
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (kind <> 'route' OR target_id IS NULL),
    CHECK (decided_by = 'user' OR actor_id IS NULL)
);
CREATE INDEX decisions_document_idx ON decisions (document_id, kind, created_at);

CREATE FUNCTION decisions_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        -- Only as part of deleting the document itself.
        IF NOT EXISTS (SELECT 1 FROM documents WHERE id = OLD.document_id) THEN
            RETURN OLD;
        END IF;
    ELSIF (to_jsonb(NEW) - ARRAY['run_id', 'step_id', 'actor_id'])
              = (to_jsonb(OLD) - ARRAY['run_id', 'step_id', 'actor_id'])
          AND (NEW.run_id IS NOT DISTINCT FROM OLD.run_id OR NEW.run_id IS NULL)
          AND (NEW.step_id IS NOT DISTINCT FROM OLD.step_id OR NEW.step_id IS NULL)
          AND (NEW.actor_id IS NOT DISTINCT FROM OLD.actor_id OR NEW.actor_id IS NULL) THEN
        -- Only a deleted run, step or account clearing its reference.
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'decisions is append-only: % refused', TG_OP;
END;
$$;

CREATE TRIGGER decisions_no_update_or_delete
    BEFORE UPDATE OR DELETE ON decisions
    FOR EACH ROW EXECUTE FUNCTION decisions_append_only();
