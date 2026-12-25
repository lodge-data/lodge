-- Complete private evidence of every converted legacy access row. The legacy
-- tables can be dropped later without losing the original decisions.
-- Evidence survives deletion of its project or rule and cannot be edited.
CREATE TABLE lodge_private.legacy_access_sources (
    source_table text NOT NULL,
    source_id uuid NOT NULL,
    revision text NOT NULL CHECK (revision IN ('0705','0706')),
    tenant_id uuid,
    project_id uuid,
    source_snapshot jsonb NOT NULL,
    snapshot_digest text NOT NULL,
    migrated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (source_table, source_id)
);
CREATE INDEX ix_legacy_access_sources_project ON lodge_private.legacy_access_sources(project_id);

-- Which canonical rule each conversion created, and from which original rows.
CREATE TABLE lodge_private.legacy_access_rules (
    rule_id uuid PRIMARY KEY,
    revision text NOT NULL CHECK (revision IN ('0705','0706')),
    tenant_id uuid,
    project_id uuid NOT NULL,
    purpose text NOT NULL,
    original_definition jsonb NOT NULL,
    sources jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_legacy_access_rules_project ON lodge_private.legacy_access_rules(project_id);

-- One row per converted project. A re-run skips converted projects.
CREATE TABLE lodge_private.legacy_access_conversions (
    revision text NOT NULL CHECK (revision IN ('0705','0706')),
    project_id uuid NOT NULL,
    tenant_id uuid,
    dimension_id uuid,
    converted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (revision, project_id)
);

ALTER TABLE lodge_private.legacy_access_sources ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.legacy_access_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE lodge_private.legacy_access_conversions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.legacy_access_sources FROM PUBLIC;
REVOKE ALL ON lodge_private.legacy_access_rules FROM PUBLIC;
REVOKE ALL ON lodge_private.legacy_access_conversions FROM PUBLIC;

CREATE FUNCTION lodge_private.guard_legacy_access_evidence() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    RAISE EXCEPTION 'Converted legacy access evidence is immutable' USING ERRCODE='23514';
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.guard_legacy_access_evidence() FROM PUBLIC;
CREATE TRIGGER lodge_legacy_access_sources_immutable
BEFORE UPDATE OR DELETE ON lodge_private.legacy_access_sources
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_legacy_access_evidence();
CREATE TRIGGER lodge_legacy_access_rules_immutable
BEFORE UPDATE OR DELETE ON lodge_private.legacy_access_rules
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_legacy_access_evidence();
CREATE TRIGGER lodge_legacy_access_conversions_immutable
BEFORE UPDATE OR DELETE ON lodge_private.legacy_access_conversions
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_legacy_access_evidence();
