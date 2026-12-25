-- Ledgered human edits and operation writes (guarantee G3).
--
-- Profile edits, action writes and record creations are rows of
-- ontology_entity_contributions with source_asset_kind 'human_edit' or
-- 'operation'. source_asset_id and canonical_entity_id are the entity the row
-- is about, write_scope is the layer ('profile', 'action', 'create') and
-- contribution_key is the field, so the latest edit of a field replaces its
-- row and the row keeps the value, the actor and the time.
-- entity_profiles.user_overrides and action_writeback are the read-model copy
-- of these rows: lodge_ledger_user_overrides and lodge_ledger_action_writeback
-- compute them again, and writers keep the copy equal.

-- Upsert ledger entries for one entity. p_entries maps contribution_key to the
-- row's payload.
CREATE FUNCTION lodge_private.upsert_edit_ledger(p_target public.entities,p_kind text,p_scope text,
    p_extractor text,p_entries jsonb)
RETURNS void LANGUAGE sql SET search_path=pg_catalog,public,pg_temp AS $fn$
    INSERT INTO public.ontology_entity_contributions(id,created_at,updated_at,tenant_id,project_id,
        project_branch_id,source_asset_kind,source_asset_id,write_scope,contribution_key,extractor_id,
        entity_type,entity_name,entity_properties,canonical_entity_id,status,review_status)
    SELECT gen_random_uuid(),now(),now(),p_target.tenant_id,p_target.project_id,p_target.project_branch_id,
        p_kind,p_target.id,p_scope,entry.key,p_extractor,p_target.entity_type,
        left(p_target.canonical_name,512),entry.value,p_target.id,'ledgered','accepted'
    FROM jsonb_each(p_entries) entry
    ON CONFLICT ON CONSTRAINT uq_ontology_entity_contribution_scope DO UPDATE SET
        updated_at=now(),entity_type=EXCLUDED.entity_type,entity_name=EXCLUDED.entity_name,
        entity_properties=EXCLUDED.entity_properties,canonical_entity_id=EXCLUDED.canonical_entity_id,
        extractor_id=EXCLUDED.extractor_id,status=EXCLUDED.status
$fn$;

-- The ledger entries of one profile patch (the SQL twin of
-- entity_ledger.fold.override_entries).
CREATE FUNCTION lodge_private.profile_patch_entries(p_patch jsonb)
RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce(jsonb_object_agg(field.key,jsonb_build_object('value',field.value)||meta.value),'{}'::jsonb)
    FROM (
        SELECT (CASE WHEN p_patch ? 'updated_by' THEN jsonb_build_object('actor_id',p_patch->'updated_by')
                     ELSE '{}'::jsonb END
                || CASE WHEN p_patch ? 'updated_at' THEN jsonb_build_object('at',p_patch->'updated_at')
                        ELSE '{}'::jsonb END) AS value
    ) meta
    CROSS JOIN LATERAL (
        SELECT 'property:'||property.key AS key,property.value
        FROM jsonb_each(CASE WHEN jsonb_typeof(p_patch->'properties')='object'
                             THEN p_patch->'properties' ELSE '{}'::jsonb END) property
        UNION ALL
        SELECT CASE WHEN top.key IN ('display_name','summary','aliases') THEN top.key ELSE 'field:'||top.key END,
            top.value
        FROM jsonb_each(p_patch-'properties'-'updated_by'-'updated_at') top
    ) field
$fn$;

-- The ledger rows an entity answers to: its own, and, for a branch working copy,
-- those of the Main entity it was forked from (project_branch_changes records
-- the fork). A field the copy edited replaces the inherited row.
CREATE FUNCTION public.lodge_entity_ledger_rows(p_entity uuid,p_branch uuid,p_kind text,p_scope text)
RETURNS TABLE(key text,payload jsonb) LANGUAGE sql STABLE
SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT ON (c.contribution_key) c.contribution_key,c.entity_properties
    FROM public.ontology_entity_contributions c
    WHERE c.source_asset_kind=p_kind AND c.write_scope=p_scope
      AND ((c.source_asset_id=p_entity AND c.project_branch_id IS NOT DISTINCT FROM p_branch)
           OR (c.source_asset_id IN (
                   SELECT f.logical_resource_id FROM public.project_branch_changes f
                   WHERE f.branch_id=p_branch AND f.resource_kind='entity'
                     AND f.resource_id=p_entity AND f.resource_id<>f.logical_resource_id)
               AND %MAIN_C%))
    ORDER BY c.contribution_key,(c.source_asset_id=p_entity) DESC
