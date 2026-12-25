-- migration: hot step
ALTER TABLE public.access_keys ADD COLUMN IF NOT EXISTS category text;
ALTER TABLE public.access_keys ADD COLUMN IF NOT EXISTS description text;
ALTER TABLE public.access_keys ADD COLUMN IF NOT EXISTS definition_version integer NOT NULL DEFAULT 1 CHECK(definition_version>0);
ALTER TABLE public.access_keys ADD COLUMN IF NOT EXISTS propagates boolean NOT NULL DEFAULT true;
ALTER TABLE public.access_keys DROP CONSTRAINT IF EXISTS access_marking_operations_valid;
ALTER TABLE public.access_keys ADD CONSTRAINT access_marking_operations_valid CHECK(
    default_operations <@ ARRAY['read','write','export','embed','agent','aggregate']::text[]);
-- migration: hot step
ALTER TABLE public.access_requirement_contributions ADD COLUMN IF NOT EXISTS original_property_names text[];
-- migration: prepared schema
ALTER TABLE lodge_private.steward_markings ALTER COLUMN assigned_by DROP NOT NULL;
DROP INDEX lodge_private.ux_steward_marking_active;
CREATE INDEX ix_steward_marking_active ON lodge_private.steward_markings
    (project_id,key_id,target_kind,target_id,property_name) WHERE removed_at IS NULL;

CREATE TABLE lodge_private.marking_retirement_evidence (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid,
    source_kind text NOT NULL,
    source_id uuid NOT NULL,
    source_snapshot jsonb NOT NULL,
    canonical_id uuid,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE NULLS NOT DISTINCT(project_id,source_kind,source_id)
);
CREATE TABLE lodge_private.legacy_marking_keys (
    project_id uuid NOT NULL,
    marking_id uuid NOT NULL,
    dimension_id uuid NOT NULL,
    plain_key uuid NOT NULL,
    sealed_key uuid NOT NULL,
    column_key uuid NOT NULL,
    PRIMARY KEY(project_id,marking_id)
);
CREATE TABLE lodge_private.marking_source_provenance (
    source_id uuid PRIMARY KEY REFERENCES lodge_private.steward_markings(id) ON DELETE CASCADE,
    marking_id uuid NOT NULL,
    origin text NOT NULL CHECK(origin IN ('manual','import','inherited','derived','reconciled','column')),
    parent_source_id uuid,
    source_edge_id uuid,
    root_source_id uuid,
    verified_at timestamptz,
    original_property_name text,
    original_snapshot jsonb NOT NULL
);
CREATE TABLE lodge_private.marking_source_transfers (
    source_id uuid NOT NULL REFERENCES lodge_private.steward_markings(id) ON DELETE CASCADE,
    copied_source_id uuid PRIMARY KEY REFERENCES lodge_private.steward_markings(id) ON DELETE CASCADE,
    source_physical_id uuid NOT NULL,
    target_physical_id uuid NOT NULL,
    actor_id uuid,
    original_snapshot jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(source_id,target_physical_id)
);
ALTER TABLE lodge_private.marking_source_transfers ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.marking_source_transfers FROM PUBLIC;
CREATE INDEX ix_marking_source_parent ON lodge_private.marking_source_provenance(parent_source_id);
CREATE INDEX ix_marking_source_edge ON lodge_private.marking_source_provenance(source_edge_id);
CREATE INDEX ix_marking_source_root ON lodge_private.marking_source_provenance(root_source_id);
ALTER TABLE lodge_private.marking_retirement_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.legacy_marking_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.marking_source_provenance ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.marking_retirement_evidence,lodge_private.legacy_marking_keys,
    lodge_private.marking_source_provenance FROM PUBLIC;

ALTER TABLE lodge_private.sealed_requirements ADD COLUMN control_only boolean NOT NULL DEFAULT false;
ALTER TABLE lodge_private.sealed_requirements ADD COLUMN assignment_id uuid
    REFERENCES lodge_private.steward_markings(id);
ALTER TABLE lodge_private.sealed_requirements ADD CONSTRAINT sealed_control_assignment CHECK(
    control_only=(assignment_id IS NOT NULL));
DROP INDEX lodge_private.ux_sealed_requirement_active;
CREATE UNIQUE INDEX ux_sealed_requirement_active ON lodge_private.sealed_requirements
    (project_id,target_kind,target_id,operation,property_name,key_id)
    WHERE removed_at IS NULL AND NOT control_only;
CREATE UNIQUE INDEX ux_sealed_assignment_control ON lodge_private.sealed_requirements(assignment_id)
    WHERE removed_at IS NULL AND control_only;

CREATE FUNCTION lodge_private.version_marking_definition() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NEW.category IS DISTINCT FROM OLD.category THEN
        RAISE EXCEPTION 'A marking category is fixed at creation' USING ERRCODE='23514';
    END IF;
    NEW.definition_version:=OLD.definition_version+CASE WHEN
        NEW.default_operations IS DISTINCT FROM OLD.default_operations OR NEW.propagates IS DISTINCT FROM OLD.propagates
        THEN 1 ELSE 0 END;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_marking_definition_version BEFORE UPDATE ON public.access_keys
FOR EACH ROW EXECUTE FUNCTION lodge_private.version_marking_definition();

CREATE FUNCTION lodge_private.clock_marking_control() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF to_jsonb(NEW) IS DISTINCT FROM to_jsonb(OLD) THEN
        UPDATE lodge_private.sealed_requirements SET version=version+1
        WHERE control_only AND assignment_id=NEW.id AND removed_at IS NULL;
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_marking_control_changed AFTER UPDATE ON lodge_private.steward_markings
FOR EACH ROW EXECUTE FUNCTION lodge_private.clock_marking_control();
REVOKE ALL ON FUNCTION lodge_private.version_marking_definition(),lodge_private.clock_marking_control() FROM PUBLIC;
