-- A branch can add requirements to a shared logical asset without replacing
-- another instance's rule contribution. Only the combined projection is public.
CREATE TABLE lodge_private.classification_instance_effects (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    rule_id uuid NOT NULL REFERENCES public.access_rules(id) ON DELETE CASCADE,
    target_kind text NOT NULL,
    instance_id uuid NOT NULL,
    logical_asset_id uuid NOT NULL,
    operation text NOT NULL CHECK(operation IN ('read','write','export','embed','agent','aggregate')),
    property_name text NOT NULL DEFAULT '',
    tuple_id uuid NOT NULL,
    PRIMARY KEY(project_id,rule_id,target_kind,instance_id,operation,property_name),
    FOREIGN KEY(tuple_id,project_id) REFERENCES public.access_tuples(id,project_id)
);
CREATE INDEX ix_classification_instance_logical ON lodge_private.classification_instance_effects
    (project_id,target_kind,logical_asset_id,rule_id);
ALTER TABLE lodge_private.classification_instance_effects ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.classification_instance_effects FROM PUBLIC;

ALTER TABLE lodge_private.access_record_holds ADD COLUMN instance_id uuid NOT NULL
    DEFAULT '00000000-0000-0000-0000-000000000000';
ALTER TABLE lodge_private.access_record_holds DROP CONSTRAINT access_record_holds_pkey;
ALTER TABLE lodge_private.access_record_holds ADD PRIMARY KEY(project_id,target_kind,target_id,source_kind,rule_id,instance_id);
CREATE OR REPLACE FUNCTION lodge_private.hold_rule_access_record(p_project uuid,p_kind text,p_id uuid,p_rule uuid)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    INSERT INTO lodge_private.access_record_holds(project_id,target_kind,target_id,rule_id,instance_id,operations)
    SELECT p_project,p_kind,lodge_private.logical_access_target(p_project,p_kind,p_id),r.id,p_id,
        ARRAY(SELECT jsonb_array_elements_text(coalesce(r.definition->'operations',
            '["read","write","export","embed","agent","aggregate"]'::jsonb)))
    FROM public.access_rules r WHERE r.project_id=p_project AND r.id=p_rule AND r.enabled
      AND r.kind='classification' AND coalesce(r.definition->>'target','record')='record'
      AND (r.definition #> '{selector,asset_kinds}') ? p_kind
    ON CONFLICT(project_id,target_kind,target_id,source_kind,rule_id,instance_id) DO UPDATE SET operations=EXCLUDED.operations
$fn$;

CREATE FUNCTION lodge_private.project_classification_instances(p_project uuid,p_kind text,p_logical uuid,p_rule uuid)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE read_root uuid;
BEGIN
    SELECT public.lodge_combine_access_tuples(p_project,array_agg(tuple_id)) INTO read_root
    FROM lodge_private.classification_instance_effects WHERE project_id=p_project AND rule_id=p_rule
        AND target_kind=p_kind AND logical_asset_id=p_logical AND operation='read' AND property_name='';
    PERFORM public.lodge_set_access_contributions(p_project,'rule',p_rule,
        jsonb_build_array(jsonb_build_object('target_kind',p_kind,'target_id',p_logical,'tuple_id',read_root)));
    DELETE FROM lodge_private.property_rule_contributions WHERE project_id=p_project
        AND target_kind=p_kind AND target_id=p_logical AND rule_id=p_rule;
    INSERT INTO lodge_private.property_rule_contributions(project_id,target_kind,target_id,property_name,rule_id,tuple_id,original_property_names)
    SELECT p_project,p_kind,p_logical,property_name,p_rule,public.lodge_combine_access_tuples(p_project,array_agg(tuple_id)),
        lodge_private.merge_column_originals(jsonb_agg(original_property_names))
    FROM lodge_private.classification_instance_effects WHERE project_id=p_project AND rule_id=p_rule
        AND target_kind=p_kind AND logical_asset_id=p_logical AND operation='read' AND property_name<>'' GROUP BY property_name;
    IF p_kind IN ('entity','relationship','datatable') THEN
        PERFORM lodge_private.refresh_property_projection(p_project,p_kind,p_logical);
    END IF;
    DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=p_project
        AND target_kind=p_kind AND target_id=p_logical AND source_kind='rule' AND source_id=p_rule;
    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,operation,property_name,source_kind,source_id,tuple_id,original_property_names)
    SELECT p_project,p_kind,p_logical,operation,property_name,'rule',p_rule,public.lodge_combine_access_tuples(p_project,array_agg(tuple_id)),
        lodge_private.merge_column_originals(jsonb_agg(original_property_names))
    FROM lodge_private.classification_instance_effects WHERE project_id=p_project AND rule_id=p_rule
        AND target_kind=p_kind AND logical_asset_id=p_logical AND operation<>'read' GROUP BY operation,property_name;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.project_classification_instances(uuid,text,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION lodge_private.enqueue_deleted_classification_instance() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF OLD.project_id IS NOT NULL AND EXISTS(SELECT 1 FROM public.projects WHERE id=OLD.project_id) THEN
        PERFORM lodge_private.invalidate_rule_dependents(OLD.project_id,TG_ARGV[0]);
    END IF;
    IF EXISTS(SELECT 1 FROM lodge_private.classification_instance_effects
        WHERE project_id=OLD.project_id AND target_kind=TG_ARGV[0] AND instance_id=OLD.id) THEN
        PERFORM lodge_private.enqueue_record(OLD.tenant_id,OLD.project_id,TG_ARGV[0],OLD.id::text);
    END IF;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.enqueue_deleted_classification_instance() FROM PUBLIC;

-- Replace pre-operation anonymous holds with the exact rules and instances
-- whose review can release them. A full replay cannot leave an anonymous hold
-- behind or release another copy's still-pending requirement.
INSERT INTO lodge_private.access_record_holds(project_id,target_kind,target_id,rule_id,instance_id,operations)
SELECT DISTINCT h.project_id,h.target_kind,coalesce(original.logical_asset_id,h.target_id),r.id,
    coalesce(family.asset_id,h.target_id),ARRAY(SELECT jsonb_array_elements_text(coalesce(r.definition->'operations',
        '["read","write","export","embed","agent","aggregate"]'::jsonb)))
FROM lodge_private.access_record_holds h JOIN public.access_rules r ON r.project_id=h.project_id
    AND r.enabled AND r.kind='classification' AND coalesce(r.definition->>'target','record')='record'
    AND (r.definition #> '{selector,asset_kinds}') ? h.target_kind
LEFT JOIN lodge_private.asset_access_instances original ON original.project_id=h.project_id
    AND original.asset_kind=h.target_kind AND original.asset_id=h.target_id
LEFT JOIN lodge_private.asset_access_instances family ON family.project_id=h.project_id
    AND family.asset_kind=h.target_kind AND family.logical_asset_id=coalesce(original.logical_asset_id,h.target_id)
WHERE h.rule_id='00000000-0000-0000-0000-000000000000'::uuid
    AND h.instance_id='00000000-0000-0000-0000-000000000000'::uuid
ON CONFLICT(project_id,target_kind,target_id,source_kind,rule_id,instance_id) DO UPDATE SET operations=EXCLUDED.operations;
DELETE FROM lodge_private.access_record_holds WHERE rule_id='00000000-0000-0000-0000-000000000000'::uuid
    AND instance_id='00000000-0000-0000-0000-000000000000'::uuid;
