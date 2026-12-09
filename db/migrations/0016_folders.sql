-- Migration 0016: folders beside patients and cases. The new model of whose
-- a document is: folders (entity, custom, system), the names an entity
-- folder files by, a custom folder's members, and a document's
-- organisation, domain, app-made folder, upload hint and placed flag. A
-- document is of the old model or the new, never both; nothing uses the
-- new tables yet. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.

-- -------------------------------------------------------------------
-- Folders: the new model of whose a document is
-- -------------------------------------------------------------------
-- Each document of the new model has one app-made folder, which says
-- whose it is: an entity folder (a patient, medical; a vendor, finance),
-- or a system folder (Unassigned when no name was read, Other documents
-- for the other domain). Custom folders are labels: a document sits in any
-- number of them (folder_documents). An entity folder carries the
-- entity's optional details: a patient's MRN, date of birth or age and
-- sex (the patient-match check compares a document with them), a vendor's
-- GSTIN. A folder's name and details are case data: they stay out of logs
-- and audit details. Deleting a folder is soft. See
-- docs/adr/0019-intellidocs-routing-filing-and-folders.md.
CREATE TABLE folders (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    org_id        uuid NOT NULL REFERENCES organizations (id),
    kind          text NOT NULL CONSTRAINT folders_kind_check CHECK (kind IN ('entity', 'custom', 'system')),
    domain        text CONSTRAINT folders_domain_check CHECK (domain IN ('medical', 'finance')),
    system_key    text CONSTRAINT folders_system_key_check CHECK (system_key IN ('unassigned', 'other')),
    name          text NOT NULL CONSTRAINT folders_name_check
                      CHECK (name <> '' AND name = btrim(name) AND length(name) <= 200),
    mrn           text CONSTRAINT folders_mrn_check CHECK (mrn <> '' AND mrn = btrim(mrn)),
    date_of_birth date,
    age_years     integer CONSTRAINT folders_age_years_check CHECK (age_years BETWEEN 0 AND 130),
    sex           text CONSTRAINT folders_sex_check CHECK (sex IN ('F', 'M', 'O')),
    gstin         text CONSTRAINT folders_gstin_check CHECK (gstin ~ '^[0-9A-Z]{15}$'),
    created_by    uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    deleted_at    timestamptz,
    deleted_by    uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    CONSTRAINT folders_entity_has_domain CHECK ((kind = 'entity') = (domain IS NOT NULL)),
    CONSTRAINT folders_system_has_key CHECK ((kind = 'system') = (system_key IS NOT NULL)),
    CONSTRAINT folders_patient_details CHECK (
        COALESCE(domain, '') = 'medical'
        OR (mrn IS NULL AND date_of_birth IS NULL AND age_years IS NULL AND sex IS NULL)),
    CONSTRAINT folders_vendor_details CHECK (COALESCE(domain, '') = 'finance' OR gstin IS NULL),
    CONSTRAINT folders_birth_or_age CHECK (date_of_birth IS NULL OR age_years IS NULL),
    CONSTRAINT folders_deleted_by CHECK (deleted_by IS NULL OR deleted_at IS NOT NULL)
);
-- One Unassigned and one Other documents folder per organisation.
CREATE UNIQUE INDEX folders_org_system_key_idx ON folders (org_id, system_key) WHERE system_key IS NOT NULL;
CREATE INDEX folders_org_kind_idx ON folders (org_id, kind, domain) WHERE deleted_at IS NULL;

-- The names an entity folder files documents by. key is the pack's match
-- key of a name (case, spacing, punctuation, titles or company suffixes
-- left out), so one key files into one folder; name is the name as printed
-- or typed, for display. added_by is null when filing added it.
CREATE TABLE folder_names (
    folder_id uuid NOT NULL REFERENCES folders (id) ON DELETE CASCADE,
    org_id    uuid NOT NULL REFERENCES organizations (id),
    domain    text NOT NULL CONSTRAINT folder_names_domain_check CHECK (domain IN ('medical', 'finance')),
    key       text NOT NULL CONSTRAINT folder_names_key_check CHECK (key <> ''),
    name      text NOT NULL CONSTRAINT folder_names_name_check CHECK (name <> '' AND length(name) <= 200),
    added_by  uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    added_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, domain, key)
);
CREATE INDEX folder_names_folder_idx ON folder_names (folder_id);

