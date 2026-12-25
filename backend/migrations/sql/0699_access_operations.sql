-- Ordinary reads keep their single row tuple. Additional disclosure operations
-- use the same immutable tuples and materialized principal visibility.
CREATE TABLE lodge_private.operation_rule_contributions (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    target_kind text NOT NULL,
    target_id uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('write','export','embed','agent','aggregate')),
    property_name text NOT NULL DEFAULT '',
    source_kind text NOT NULL DEFAULT 'rule' CHECK (source_kind IN ('rule','copy','history','steward','lineage')),
    source_id uuid NOT NULL,
    tuple_id uuid NOT NULL,
    PRIMARY KEY (project_id,target_kind,target_id,operation,property_name,source_kind,source_id),
    FOREIGN KEY (tuple_id,project_id) REFERENCES public.access_tuples(id,project_id)
);
CREATE INDEX ix_access_operation_source ON lodge_private.operation_rule_contributions(project_id,source_id);
ALTER TABLE lodge_private.operation_rule_contributions ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION lodge_private.copy_access_operations(p_project uuid,p_kind text,p_source uuid,p_target uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source_logical uuid; target_logical uuid;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM lodge_private.history_source_state(p_kind,p_source) WHERE project_id=p_project)
       OR NOT EXISTS(SELECT 1 FROM lodge_private.history_source_state(p_kind,p_target) WHERE project_id=p_project) THEN
        RAISE EXCEPTION 'copy source or target is unavailable' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    source_logical:=lodge_private.logical_access_target(p_project,p_kind,p_source);
    target_logical:=lodge_private.logical_access_target(p_project,p_kind,p_target);
    IF source_logical=target_logical THEN RETURN; END IF;
    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
        operation,property_name,source_kind,source_id,tuple_id)
    SELECT p_project,p_kind,target_logical,operation,property_name,'copy',p_source,
        public.lodge_combine_access_tuples(p_project,array_agg(tuple_id))
    FROM lodge_private.operation_rule_contributions
    WHERE project_id=p_project AND target_kind=p_kind AND target_id=source_logical
    GROUP BY operation,property_name
    ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
    DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(p_project,
        ARRAY[operation_rule_contributions.tuple_id,EXCLUDED.tuple_id]);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.copy_access_operations(uuid,text,uuid,uuid) FROM PUBLIC;

ALTER TABLE lodge_private.access_record_holds ADD COLUMN operations text[] NOT NULL
    DEFAULT ARRAY['read','write','export','embed','agent','aggregate'];
ALTER TABLE lodge_private.access_record_holds ADD COLUMN rule_id uuid NOT NULL
    DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE lodge_private.access_record_holds DROP CONSTRAINT access_record_holds_pkey;
ALTER TABLE lodge_private.access_record_holds ADD PRIMARY KEY(project_id,target_kind,target_id,source_kind,rule_id);
CREATE INDEX ix_access_record_holds_rule ON lodge_private.access_record_holds(project_id,rule_id);