$fn$;

-- user_overrides computed from the human-edit rows of one entity (the SQL twin
-- of entity_ledger.fold.fold_user_overrides). '{}' when the entity has none.
CREATE FUNCTION public.lodge_ledger_user_overrides(p_entity uuid,p_branch uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH ledger AS (
        SELECT * FROM public.lodge_entity_ledger_rows(p_entity,p_branch,'human_edit','profile')
    ), latest AS (
        SELECT payload FROM ledger
        ORDER BY coalesce(payload->>'at','') COLLATE "C" DESC,key COLLATE "C" DESC LIMIT 1
    )
    SELECT coalesce((SELECT jsonb_object_agg(CASE WHEN key LIKE 'field:%' THEN substr(key,7) ELSE key END,
                                              payload->'value')
                     FROM ledger WHERE key NOT LIKE 'property:%'),'{}'::jsonb)
        || coalesce((SELECT jsonb_build_object('properties',jsonb_object_agg(substr(key,10),payload->'value'))
                     FROM ledger WHERE key LIKE 'property:%' HAVING count(*)>0),'{}'::jsonb)
        || coalesce((SELECT CASE WHEN payload ? 'actor_id'
                                 THEN jsonb_build_object('updated_by',payload->'actor_id') ELSE '{}'::jsonb END
                            || CASE WHEN payload ? 'at'
                                    THEN jsonb_build_object('updated_at',payload->'at') ELSE '{}'::jsonb END
                     FROM latest),'{}'::jsonb)
$fn$;

-- action_writeback computed from the operation rows of one entity.
CREATE FUNCTION public.lodge_ledger_action_writeback(p_entity uuid,p_branch uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT coalesce((
        SELECT jsonb_build_object('properties',jsonb_object_agg(key,payload->'value'),
                                  'provenance',jsonb_object_agg(key,payload-'value'))
        FROM public.lodge_entity_ledger_rows(p_entity,p_branch,'operation','action')
        HAVING count(*)>0
    ),'{}'::jsonb)
$fn$;

REVOKE ALL ON FUNCTION public.lodge_ledger_user_overrides(uuid,uuid),
    public.lodge_ledger_action_writeback(uuid,uuid),
    public.lodge_entity_ledger_rows(uuid,uuid,text,text) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_ledger_user_overrides(uuid,uuid),
            public.lodge_ledger_action_writeback(uuid,uuid),
            public.lodge_entity_ledger_rows(uuid,uuid,text,text) TO lodge_app;
    END IF;
END
$grants$;

-- A ledger row holds the same values as the profile row that copies it, so it
-- answers to the same access: it is visible when the entity is visible to the
-- caller and the caller is not withholding a protected value of that entity
-- from itself (the rule that hides the entity's profile row). Source rows are
-- untouched by the CASE.
CREATE POLICY lodge_edit_ledger_read ON public.ontology_entity_contributions AS RESTRICTIVE FOR SELECT
USING (CASE WHEN ontology_entity_contributions.source_asset_kind IN ('human_edit','operation')
    THEN EXISTS(SELECT 1 FROM public.entities visible
                WHERE visible.id=ontology_entity_contributions.source_asset_id)
         AND ontology_entity_contributions.source_asset_id
             <> ALL(ARRAY(SELECT public.lodge_property_hidden_entities()))
    ELSE true END);

-- Existing overrides and action writes become ledger rows. A value a survivor
-- holds because activation folded it from a member (entities.fold_provenance
-- 'profile:*' entries whose hash still matches) belongs to that member's ledger
-- and is not recorded again. Re-running it adds only what is missing and never
-- replaces a row. Returns the number of rows written.
CREATE FUNCTION lodge_private.backfill_edit_ledger(p_project uuid DEFAULT NULL)
RETURNS bigint LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE written bigint:=0; step bigint;
BEGIN
    INSERT INTO public.ontology_entity_contributions(id,created_at,updated_at,tenant_id,project_id,
        project_branch_id,source_asset_kind,source_asset_id,write_scope,contribution_key,extractor_id,
        entity_type,entity_name,entity_properties,canonical_entity_id,status,review_status)
    SELECT gen_random_uuid(),now(),now(),e.tenant_id,e.project_id,e.project_branch_id,'human_edit',e.id,
        'profile',field.key,'profile_edit',e.entity_type,left(e.canonical_name,512),
        jsonb_build_object('value',field.value)
            || CASE WHEN p.user_overrides ? 'updated_by'
                    THEN jsonb_build_object('actor_id',p.user_overrides->'updated_by') ELSE '{}'::jsonb END
            || CASE WHEN p.user_overrides ? 'updated_at'
                    THEN jsonb_build_object('at',p.user_overrides->'updated_at') ELSE '{}'::jsonb END,
        e.id,'ledgered','accepted'
    FROM public.entity_profiles p
    JOIN public.entities e ON e.id=p.entity_id
    CROSS JOIN LATERAL (
        SELECT 'property:'||property.key AS key,property.value
        FROM jsonb_each(CASE WHEN jsonb_typeof(p.user_overrides->'properties')='object'
                             THEN p.user_overrides->'properties' ELSE '{}'::jsonb END) property
        WHERE NOT coalesce(e.fold_provenance->('profile:override:'||property.key)->>1
                           =md5(property.value::text),false)
        UNION ALL
        SELECT CASE WHEN top.key IN ('display_name','summary','aliases') THEN top.key ELSE 'field:'||top.key END,
            top.value
        FROM jsonb_each(p.user_overrides-'properties'-'updated_by'-'updated_at') top
        WHERE NOT (top.key='summary'
                   AND coalesce(e.fold_provenance->'profile:summary'->>1=md5(top.value::text),false))
    ) field
    WHERE jsonb_typeof(p.user_overrides)='object' AND p.user_overrides<>'{}'::jsonb
      AND (p_project IS NULL OR p.project_id=p_project)
    ON CONFLICT ON CONSTRAINT uq_ontology_entity_contribution_scope DO NOTHING;
    GET DIAGNOSTICS step=ROW_COUNT;
    written:=written+step;

    INSERT INTO public.ontology_entity_contributions(id,created_at,updated_at,tenant_id,project_id,
        project_branch_id,source_asset_kind,source_asset_id,write_scope,contribution_key,extractor_id,
        entity_type,entity_name,entity_properties,canonical_entity_id,status,review_status)
    SELECT gen_random_uuid(),now(),now(),e.tenant_id,e.project_id,e.project_branch_id,'operation',e.id,
        'action',written_property.key,'operation_writeback',e.entity_type,left(e.canonical_name,512),
        CASE WHEN jsonb_typeof(p.action_writeback->'provenance'->written_property.key)='object'
             THEN p.action_writeback->'provenance'->written_property.key ELSE '{}'::jsonb END
            || jsonb_build_object('value',written_property.value),
        e.id,'ledgered','accepted'
    FROM public.entity_profiles p
    JOIN public.entities e ON e.id=p.entity_id
    CROSS JOIN LATERAL jsonb_each(CASE WHEN jsonb_typeof(p.action_writeback->'properties')='object'
                                       THEN p.action_writeback->'properties' ELSE '{}'::jsonb END) written_property
    WHERE jsonb_typeof(p.action_writeback)='object'
      AND (p_project IS NULL OR p.project_id=p_project)
      AND NOT coalesce(e.fold_provenance->('profile:action:'||written_property.key)->>1
                       =md5(written_property.value::text),false)
    ON CONFLICT ON CONSTRAINT uq_ontology_entity_contribution_scope DO NOTHING;
    GET DIAGNOSTICS step=ROW_COUNT;
    RETURN written+step;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.backfill_edit_ledger(uuid) FROM PUBLIC;