-- A filing name belongs to an entity folder of the same organisation and
-- domain.
CREATE FUNCTION folder_names_match_folder() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM folders f
                    WHERE f.id = NEW.folder_id AND f.kind = 'entity'
                      AND f.org_id = NEW.org_id AND f.domain = NEW.domain) THEN
        RAISE EXCEPTION 'a filing name needs an entity folder of its organisation and domain';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER folder_names_match_folder
    BEFORE INSERT OR UPDATE ON folder_names
    FOR EACH ROW EXECUTE FUNCTION folder_names_match_folder();


ALTER TABLE documents
    ADD COLUMN org_id uuid REFERENCES organizations (id),
    ADD COLUMN domain text CONSTRAINT documents_domain_check CHECK (domain IN ('medical', 'finance', 'other')),
    ADD COLUMN folder_id uuid REFERENCES folders (id),
    ADD COLUMN hint_folder_id uuid REFERENCES folders (id),
    ADD COLUMN placed boolean NOT NULL DEFAULT false;
ALTER TABLE documents DROP CONSTRAINT documents_one_owner;
ALTER TABLE documents ADD CONSTRAINT documents_one_owner CHECK (num_nonnulls(patient_id, case_id) <= 1);
ALTER TABLE documents ADD CONSTRAINT documents_one_model
    CHECK ((num_nonnulls(patient_id, case_id) = 1) = (org_id IS NULL));
ALTER TABLE documents ADD CONSTRAINT documents_new_model_columns CHECK (
        org_id IS NOT NULL
        OR (domain IS NULL AND folder_id IS NULL AND hint_folder_id IS NULL AND NOT placed));
CREATE INDEX documents_org_id_idx ON documents (org_id, uploaded_at) WHERE org_id IS NOT NULL;
CREATE INDEX documents_org_id_sha256_idx ON documents (org_id, sha256, uploaded_at) WHERE org_id IS NOT NULL;
CREATE INDEX documents_folder_id_idx ON documents (folder_id) WHERE deleted_at IS NULL;

CREATE OR REPLACE VIEW document_owners AS
SELECT d.id                                         AS document_id,
       COALESCE(p.org_id, c.org_id, d.org_id)       AS org_id,
       COALESCE(p.deleted_at, c.deleted_at)         AS deleted_at,
       d.patient_id,
       d.case_id,
       COALESCE(c.domain, CASE WHEN d.patient_id IS NOT NULL THEN 'medical' END, d.domain) AS domain,
       d.folder_id
FROM documents d
LEFT JOIN patients p ON p.id = d.patient_id
LEFT JOIN cases c ON c.id = d.case_id;

-- A custom folder's members: any document of its organisation, of any
-- domain.
CREATE TABLE folder_documents (
    folder_id   uuid NOT NULL REFERENCES folders (id) ON DELETE CASCADE,
    document_id uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    added_by    uuid REFERENCES staff_users (id) ON DELETE SET NULL,
    added_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (folder_id, document_id)
);
CREATE INDEX folder_documents_document_idx ON folder_documents (document_id);

-- Only a custom folder has members, and only its organisation's documents.
CREATE FUNCTION folder_documents_custom_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM folders f JOIN document_owners o ON o.org_id = f.org_id
                    WHERE f.id = NEW.folder_id AND f.kind = 'custom'
                      AND o.document_id = NEW.document_id) THEN
        RAISE EXCEPTION 'only a custom folder of the document''s organisation has members';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER folder_documents_custom_only
    BEFORE INSERT OR UPDATE ON folder_documents
    FOR EACH ROW EXECUTE FUNCTION folder_documents_custom_only();

ALTER TABLE decisions ADD CONSTRAINT decisions_target_id_fkey FOREIGN KEY (target_id) REFERENCES folders (id);

ALTER TABLE audit_events ADD COLUMN folder_id uuid;
CREATE INDEX audit_events_folder_idx ON audit_events (folder_id, id DESC);
