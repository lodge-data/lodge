-- migration: hot step
-- Field effects use the same independent ownership as whole-asset effects.
ALTER TABLE public.access_requirement_contributions
    DROP CONSTRAINT IF EXISTS access_requirement_contributions_property_name_check;
ALTER TABLE public.access_requirement_contributions ADD CONSTRAINT access_requirement_contributions_property_name_check
    CHECK(property_name IS NULL OR (length(property_name)>0 AND target_kind IN ('entity','relationship','datatable')));

-- migration: prepared schema
CREATE VIEW lodge_private.access_field_sources AS
    SELECT project_id,target_kind,target_id,property_name,'rule'::text AS source_kind,
        rule_id AS source_id,tuple_id FROM lodge_private.property_rule_contributions
    UNION ALL SELECT project_id,target_kind,target_id,property_name,source_kind,source_id,tuple_id
        FROM public.access_requirement_contributions WHERE property_name IS NOT NULL;
REVOKE ALL ON lodge_private.access_field_sources FROM PUBLIC;

-- These probes are source-independent. Classification mutation/retraction keeps
-- using its private rule ledger and can never withdraw a manual or copied field.
DO $combined_sources$
DECLARE signature text; definition text; before text;
BEGIN
    FOREACH signature IN ARRAY ARRAY[
        'lodge_private.project_property_values(uuid,text,uuid)',
        'lodge_private.refresh_property_projection(uuid,text,uuid)',
        'lodge_property_hidden_entities()',
        'lodge_property_hidden_relationships()',
        'lodge_aggregate_source_requirements(uuid,uuid,text,uuid)',
        'lodge_admitted_tuple_evidence(uuid,text,uuid,text,text[])'
    ] LOOP
        definition:=pg_get_functiondef(signature::regprocedure);
        IF position('lodge_private.property_rule_contributions' in definition)=0 THEN
            RAISE EXCEPTION 'Field-source probe inventory changed: %',signature;
        END IF;
        EXECUTE replace(definition,'lodge_private.property_rule_contributions','lodge_private.access_field_sources');
    END LOOP;
    -- Root replacement must preserve fields owned by the very same source ID.
    definition:=pg_get_functiondef('lodge_replace_access_contributions(uuid,text,uuid,jsonb)'::regprocedure);
    before:=definition;
    definition:=replace(definition,
        'WHERE c.project_id = p_project AND c.source_kind = p_source_kind AND c.source_id = p_source_id',
        'WHERE c.project_id = p_project AND c.source_kind = p_source_kind AND c.source_id = p_source_id AND c.property_name IS NULL');
    IF definition=before THEN RAISE EXCEPTION 'Root replacement source inventory changed'; END IF;
    before:=definition;
    definition:=replace(definition,
        'WHERE project_id = p_project AND source_kind = p_source_kind AND source_id = p_source_id;',
        'WHERE project_id = p_project AND source_kind = p_source_kind AND source_id = p_source_id AND property_name IS NULL;');
    IF definition=before THEN RAISE EXCEPTION 'Root replacement delete inventory changed'; END IF;
    EXECUTE definition;
END
$combined_sources$;

-- A configured field remains protected when a previously absent value is first
-- written. Reading only existing protected-value rows would miss that case.
CREATE OR REPLACE FUNCTION lodge_private.protect_property_write() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE protected record; kind text:=CASE TG_TABLE_NAME WHEN 'entities' THEN 'entity' ELSE 'relationship' END;
    logical_id uuid; summary_required uuid;
