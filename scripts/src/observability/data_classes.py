"""
The class of every database column and every log field: what each may
hold, and so how it is protected. A test fails when a column or log field
has no class, so a new one can't be added without deciding.

- clinical: patient data, on purpose. Protected by access control and
  deletion with its document, never masked.
- personal: staff and account details that aren't clinical (an e-mail
  address, a session's IP address).
- secret: credentials, stored hashed.
- telemetry: about runs, calls and jobs. Must never hold patient data:
  text written into it is masked (observability.redact), and the leak test
  checks it over the whole dataset.
- safe: ids, timestamps, statuses, counts and the pipeline's own
  constants (prompts, schema hashes).

Logs carry only safe and telemetry fields. See
docs/adr/0008-patient-data-protection.md.
"""

CLINICAL, PERSONAL, SECRET, TELEMETRY, SAFE = (
    "clinical", "personal", "secret", "telemetry", "safe",
)  # fmt: skip
CLASSES = (CLINICAL, PERSONAL, SECRET, TELEMETRY, SAFE)
# What may leave the clinical stores: into logs, reports and traces.
OUTSIDE_CLINICAL = (TELEMETRY, SAFE)


def _cols(cls: str, names: str) -> dict[str, str]:
    return dict.fromkeys(names.split(), cls)


COLUMNS: dict[str, dict[str, str]] = {
    "organizations": _cols(SAFE, "id name created_at"),
    "staff_users": {
        **_cols(
            SAFE,
            "id org_id roles status password_changed_at failed_logins"
            " locked_until created_by created_at last_login_at",
        ),
        # A staff member's name is personal, not clinical: staff are never
        # patients.
        **_cols(PERSONAL, "email registration_no full_name"),
        **_cols(SECRET, "password_hash"),
    },  # fmt: skip
    "patients": {
        **_cols(
            SAFE, "id org_id created_by created_at updated_at deleted_at deleted_by"
        ),
        **_cols(CLINICAL, "mrn full_name date_of_birth age_years sex"),
    },
    # Another domain pack's case (docs/adr/0018-domain-packs.md): its name
    # is the owner's words, which can name a person, so it is kept as a
    # patient's name is.
    "cases": {
        **_cols(
            SAFE,
            "id org_id domain created_by created_at deleted_at deleted_by",
        ),
        **_cols(CLINICAL, "name"),
    },
    # Folders (docs/adr/0019-intellidocs-routing-filing-and-folders.md): an
    # entity folder's name and details are a patient's or a vendor's, and a
    # custom folder's name is the owner's words, so all are kept as a
    # patient's are. A filing key is a normalised name: clinical too.
    "folders": {
        **_cols(
            SAFE,
            "id org_id kind domain system_key created_by created_at updated_at"
            " deleted_at deleted_by",
        ),
        **_cols(CLINICAL, "name mrn date_of_birth age_years sex gstin"),
    },
    "folder_names": {
        **_cols(SAFE, "folder_id org_id domain added_by added_at"),
        **_cols(CLINICAL, "key name"),
    },
    "folder_documents": _cols(SAFE, "folder_id document_id added_by added_at"),
    "patient_summaries": {
        **_cols(SAFE, "patient_id status rerun_requested updated_at"),
        **_cols(CLINICAL, "html"),
        **_cols(TELEMETRY, "error"),
    },
    "case_summaries": {
        **_cols(SAFE, "case_id status rerun_requested updated_at"),
        **_cols(CLINICAL, "html"),
        **_cols(TELEMETRY, "error"),
    },
    "folder_summaries": {
        **_cols(SAFE, "folder_id status rerun_requested updated_at"),
        **_cols(CLINICAL, "html"),
        **_cols(TELEMETRY, "error"),
    },
    "sessions": {
        **_cols(SECRET, "token_hash"),
        **_cols(SAFE, "id user_id created_at last_seen_at expires_at"),
        **_cols(PERSONAL, "ip user_agent"),
    },
    "one_time_tokens": {
        **_cols(SECRET, "token_hash"),
        **_cols(SAFE, "user_id purpose created_at expires_at used_at created_by"),
    },
    # Ids and outcomes only; details holds counts, field names and reasons.
    "audit_events": {
        **_cols(
            SAFE,
            "id at org_id actor_id action target_type target_id patient_id folder_id"
            " outcome details",
        ),
        **_cols(PERSONAL, "ip user_agent"),
    },
    "documents": {
        **_cols(
            SAFE,
            "id patient_id case_id uploaded_by content_type storage_path"
            " uploaded_at updated_at deleted_at deleted_by org_id domain folder_id"
            " hint_folder_id placed",
        ),
        # A file name can name the patient; the hash fingerprints the file.
        **_cols(CLINICAL, "original_name extracted_markdown sha256"),
    },
    "insights": {
        **_cols(SAFE, "id document_id status created_at updated_at"),
        **_cols(CLINICAL, "html_insights"),
        **_cols(TELEMETRY, "error_message"),
    },
    "jobs": {
        **_cols(
            SAFE,
            "id document_id status attempts claimed_by lease_until run_id"
            " created_at updated_at traceparent kind reason",
        ),
        **_cols(TELEMETRY, "error"),
    },  # fmt: skip
    "record_reviews": {
        **_cols(
            SAFE,
            "id document_id run_id item_id field action signals findings"
            " audit reviewer_id reviewed_at",
        ),
        **_cols(CLINICAL, "original corrected note"),
    },
    "audit_samples": {
        **_cols(SAFE, "run_id document_id sampled_at completed_at completed_by"),
    },  # fmt: skip
    "document_records": {
        **_cols(SAFE, "document_id schema_version run_id created_at updated_at"),
        **_cols(CLINICAL, "record reviewed_document_date document_date_reviewed"),
    },
    # The chat (docs/adr/0017-questions-on-a-patients-records.md): the
    # questions, answers, citations and progress lines quote or describe the
    # patient's records; documents_read and tool_calls are ids and counts.
    "chat_conversations": _cols(
        SAFE,
        "id patient_id case_id org_id folder_id document_id started_by created_at"
        " updated_at deleted_at deleted_by",
    ),
    "chat_conversation_documents": _cols(SAFE, "conversation_id document_id"),
    "chat_turns": {
        **_cols(
            SAFE,
            "id conversation_id seq document_id asked_by status left_out"
            " documents_read tool_calls failure cancel_requested created_at"
            " started_at ended_at updated_at delivered_at traceparent",
        ),
        **_cols(CLINICAL, "question answer citations progress"),
    },
    "chat_model_calls": {
        **_cols(SAFE, "id turn_id"),
        **_cols(
            TELEMETRY,
            "seq started_at ended_at provider model model_digest role request"
            " prompt_hash status error_type input_tokens output_tokens total_ms"
            " load_ms prompt_eval_ms eval_ms first_token_ms wall_ms",
        ),
        # What was sent and what came back: the patient's records.
        **_cols(CLINICAL, "messages reply reply_tool_calls"),
    },
    "pipeline_runs": {
        **_cols(SAFE, "id trace_id parent_span_id document_id"),
        **_cols(
            TELEMETRY,
            "graph_version started_at ended_at end_state models_used"
            " error code_version code_dirty schema_hash db_schema_hash pack"
            " pack_version",
        ),
    },  # fmt: skip
    "pipeline_steps": {
        **_cols(SAFE, "id run_id parent_step_id"),
        **_cols(
            TELEMETRY,
            "seq node attempt page started_at ended_at status model"
            " model_role prompt_name prompt_hash prompt_tokens"
            " completion_tokens findings error",
        ),
        # A step's own content: the page's lines, the model's replies. Other
        # stores' content is kept by reference (pipeline.nodes.content_ref).
        **_cols(CLINICAL, "input output"),
    },  # fmt: skip
    "pipeline_model_calls": {
        **_cols(SAFE, "id step_id run_id"),
        **_cols(
            TELEMETRY,
            "seq started_at ended_at provider model model_digest role"
            " request status done_reason error_type input_tokens"
            " output_tokens cached_input_tokens reasoning_tokens"
            " total_ms load_ms prompt_eval_ms eval_ms first_token_ms"
            " wall_ms input_chars output_chars image_count"
            " image_pixels prompt_truncated",
        ),
    },  # fmt: skip
    "prompts": _cols(SAFE, "hash name text first_used_at"),
    # Routing and filing decisions: ids, outcomes and evidence that holds
    # rule names, scores, digests, hashes and page-and-line citations,
    # never a value or a name (observability/decisions.py).
    "decisions": _cols(
        SAFE,
        "id document_id kind outcome target_id decided_by evidence run_id"
        " step_id actor_id supersedes created_at",
    ),
}