CREATE FUNCTION lodge_private.hold_rule_access_record(p_project uuid,p_kind text,p_id uuid,p_rule uuid)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    INSERT INTO lodge_private.access_record_holds(project_id,target_kind,target_id,rule_id,operations)
    SELECT p_project,p_kind,lodge_private.logical_access_target(p_project,p_kind,p_id),r.id,
        ARRAY(SELECT jsonb_array_elements_text(coalesce(r.definition->'operations',
            '["read","write","export","embed","agent","aggregate"]'::jsonb)))
    FROM public.access_rules r WHERE r.project_id=p_project AND r.id=p_rule AND r.enabled
      AND r.kind='classification' AND coalesce(r.definition->>'target','record')='record'
      AND (r.definition #> '{selector,asset_kinds}') ? p_kind
    ON CONFLICT(project_id,target_kind,target_id,source_kind,rule_id) DO UPDATE SET operations=EXCLUDED.operations
$fn$;
REVOKE ALL ON FUNCTION lodge_private.hold_rule_access_record(uuid,text,uuid,uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(p_project uuid,p_kind text,p_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule record;
BEGIN
    FOR rule IN SELECT r.id FROM public.access_rules r WHERE r.project_id=p_project AND r.enabled
        AND r.kind='classification' AND coalesce(r.definition->>'target','record')='record'
        AND (r.definition #> '{selector,asset_kinds}') ? p_kind
    LOOP
        PERFORM lodge_private.hold_rule_access_record(p_project,p_kind,p_id,rule.id);
    END LOOP;
END
$fn$;

-- Deny lists fail closed: a caller with no tenant setting is denied across
-- every tenant, matching the tenant policies that let that caller read them all.
CREATE OR REPLACE FUNCTION lodge_pending_access_projects() RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT r.project_id FROM public.access_rules r JOIN public.projects p ON p.id=r.project_id
    WHERE r.enabled AND r.kind='classification' AND r.applied_version<>r.version
      AND coalesce(r.definition->>'target','record')='record'
      AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? 'read')
      AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
$fn$;

CREATE OR REPLACE FUNCTION lodge_access_held_targets() RETURNS TABLE(kind text,id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT h.target_kind,coalesce(i.asset_id,h.target_id) FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id=h.project_id
    LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=h.project_id
        AND i.asset_kind=h.target_kind AND i.logical_asset_id=h.target_id
    WHERE 'read'=ANY(h.operations)
      AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
$fn$;

-- This receiver returns only denials about supplied IDs. Private requirement
-- rows stay unreadable to the request role. No argument supplies an identity.
CREATE FUNCTION lodge_denied_access_operations(p_project uuid,p_kind text,p_ids uuid[],p_operation text)
RETURNS TABLE(target_id uuid,property_name text) LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF p_operation IS NULL OR p_operation NOT IN ('read','write','export','embed','agent','aggregate')
       OR lodge_private.access_asset_table(p_kind) IS NULL THEN
        RAISE EXCEPTION 'unsupported access operation' USING ERRCODE='23514';
    END IF;
    IF NOT public.lodge_has_access_principal() OR NOT EXISTS (
        SELECT 1 FROM public.projects p WHERE p.id=p_project AND (p.tenant_id IS NULL OR
            p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
    ) THEN
        RETURN QUERY SELECT DISTINCT requested,''::text FROM unnest(p_ids) requested;
        RETURN;
    END IF;
    RETURN QUERY
    WITH targets AS MATERIALIZED (
        SELECT DISTINCT requested AS id,coalesce(i.logical_asset_id,requested) AS logical_id
        FROM unnest(p_ids) requested LEFT JOIN lodge_private.asset_access_instances i
          ON i.project_id=p_project AND i.asset_kind=p_kind AND i.asset_id=requested
    ), pending AS MATERIALIZED (
        SELECT EXISTS (SELECT 1 FROM public.access_rules r WHERE r.project_id=p_project
            AND r.enabled AND r.kind='classification' AND r.applied_version<>r.version
            AND coalesce(r.definition->>'target','record')='record'
            AND (r.definition #> '{selector,asset_kinds}') ? p_kind
            AND (NOT r.definition ? 'operations' OR (r.definition->'operations') ? p_operation)) AS blocked
    )
    SELECT t.id,''::text FROM targets t,pending p WHERE p.blocked OR EXISTS (
        SELECT 1 FROM lodge_private.access_record_holds h WHERE h.project_id=p_project
          AND h.target_kind=p_kind AND h.target_id=t.logical_id AND p_operation=ANY(h.operations)
    )
    UNION SELECT t.id,r.property_name FROM targets t
    JOIN lodge_private.operation_rule_contributions r ON r.project_id=p_project
        AND r.target_kind=p_kind AND r.target_id=t.logical_id AND r.operation=p_operation
    WHERE NOT EXISTS (SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project
        AND v.tuple_id=r.tuple_id AND v.principal_kind=current_setting('lodge.principal_kind',true)
        AND v.principal_id=current_setting('lodge.principal_id',true));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_denied_access_operations(uuid,text,uuid[],text) FROM PUBLIC;
DO $block$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_denied_access_operations(uuid,text,uuid[],text) TO lodge_app;
    END IF;
END
$block$;