BEGIN
    logical_id:=lodge_private.logical_access_target(NEW.project_id,kind,NEW.id);
    FOR protected IN WITH existing AS (
        SELECT property_name,access_tuple_id FROM public.entity_restricted_properties
        WHERE project_id=NEW.project_id AND (entity_id=NEW.id OR relationship_id=NEW.id)
    ) SELECT * FROM existing UNION ALL
        SELECT r.property_name,public.lodge_combine_access_tuples(NEW.project_id,array_agg(r.tuple_id))
        FROM lodge_private.access_field_sources r WHERE r.project_id=NEW.project_id
            AND r.target_kind=kind AND r.target_id=logical_id
            AND NOT EXISTS(SELECT 1 FROM existing e WHERE e.property_name=r.property_name)
        GROUP BY r.property_name
    LOOP
        IF NOT coalesce((NEW.properties::jsonb) ? protected.property_name,false) THEN CONTINUE; END IF;
        IF NOT EXISTS(SELECT 1 FROM lodge_private.access_field_sources r WHERE r.project_id=NEW.project_id
            AND r.target_kind=kind AND r.target_id=logical_id AND r.property_name=protected.property_name) THEN CONTINUE; END IF;
        IF NOT lodge_private.history_caller_can_read(NEW.project_id,NEW.tenant_id,protected.access_tuple_id) THEN
            RAISE EXCEPTION 'not permitted to change this property' USING ERRCODE='42501';
        END IF;
        INSERT INTO public.entity_restricted_properties(project_id,tenant_id,entity_id,relationship_id,
            property_name,value,access_tuple_id)
        VALUES(NEW.project_id,NEW.tenant_id,CASE WHEN kind='entity' THEN NEW.id END,
            CASE WHEN kind='relationship' THEN NEW.id END,protected.property_name,
            (NEW.properties::jsonb)->protected.property_name,protected.access_tuple_id)
        ON CONFLICT(entity_id,relationship_id,property_name) DO UPDATE SET value=EXCLUDED.value,
            access_tuple_id=EXCLUDED.access_tuple_id
        WHERE (entity_restricted_properties.value,entity_restricted_properties.access_tuple_id)
            IS DISTINCT FROM (EXCLUDED.value,EXCLUDED.access_tuple_id);
        NEW.properties:=(NEW.properties::jsonb)-protected.property_name;
    END LOOP;
    IF kind='entity' THEN
      IF NEW.context_summary<>'' THEN
        SELECT public.lodge_combine_access_tuples(NEW.project_id,array_agg(tuple_id)) INTO summary_required
            FROM lodge_private.access_field_sources WHERE project_id=NEW.project_id
                AND target_kind=kind AND target_id=logical_id;
        IF summary_required IS NOT NULL THEN
            IF NOT lodge_private.history_caller_can_read(NEW.project_id,NEW.tenant_id,summary_required) THEN
                RAISE EXCEPTION 'not permitted to change this summary' USING ERRCODE='42501';
            END IF;
            INSERT INTO public.entity_restricted_properties(project_id,tenant_id,entity_id,
                property_name,value,access_tuple_id)
            VALUES(NEW.project_id,NEW.tenant_id,NEW.id,'__lodge_context_summary__',to_jsonb(NEW.context_summary),summary_required)
            ON CONFLICT(entity_id,relationship_id,property_name) DO UPDATE SET value=EXCLUDED.value,
                access_tuple_id=EXCLUDED.access_tuple_id
            WHERE (entity_restricted_properties.value,entity_restricted_properties.access_tuple_id)
                IS DISTINCT FROM (EXCLUDED.value,EXCLUDED.access_tuple_id);
            NEW.context_summary:='';
        END IF;
      END IF;
    END IF;
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_private.restore_access_field_sources() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE kind text:=TG_ARGV[0]; logical_id uuid;
BEGIN
    logical_id:=lodge_private.logical_access_target(NEW.project_id,kind,NEW.id);
    IF EXISTS(SELECT 1 FROM lodge_private.access_field_sources WHERE project_id=NEW.project_id
        AND target_kind=kind AND target_id=logical_id) THEN
        PERFORM lodge_private.refresh_property_projection(NEW.project_id,kind,logical_id);
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER zzz_lodge_restore_field_sources AFTER INSERT ON public.entities
    FOR EACH ROW EXECUTE FUNCTION lodge_private.restore_access_field_sources('entity');
