-- Sharing gains a second, independent audience: who may change the item.
-- "General access" keeps deciding who can see it. "Editing" adds a write-only
-- requirement on the same item, satisfied by the recipients marked as editors.
-- Both are ordinary grant rules on their own sharing dimension, applied by the
-- existing sharing_apply job. A project role still decides whether a person
-- may edit anything at all; an item editor restriction only narrows it.
ALTER TABLE lodge_private.operation_rule_contributions
    DROP CONSTRAINT operation_rule_contributions_source_kind_check;
ALTER TABLE lodge_private.operation_rule_contributions
    ADD CONSTRAINT operation_rule_contributions_source_kind_check
    CHECK (source_kind IN ('rule','copy','history','steward','lineage','direct'));

-- An editor restriction belongs to the exact item it was set on. A copy is a
-- new item its maker owns, so only data restrictions travel with copies.
CREATE OR REPLACE FUNCTION lodge_private.copy_access_operations(p_project uuid,p_kind text,p_source uuid,p_target uuid)
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source_logical uuid; target_logical uuid;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM lodge_private.history_source_state(p_kind,p_source) WHERE project_id=p_project)
       OR NOT EXISTS(SELECT 1 FROM lodge_private.history_source_state(p_kind,p_target) WHERE project_id=p_project) THEN
        RAISE EXCEPTION 'copy source or target is unavailable' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    PERFORM lodge_private.assert_complete_access_operations(p_project,p_kind,p_source,NULL);
    source_logical:=lodge_private.logical_access_target(p_project,p_kind,p_source);
    target_logical:=lodge_private.logical_access_target(p_project,p_kind,p_target);
    IF source_logical=target_logical THEN RETURN; END IF;
    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
        operation,property_name,source_kind,source_id,tuple_id)
    SELECT p_project,p_kind,target_logical,operation,property_name,'copy',p_source,
        public.lodge_combine_access_tuples(p_project,array_agg(tuple_id))
    FROM lodge_private.operation_rule_contributions
    WHERE project_id=p_project AND target_kind=p_kind AND target_id=source_logical
      AND source_kind<>'direct'
    GROUP BY operation,property_name
    ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
    DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(p_project,
        ARRAY[operation_rule_contributions.tuple_id,EXCLUDED.tuple_id]);
END
$fn$;

-- Recipient rules are recognized by their dimension. An editor rule names its
-- item's editor dimension and ends its managed_for with an edit marker, so a
-- viewer grant can never be relabelled into an editor grant or the reverse.
CREATE OR REPLACE FUNCTION lodge_private.sharing_rule_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    scope jsonb;
    dimension public.access_dimensions%ROWTYPE;
    source text;