# Schemas classed as a whole: LangGraph's checkpoint tables hold the graph's
# state while a run is open.
SCHEMAS = {"langgraph": CLINICAL}

LOG_FIELDS: dict[str, str] = {
    **_cols(SAFE, "event run_id trace_id document_id step_id span_id parent_span_id"
                  " model_call_id job_id patient_id case_id folder_id reused_from_step item_id"),
    **_cols(TELEMETRY, "node seq attempt attempts page status end_state duration_ms"
                       " graph_version pack pack_version model model_role model_calls models_used"
                       " model_digest prompt_name prompt_hash prompt_tokens"
                       " completion_tokens findings error_type failures breaker"
                       " cooldown_s quality_kind quality_failures done_reason"
                       " input_tokens output_tokens cached_input_tokens"
                       " reasoning_tokens total_ms load_ms prompt_eval_ms eval_ms"
                       " first_token_ms wall_ms input_chars output_chars image_count"
                       " prompt_truncated fallback_calls capped_calls failed_calls"
                       " model_wall_ms model_total_ms steps_left_running"
                       " steps_interrupted documents rows markdown_chars html_chars"
                       " not_included awaiting overview unknown_numbers"
                       " unknown_words missing_facts reprocess result"
                       " action flagged"
                       " audit_sampled tool ok error_kind"),
}  # fmt: skip


def columns_of(cls: str) -> list[tuple[str, str]]:
    """Every (table, column) of a class."""
    return [(t, c) for t, cols in COLUMNS.items() for c, k in cols.items() if k == cls]