CREATE TRIGGER zzz_lodge_restore_field_sources AFTER INSERT ON public.entity_relationships
    FOR EACH ROW EXECUTE FUNCTION lodge_private.restore_access_field_sources('relationship');
CREATE TRIGGER zzz_lodge_restore_field_sources AFTER INSERT ON public.data_tables
    FOR EACH ROW EXECUTE FUNCTION lodge_private.restore_access_field_sources('datatable');

CREATE FUNCTION lodge_private.refresh_access_field_source() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed record;
BEGIN
    FOR changed IN SELECT DISTINCT project_id,target_kind,target_id FROM (
        SELECT (to_jsonb(OLD)->>'project_id')::uuid AS project_id,to_jsonb(OLD)->>'target_kind' AS target_kind,
            (to_jsonb(OLD)->>'target_id')::uuid AS target_id
            WHERE TG_OP<>'INSERT' AND to_jsonb(OLD)->>'property_name' IS NOT NULL
        UNION SELECT (to_jsonb(NEW)->>'project_id')::uuid,to_jsonb(NEW)->>'target_kind',
            (to_jsonb(NEW)->>'target_id')::uuid
            WHERE TG_OP<>'DELETE' AND to_jsonb(NEW)->>'property_name' IS NOT NULL
    ) targets WHERE EXISTS(SELECT 1 FROM public.projects WHERE id=targets.project_id)
    LOOP
        PERFORM lodge_private.refresh_property_projection(changed.project_id,changed.target_kind,changed.target_id);
    END LOOP;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_access_field_source AFTER INSERT OR UPDATE OR DELETE
ON public.access_requirement_contributions FOR EACH ROW EXECUTE FUNCTION lodge_private.refresh_access_field_source();

CREATE FUNCTION lodge_private.set_access_field_contribution(p_project uuid,p_source_kind text,p_source uuid,
    p_kind text,p_target uuid,p_property text,p_tuple uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE logical_id uuid; source_table text:=lodge_private.access_asset_table(p_kind); target_exists boolean;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM pg_roles actor WHERE actor.rolname=current_user AND
        (actor.rolsuper OR actor.rolbypassrls OR actor.oid=(SELECT relowner FROM pg_class
            WHERE oid='public.access_requirement_contributions'::regclass)))
        OR p_kind NOT IN ('entity','relationship','datatable')
        OR p_source_kind NOT IN ('direct','lineage','history','relationship') OR p_source IS NULL
        OR p_property IS NULL OR length(p_property)=0 OR p_target IS NULL THEN
        RAISE EXCEPTION 'Exact owner field-contribution admission required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    IF p_tuple IS NOT NULL AND NOT EXISTS(SELECT 1 FROM public.access_tuples WHERE id=p_tuple AND project_id=p_project) THEN
        RAISE EXCEPTION 'Field requirement is outside this project' USING ERRCODE='42501';
    END IF;
    logical_id:=lodge_private.logical_access_target(p_project,p_kind,p_target);
    IF p_kind='datatable' THEN p_property:=lower(p_property); END IF;
    EXECUTE format('SELECT EXISTS(SELECT 1 FROM public.%I WHERE project_id=$1 AND (id=$2 OR id IN '
        '(SELECT asset_id FROM lodge_private.asset_access_instances WHERE project_id=$1 AND asset_kind=$3 '
        'AND logical_asset_id=$2)))',source_table) INTO target_exists USING p_project,logical_id,p_kind;
    IF NOT target_exists AND p_tuple IS NOT NULL THEN
        RAISE EXCEPTION 'Field target is outside this project' USING ERRCODE='42501';
    END IF;
    IF p_tuple IS NULL THEN
        DELETE FROM public.access_requirement_contributions WHERE project_id=p_project AND target_kind=p_kind
            AND target_id=logical_id AND property_name=p_property AND source_kind=p_source_kind AND source_id=p_source;
    ELSE
        INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,
            property_name,source_kind,source_id,tuple_id)
        SELECT tenant_id,id,p_kind,logical_id,p_property,p_source_kind,p_source,p_tuple
            FROM public.projects WHERE id=p_project
        ON CONFLICT(project_id,target_kind,target_id,property_name,source_kind,source_id)
        DO UPDATE SET tuple_id=EXCLUDED.tuple_id;
    END IF;