BEGIN
    IF NEW.kind <> 'grant' THEN
        RETURN NEW;
    END IF;
    FOR scope IN SELECT value FROM jsonb_array_elements(coalesce(NEW.definition->'scopes', '[]'::jsonb)) LOOP
        SELECT * INTO dimension FROM public.access_dimensions
        WHERE id = (scope->>'dimension_id')::uuid AND project_id = NEW.project_id;
        IF NOT FOUND THEN
            CONTINUE;
        END IF;
        source := NULL;
        IF dimension.key LIKE 'sharing\_edit\_%' THEN
            source := substr(dimension.key, 14);
        ELSIF dimension.key LIKE 'sharing\_%' THEN
            source := substr(dimension.key, 9);
        ELSE
            SELECT replace(a.policy_id::text, '-', '') INTO source
            FROM lodge_private.access_retirement_sources a
            WHERE a.project_id = NEW.project_id AND a.source_kind = 'audience_policy'
              AND a.dimension_id = dimension.id
            LIMIT 1;
        END IF;
        IF source IS NULL THEN
            CONTINUE;
        END IF;
        IF NEW.managed_for IS NULL
           OR split_part(NEW.managed_for, ':', 1) NOT IN ('sharing', 'audience')
           OR replace(split_part(NEW.managed_for, ':', 2), '-', '') <> source
           OR coalesce(scope->>'whole_dimension', 'false') <> 'false'
           -- Editor rules grant only their item's editor dimension, and say so.
           OR (split_part(NEW.managed_for, ':', 1) = 'sharing'
               AND split_part(NEW.managed_for, ':', 5) IS DISTINCT FROM
                   CASE WHEN dimension.key LIKE 'sharing\_edit\_%' THEN 'edit' ELSE '' END)
           -- A recipient rule names exactly the principal its key records.
           OR (split_part(NEW.managed_for, ':', 1) = 'sharing' AND (
               split_part(NEW.managed_for, ':', 4) IS DISTINCT FROM coalesce(
                   NEW.definition#>>'{selector,principal_id}',
                   NEW.definition#>>'{selector,selector_id}')
               OR split_part(NEW.managed_for, ':', 3) IS DISTINCT FROM CASE
                   WHEN NEW.definition#>>'{selector,source}' = 'direct'
                   THEN NEW.definition#>>'{selector,principal_kind}'
                   ELSE NEW.definition#>>'{selector,source}' END)) THEN
            RAISE EXCEPTION 'Sharing recipients are managed from the item''s Share dialog'
                USING ERRCODE = '42501';
        END IF;
    END LOOP;
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_private.sharing_edit_dimension(p_project uuid,p_source uuid,
    OUT dimension_id uuid,OUT key_id uuid)
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT d.id,k.id FROM public.access_dimensions d
    JOIN public.access_keys k ON k.dimension_id=d.id AND k.value='editor'
    WHERE d.project_id=p_project AND d.key='sharing_edit_'||replace(p_source::text,'-','')
$fn$;

CREATE FUNCTION lodge_private.sharing_edit_requirement(p_project uuid,p_kind text,p_logical uuid,p_source uuid)
RETURNS uuid LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT tuple_id FROM lodge_private.operation_rule_contributions
    WHERE project_id=p_project AND target_kind=p_kind AND target_id=p_logical
      AND operation='write' AND property_name='' AND source_kind='direct' AND source_id=p_source
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.sharing_revision(p_project uuid,p_kind text,p_asset uuid)
RETURNS text LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT encode(public.digest(jsonb_build_object('source',s.source_id,
      'requirement',(SELECT tuple_id FROM public.access_requirement_contributions c
        WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=s.logical_id
          AND c.source_kind='direct' AND c.source_id=s.source_id),
      'edit_requirement',lodge_private.sharing_edit_requirement(p_project,p_kind,s.logical_id,s.source_id),
      'rules',(SELECT coalesce(jsonb_agg(jsonb_build_object('id',r.id,'definition',r.definition,
        'version',r.version,'enabled',r.enabled) ORDER BY r.id),'[]'::jsonb)
        FROM lodge_private.sharing_rules(p_project,s.source_id) r))::text,'sha256'),'hex')
    FROM lodge_private.sharing_source(p_project,p_kind,p_asset) s
$fn$;

-- general_access: 'restricted' (named recipients see it), 'project_view' (the
-- project sees it, named editors change it), 'project_edit' (the project's
-- editors change it). Each recipient is a viewer or an editor. Before an item
-- carries an editor restriction, every recipient who can see it may edit it.
CREATE OR REPLACE FUNCTION lodge_private.sharing_state(p_project uuid,p_kind text,p_asset uuid)
RETURNS jsonb LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH s AS (SELECT * FROM lodge_private.sharing_source(p_project,p_kind,p_asset)),
    flags AS (SELECT s.*,
        EXISTS(SELECT 1 FROM public.access_requirement_contributions c
          WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=s.logical_id
            AND c.source_kind='direct' AND c.source_id=s.source_id) AS restricted,
        lodge_private.sharing_edit_requirement(p_project,p_kind,s.logical_id,s.source_id) IS NOT NULL
          AS edit_restricted,
        (SELECT e.dimension_id FROM lodge_private.sharing_edit_dimension(p_project,s.source_id) e)
          AS edit_dimension
      FROM s),
    granted AS (SELECT DISTINCT CASE r.definition#>>'{selector,source}' WHEN 'direct'
          THEN r.definition#>>'{selector,principal_kind}' ELSE r.definition#>>'{selector,source}' END AS kind,
        coalesce(r.definition#>>'{selector,principal_id}',r.definition#>>'{selector,selector_id}')::uuid AS id,
        (r.definition#>>'{scopes,0,dimension_id}')::uuid IS NOT DISTINCT FROM f.edit_dimension AS edits
      FROM flags f,lodge_private.sharing_rules(p_project,f.source_id) r WHERE r.enabled),
    recipients AS (SELECT g.kind,g.id,
        CASE WHEN NOT f.edit_restricted OR bool_or(g.edits) THEN 'editor' ELSE 'viewer' END AS role
      FROM granted g,flags f
      WHERE (f.restricted AND NOT g.edits) OR (f.edit_restricted AND g.edits)
      GROUP BY g.kind,g.id,f.edit_restricted)
    SELECT jsonb_build_object(
      'general_access',CASE WHEN f.restricted THEN 'restricted'
        WHEN f.edit_restricted THEN 'project_view' ELSE 'project_edit' END,
      'restricted',f.restricted,
      'edit_restricted',f.edit_restricted,
      'revision',lodge_private.sharing_revision(p_project,p_kind,p_asset),
      'recipients',coalesce((SELECT jsonb_agg(jsonb_build_object('principal_kind',q.kind,
        'principal_id',q.id,'role',q.role,
        'label',lodge_private.sharing_principal_label(p_project,q.kind,q.id))
        ORDER BY q.kind,q.id) FROM recipients q),'[]'::jsonb),
      'latest_job_id',(SELECT w.id FROM public.access_work w WHERE w.project_id=p_project
        AND w.kind='sharing_apply' AND w.payload->>'sharing_source'=f.source_id::text
        ORDER BY w.created_at DESC,w.id DESC LIMIT 1))
    FROM flags f
$fn$;

DROP FUNCTION lodge_update_asset_sharing(uuid,text,uuid,text,boolean,jsonb);

CREATE FUNCTION lodge_update_asset_sharing(p_project uuid,p_kind text,p_asset uuid,p_revision text,
    p_general_access text,p_recipients jsonb) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE source record; recipient jsonb; tenant uuid; requirement uuid; edit_requirement uuid; rule uuid;
    job uuid; edit_dimension uuid; edit_key uuid; restricted boolean; edit_restricted boolean;
    actor uuid:=nullif(current_setting('lodge.principal_id',true),'')::uuid; selector jsonb;
    arguments text:=encode(public.digest(jsonb_build_object('general_access',p_general_access,
        'recipients',p_recipients)::text,'sha256'),'hex'); current_rule record; rule_dimension uuid; rule_values jsonb;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    PERFORM lodge_private.sharing_admit(p_project,p_kind,p_asset,'sharing.write',
        p_kind||':'||p_asset::text||':'||p_revision||':'||arguments);
    IF p_general_access IS NULL OR p_general_access NOT IN ('restricted','project_view','project_edit') THEN
        RAISE EXCEPTION 'Choose who can open this item' USING ERRCODE='23514';
    END IF;
    restricted:=p_general_access='restricted';
    edit_restricted:=p_general_access IN ('restricted','project_view');
    IF jsonb_typeof(p_recipients) IS DISTINCT FROM 'array' OR jsonb_array_length(p_recipients)>500 THEN
        RAISE EXCEPTION 'Choose at most 500 recipients' USING ERRCODE='23514';
    END IF;
    IF p_general_access='project_edit' AND jsonb_array_length(p_recipients)>0 THEN
        RAISE EXCEPTION 'Everyone with project access can already edit; remove the named people'
            USING ERRCODE='23514';
    END IF;
    IF p_revision IS DISTINCT FROM lodge_private.sharing_revision(p_project,p_kind,p_asset) THEN
        RAISE EXCEPTION 'Sharing changed; reload before saving' USING ERRCODE='23514';
    END IF;
    FOR recipient IN SELECT value FROM jsonb_array_elements(p_recipients) LOOP
        IF jsonb_typeof(recipient) IS DISTINCT FROM 'object'
          OR (SELECT count(*) FROM jsonb_object_keys(recipient))<>3
          OR NOT recipient ?& ARRAY['principal_kind','principal_id','role']
          OR recipient->>'role' NOT IN ('viewer','editor') THEN
            RAISE EXCEPTION 'Each recipient needs a person, group or role and viewer or editor access'
                USING ERRCODE='23514';
        END IF;
        IF p_general_access='project_view' AND recipient->>'role'<>'editor' THEN
            RAISE EXCEPTION 'Everyone with project access can already view; name only editors'
                USING ERRCODE='23514';
        END IF;
        IF NOT coalesce(lodge_private.sharing_principal_current(p_project,
            recipient->>'principal_kind',(recipient->>'principal_id')::uuid),false) THEN
            RAISE EXCEPTION 'Recipient is not active in this project organization' USING ERRCODE='42501';
        END IF;
    END LOOP;
    IF (SELECT count(*) FROM (SELECT DISTINCT value->>'principal_kind',value->>'principal_id'
        FROM jsonb_array_elements(p_recipients)) d)<>jsonb_array_length(p_recipients) THEN
        RAISE EXCEPTION 'Name each recipient once' USING ERRCODE='23514';
    END IF;
    SELECT * INTO source FROM lodge_private.sharing_source(p_project,p_kind,p_asset);
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    SELECT e.dimension_id,e.key_id INTO edit_dimension,edit_key
    FROM lodge_private.sharing_edit_dimension(p_project,source.source_id) e;
    IF source.dimension_id IS NULL AND edit_dimension IS NULL AND NOT edit_restricted THEN
        RETURN lodge_private.sharing_state(p_project,p_kind,p_asset);
    END IF;
    IF source.dimension_id IS NULL AND restricted THEN
        source.dimension_id:=gen_random_uuid(); source.key_id:=gen_random_uuid();
        INSERT INTO public.access_dimensions(id,tenant_id,project_id,kind,key,name)
        VALUES(source.dimension_id,tenant,p_project,'scope','sharing_'||replace(source.source_id::text,'-',''),
            'Shared recipients');
        INSERT INTO public.access_keys(id,tenant_id,project_id,dimension_id,value,name)
        VALUES(source.key_id,tenant,p_project,source.dimension_id,'admitted','Shared recipient');
    END IF;
    IF edit_dimension IS NULL AND edit_restricted THEN
        edit_dimension:=gen_random_uuid(); edit_key:=gen_random_uuid();
        INSERT INTO public.access_dimensions(id,tenant_id,project_id,kind,key,name)
        VALUES(edit_dimension,tenant,p_project,'scope','sharing_edit_'||replace(source.source_id::text,'-',''),
            'Item editors');
        INSERT INTO public.access_keys(id,tenant_id,project_id,dimension_id,value,name)
        VALUES(edit_key,tenant,p_project,edit_dimension,'editor','Item editor');
    END IF;
    IF EXISTS(SELECT 1 FROM public.access_requirement_contributions c
      JOIN public.access_tuples t ON t.id=c.tuple_id
      WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=source.logical_id
        AND c.source_kind='direct' AND c.source_id=source.source_id
        AND (t.markings<>'{}'::uuid[] OR t.scope_requirements IS DISTINCT FROM
          jsonb_build_array(jsonb_build_object('dimension_id',source.dimension_id,
            'acceptable_keys',jsonb_build_array(source.key_id)))))
      OR EXISTS(SELECT 1 FROM lodge_private.operation_rule_contributions c
      JOIN public.access_tuples t ON t.id=c.tuple_id
      WHERE c.project_id=p_project AND c.target_kind=p_kind AND c.target_id=source.logical_id
        AND c.source_kind='direct' AND c.source_id=source.source_id
        AND (c.operation<>'write' OR c.property_name<>'' OR t.markings<>'{}'::uuid[]
          OR t.scope_requirements IS DISTINCT FROM jsonb_build_array(jsonb_build_object(
            'dimension_id',edit_dimension,'acceptable_keys',jsonb_build_array(edit_key))))) THEN
        RAISE EXCEPTION 'The sharing source contains another requirement; review it first' USING ERRCODE='23514';
    END IF;
    FOR current_rule IN SELECT * FROM lodge_private.sharing_rules(p_project,source.source_id) LOOP
        rule_dimension:=(current_rule.definition#>>'{scopes,0,dimension_id}')::uuid;
        rule_values:=CASE WHEN rule_dimension=edit_dimension THEN '["editor"]'::jsonb
            ELSE '["admitted"]'::jsonb END;
        IF jsonb_array_length(current_rule.definition->'scopes') IS DISTINCT FROM 1
          OR rule_dimension IS NULL
          OR (rule_dimension IS DISTINCT FROM source.dimension_id AND rule_dimension IS DISTINCT FROM edit_dimension)
          OR current_rule.definition#>>'{scopes,0,values,source}' IS DISTINCT FROM 'constant'
          OR current_rule.definition#>'{scopes,0,values,values}' IS DISTINCT FROM rule_values
          OR coalesce(current_rule.definition#>>'{scopes,0,whole_dimension}','false')<>'false'
          OR coalesce(current_rule.definition->'clearances','[]'::jsonb)<>'[]'::jsonb THEN
            RAISE EXCEPTION 'A managed sharing rule was changed; review its policy first' USING ERRCODE='23514';
        END IF;
        DELETE FROM public.access_principal_grants WHERE project_id=p_project AND source_id=current_rule.id;
        DELETE FROM public.access_rules WHERE project_id=p_project AND id=current_rule.id;
    END LOOP;
    UPDATE public.access_work SET status=CASE WHEN status='queued' THEN 'cancelled' ELSE 'cancelling' END,
        finished_at=CASE WHEN status='queued' THEN now() ELSE NULL END
    WHERE project_id=p_project AND kind='sharing_apply' AND payload->>'sharing_source'=source.source_id::text
        AND status IN ('queued','running');
    FOR recipient IN SELECT value FROM jsonb_array_elements(p_recipients) LOOP
        selector:=CASE WHEN recipient->>'principal_kind' IN ('user','service_account','guest') THEN jsonb_build_object(
          'source','direct','principal_kind',recipient->>'principal_kind','principal_id',recipient->>'principal_id')
          ELSE jsonb_build_object('source',recipient->>'principal_kind','selector_id',recipient->>'principal_id') END;
        IF restricted THEN
            rule:=gen_random_uuid();
            INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,created_by,updated_by)
            VALUES(rule,tenant,p_project,'grant','Shared with '||lodge_private.sharing_principal_label(p_project,
                recipient->>'principal_kind',(recipient->>'principal_id')::uuid),
              jsonb_build_object('kind','grant','selector',selector,'scopes',jsonb_build_array(jsonb_build_object(
                'dimension_id',source.dimension_id,'values',jsonb_build_object('source','constant',
                'values',jsonb_build_array('admitted')))),'clearances','[]'::jsonb),
              'sharing:'||source.source_id::text||':'||(recipient->>'principal_kind')||':'||(recipient->>'principal_id'),actor,actor);
        END IF;
        IF edit_restricted AND recipient->>'role'='editor' THEN
            rule:=gen_random_uuid();
            INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,created_by,updated_by)
            VALUES(rule,tenant,p_project,'grant','Editing shared with '||lodge_private.sharing_principal_label(p_project,
                recipient->>'principal_kind',(recipient->>'principal_id')::uuid),
              jsonb_build_object('kind','grant','selector',selector,'scopes',jsonb_build_array(jsonb_build_object(
                'dimension_id',edit_dimension,'values',jsonb_build_object('source','constant',
                'values',jsonb_build_array('editor')))),'clearances','[]'::jsonb),
              'sharing:'||source.source_id::text||':'||(recipient->>'principal_kind')||':'||(recipient->>'principal_id')||':'||'edit',
              actor,actor);
        END IF;
    END LOOP;
    IF restricted THEN
        requirement:=public.lodge_intern_access_tuple(p_project,jsonb_build_array(jsonb_build_object(
            'dimension_id',source.dimension_id,'acceptable_keys',jsonb_build_array(source.key_id))),ARRAY[]::uuid[]);
    END IF;
    PERFORM public.lodge_set_access_contributions(p_project,'direct',source.source_id,jsonb_build_array(
        jsonb_build_object('target_kind',p_kind,'target_id',source.logical_id,'tuple_id',requirement)));
    DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=p_project
        AND target_kind=p_kind AND target_id=source.logical_id
        AND source_kind='direct' AND source_id=source.source_id;
    IF edit_restricted THEN
        edit_requirement:=public.lodge_intern_access_tuple(p_project,jsonb_build_array(jsonb_build_object(
            'dimension_id',edit_dimension,'acceptable_keys',jsonb_build_array(edit_key))),ARRAY[]::uuid[]);
        INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
            operation,property_name,source_kind,source_id,tuple_id)
        VALUES(p_project,p_kind,source.logical_id,'write','','direct',source.source_id,edit_requirement);
    END IF;
    IF EXISTS(SELECT 1 FROM lodge_private.sharing_rules(p_project,source.source_id)) THEN
        job:=gen_random_uuid();
        INSERT INTO public.access_work(id,tenant_id,project_id,kind,payload,requested_by)
        VALUES(job,tenant,p_project,'sharing_apply',jsonb_build_object('sharing_source',source.source_id,
            'asset_kind',p_kind,'asset_id',p_asset,
            'sharing_revision',lodge_private.sharing_revision(p_project,p_kind,p_asset)),actor);
    END IF;
    INSERT INTO lodge_private.access_sharing_decisions(project_id,source_id,target_kind,target_id,
        actor_id,previous_revision,decision)
    VALUES(p_project,source.source_id,p_kind,source.logical_id,actor,p_revision,
        lodge_private.sharing_state(p_project,p_kind,p_asset));
    RETURN lodge_private.sharing_state(p_project,p_kind,p_asset);
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.sharing_edit_dimension(uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.sharing_edit_requirement(uuid,text,uuid,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_update_asset_sharing(uuid,text,uuid,text,text,jsonb) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_update_asset_sharing(uuid,text,uuid,text,text,jsonb) TO lodge_app;
END IF; END $grant$;
