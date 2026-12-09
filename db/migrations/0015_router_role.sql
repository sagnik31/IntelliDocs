-- Migration 0015: the router model's calls. The embedding model that routes
-- a document its packs' rules can't place records its calls, and the steps
-- that make them, under the role 'router', beside the primary and fallback.
-- See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

ALTER TABLE pipeline_steps DROP CONSTRAINT pipeline_steps_model_role_check;
ALTER TABLE pipeline_steps ADD CONSTRAINT pipeline_steps_model_role_check
    CHECK (model_role IN ('primary', 'fallback', 'router'));

ALTER TABLE pipeline_model_calls DROP CONSTRAINT pipeline_model_calls_role_check;
ALTER TABLE pipeline_model_calls ADD CONSTRAINT pipeline_model_calls_role_check
    CHECK (role IN ('primary', 'fallback', 'router'));