END
$fn$;

-- A seal owns a direct field source rather than pretending to be a rule.
DO $sealed_field_capture$
DECLARE definition text; before text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.capture_sealed_requirement()'::regprocedure);
    before:=definition;
    definition:=replace(definition,
        'property_name:=CASE WHEN TG_TABLE_NAME=''access_requirement_contributions'' THEN '''' ELSE NEW.property_name END;',
        'property_name:=coalesce(NEW.property_name,'''');');
    IF definition=before THEN RAISE EXCEPTION 'Sealed property-name inventory changed'; END IF;
    before:=definition;
    definition:=replace(definition,
        'INSERT INTO lodge_private.property_rule_contributions(project_id,target_kind,target_id,property_name,rule_id,tuple_id)
            VALUES(NEW.project_id,NEW.target_kind,NEW.target_id,property_name,floor,required);',
        'INSERT INTO public.access_requirement_contributions(tenant_id,project_id,target_kind,target_id,property_name,source_kind,source_id,tuple_id)
            SELECT tenant_id,id,NEW.target_kind,NEW.target_id,property_name,''direct'',floor,required
            FROM public.projects WHERE id=NEW.project_id;');
    IF definition=before THEN RAISE EXCEPTION 'Sealed field insertion inventory changed'; END IF;
    EXECUTE definition;
    definition:=pg_get_functiondef('lodge_private.publish_sealed_removal(uuid,integer)'::regprocedure);
    before:=definition;
    definition:=replace(definition,
        'DELETE FROM lodge_private.property_rule_contributions WHERE project_id=saved.project_id
            AND target_kind=saved.target_kind AND target_id=saved.target_id AND rule_id=floor;',
        'PERFORM lodge_private.set_access_field_contribution(saved.project_id,''direct'',floor,
            saved.target_kind,saved.target_id,saved.property_name,NULL);');
    IF definition=before THEN RAISE EXCEPTION 'Sealed field removal inventory changed'; END IF;
    EXECUTE definition;
END
$sealed_field_capture$;

-- Moving the old seal row is safe only while the exact independent canonical
-- replacement already exists. Every actual seal removal still needs dual approval.
CREATE OR REPLACE FUNCTION lodge_private.guard_sealed_projection() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source uuid;
BEGIN
    source:=coalesce((to_jsonb(OLD)->>'rule_id')::uuid,(to_jsonb(OLD)->>'source_id')::uuid);
    IF EXISTS(SELECT 1 FROM lodge_private.sealed_requirements WHERE id=source AND removed_at IS NULL)
       AND EXISTS(SELECT 1 FROM public.projects WHERE id=OLD.project_id)
       AND NOT (TG_OP='DELETE' AND TG_TABLE_SCHEMA='lodge_private' AND TG_TABLE_NAME='property_rule_contributions'
           AND EXISTS(SELECT 1 FROM public.access_requirement_contributions c
               WHERE c.project_id=OLD.project_id AND c.target_kind=OLD.target_kind AND c.target_id=OLD.target_id
                   AND c.property_name=OLD.property_name AND c.source_kind='direct' AND c.source_id=source
                   AND c.tuple_id=OLD.tuple_id)) THEN
        RAISE EXCEPTION 'Two current authenticated approvals are required to remove a seal' USING ERRCODE='42501';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END
$fn$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA lodge_private FROM PUBLIC;
