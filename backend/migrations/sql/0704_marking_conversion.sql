SET LOCAL TIME ZONE 'UTC';
CREATE FUNCTION lodge_private.import_marking_clearance(p_project uuid,p_key uuid,p_old jsonb)
RETURNS uuid LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE identifier uuid:=gen_random_uuid(); tenant uuid; kind text; holder uuid; selector jsonb; person uuid;
BEGIN
    SELECT tenant_id INTO tenant FROM public.projects WHERE id=p_project;
    kind:=CASE WHEN p_old->>'user_id' IS NOT NULL THEN 'user' ELSE 'group' END;
    holder:=coalesce(p_old->>'user_id',p_old->>'group_id')::uuid;
    IF NOT lodge_private.marking_holder_valid(p_project,kind,holder) THEN
        RAISE EXCEPTION 'Saved marking clearance has foreign ownership' USING ERRCODE='23514';
    END IF;
    selector:=CASE kind WHEN 'user' THEN jsonb_build_object('source','direct','principal_kind','user','principal_id',holder)
        ELSE jsonb_build_object('source','group','selector_id',holder) END;
    INSERT INTO public.access_rules(id,tenant_id,project_id,kind,name,definition,managed_for,applied_version,created_by,updated_by)
    VALUES(identifier,tenant,p_project,'grant','Imported marking clearance '||identifier::text,jsonb_build_object('kind','grant',
        'selector',selector,'scopes','[]'::jsonb,'clearances',jsonb_build_array(p_key)),
        'marking-clearance:'||p_key::text||':'||kind||':'||holder::text,1,
        (p_old->>'approved_by')::uuid,(p_old->>'approved_by')::uuid);
    FOR person IN SELECT u.id FROM public.users u WHERE u.is_active
        AND (u.tenant_id IS NOT DISTINCT FROM tenant OR (u.is_admin AND u.tenant_id IS NULL))
        AND ((kind='user' AND u.id=holder) OR (kind='group' AND EXISTS(
            SELECT 1 FROM public.group_members gm JOIN public.groups g ON g.id=gm.group_id
            WHERE gm.user_id=u.id AND gm.group_id=holder AND g.tenant_id IS NOT DISTINCT FROM tenant
                AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM tenant))))
    LOOP
        INSERT INTO public.access_principal_grants(tenant_id,project_id,principal_kind,principal_id,key_id,source_kind,source_id)
        VALUES(tenant,p_project,'user',person::text,p_key,CASE kind WHEN 'group' THEN 'group' ELSE 'direct' END,identifier);
    END LOOP;
    INSERT INTO lodge_private.marking_retirement_evidence(project_id,source_kind,source_id,source_snapshot,canonical_id)
    VALUES(p_project,'clearance:'||p_key::text,(p_old->>'id')::uuid,p_old,identifier);
    RETURN identifier;
END
$fn$;

DO $vocabulary$
DECLARE m public.access_markings%ROWTYPE; project record; authority record; eligibility record;
    dimension uuid; plain uuid; sealed uuid; key uuid; identifier uuid; holder uuid; kind text; operations text[];
BEGIN
    LOCK TABLE public.access_markings,public.access_marking_authorities,
        public.access_marking_eligibilities,public.access_marking_assignments IN SHARE MODE;
    INSERT INTO lodge_private.marking_retirement_evidence(source_kind,source_id,source_snapshot)
    SELECT 'authority',id,to_jsonb(a) FROM public.access_marking_authorities a;
    INSERT INTO lodge_private.marking_retirement_evidence(source_kind,source_id,source_snapshot)
    SELECT 'clearance',id,to_jsonb(e) FROM public.access_marking_eligibilities e;
    FOR m IN SELECT * FROM public.access_markings ORDER BY id LOOP
        INSERT INTO lodge_private.marking_retirement_evidence(source_kind,source_id,source_snapshot)
        VALUES('vocabulary',m.id,to_jsonb(m));
        SELECT coalesce(array_agg(op ORDER BY op),'{}'::text[]) INTO operations FROM (
            VALUES('read',m.blocks_read),('export',m.blocks_export),('embed',m.blocks_embed),
                ('agent',m.blocks_agent),('aggregate',m.blocks_aggregate)) flags(op,blocked) WHERE blocked;
        FOR project IN SELECT id,tenant_id FROM public.projects WHERE tenant_id IS NOT DISTINCT FROM m.tenant_id ORDER BY id LOOP
            PERFORM pg_advisory_xact_lock(hashtextextended(project.id::text,1963));
            dimension:=gen_random_uuid(); plain:=gen_random_uuid(); sealed:=gen_random_uuid();
            INSERT INTO public.access_dimensions(id,tenant_id,project_id,kind,key,name,case_sensitive)
            VALUES(dimension,project.tenant_id,project.id,'marking','legacy_marking_'||replace(m.id::text,'-',''),m.display_name,true);
            INSERT INTO public.access_keys(id,tenant_id,project_id,dimension_id,value,name,sealed,default_operations,
                category,description,definition_version,propagates,created_at,updated_at)
            VALUES(plain,project.tenant_id,project.id,dimension,m.code,m.display_name,false,operations,
                    m.kind,m.description,m.version,m.propagates,m.created_at,m.updated_at),
                (sealed,project.tenant_id,project.id,dimension,m.code||' [sealed]',m.display_name,true,operations,
                    m.kind,m.description,m.version,m.propagates,m.created_at,m.updated_at);
            INSERT INTO lodge_private.legacy_marking_keys(project_id,marking_id,dimension_id,plain_key,sealed_key,column_key)
            VALUES(project.id,m.id,dimension,plain,sealed,CASE WHEN m.sealed_by_default THEN sealed ELSE plain END);
            INSERT INTO lodge_private.marking_retirement_evidence(project_id,source_kind,source_id,source_snapshot,canonical_id)
            VALUES(project.id,'vocabulary',m.id,to_jsonb(m),dimension);
            FOR authority IN SELECT * FROM public.access_marking_authorities WHERE marking_id=m.id ORDER BY id LOOP
                kind:=CASE WHEN authority.user_id IS NULL THEN 'group' ELSE 'user' END;
                holder:=coalesce(authority.user_id,authority.group_id);
                IF authority.tenant_id IS DISTINCT FROM m.tenant_id
                    OR NOT lodge_private.marking_holder_valid(project.id,kind,holder) THEN
                    RAISE EXCEPTION 'Saved marking authority has foreign ownership' USING ERRCODE='23514';
                END IF;
                FOREACH key IN ARRAY ARRAY[plain,sealed] LOOP
                    INSERT INTO public.access_key_authorities(tenant_id,project_id,dimension_id,key_id,holder_kind,holder_id,
                        may_grant,may_assign,may_remove,created_by,created_at)
                    VALUES(project.tenant_id,project.id,dimension,key,kind,holder,authority.may_grant,authority.may_assign,
                        authority.may_remove,authority.granted_by,authority.created_at) RETURNING id INTO identifier;
                    INSERT INTO lodge_private.marking_retirement_evidence(project_id,source_kind,source_id,source_snapshot,canonical_id)
                    VALUES(project.id,'authority:'||key::text,authority.id,to_jsonb(authority),identifier);
                END LOOP;
            END LOOP;
            FOR eligibility IN SELECT * FROM public.access_marking_eligibilities WHERE marking_id=m.id ORDER BY id LOOP
                IF eligibility.tenant_id IS DISTINCT FROM m.tenant_id THEN
                    RAISE EXCEPTION 'Saved marking clearance tenant is inconsistent' USING ERRCODE='23514';
                END IF;
                PERFORM lodge_private.import_marking_clearance(project.id,plain,to_jsonb(eligibility));
                PERFORM lodge_private.import_marking_clearance(project.id,sealed,to_jsonb(eligibility));
            END LOOP;
        END LOOP;
    END LOOP;
END
$vocabulary$;

-- Register all assignments before any projection, so a robot source can prove
-- its actual parent and edge even when their UUID sort order is different.
DO $assignments$
DECLARE a public.access_marking_assignments%ROWTYPE; source_project uuid; logical uuid;
    key uuid; operations text[]; property text; source record; required uuid; floor record;
BEGIN
    FOR a IN SELECT * FROM public.access_marking_assignments ORDER BY id LOOP
        IF NOT EXISTS(SELECT 1 FROM public.access_markings m WHERE m.id=a.marking_id
            AND m.tenant_id IS NOT DISTINCT FROM a.tenant_id) THEN
            RAISE EXCEPTION 'Saved marking assignment tenant is inconsistent' USING ERRCODE='23514';
        END IF;
        source_project:=lodge_private.marking_target_project(a.target_kind,a.target_id,a.tenant_id);
        SELECT CASE WHEN a.sealed THEN sealed_key ELSE plain_key END INTO STRICT key
        FROM lodge_private.legacy_marking_keys WHERE project_id=source_project AND marking_id=a.marking_id;
        SELECT default_operations INTO operations FROM public.access_keys WHERE id=key;
        logical:=lodge_private.logical_access_target(source_project,a.target_kind,a.target_id);
        property:=CASE WHEN a.target_kind='datatable' THEN lower(coalesce(a.property_name,'')) ELSE coalesce(a.property_name,'') END;
        INSERT INTO lodge_private.steward_markings(id,project_id,key_id,target_kind,target_id,property_name,
            operations,assigned_by,created_at)
        VALUES(a.id,source_project,key,a.target_kind,logical,property,operations,a.assigned_by,a.created_at);
        INSERT INTO lodge_private.marking_source_provenance(source_id,marking_id,origin,parent_source_id,
            source_edge_id,original_property_name,original_snapshot)
        VALUES(a.id,a.marking_id,a.origin,a.parent_assignment_id,a.source_edge_id,a.property_name,
            to_jsonb(a)||jsonb_build_object('parent_assignment',(SELECT to_jsonb(p) FROM public.access_marking_assignments p
                WHERE p.id=a.parent_assignment_id),'edge',(SELECT to_jsonb(e) FROM public.asset_edges e WHERE e.id=a.source_edge_id)));
        INSERT INTO lodge_private.marking_retirement_evidence(project_id,source_kind,source_id,source_snapshot,canonical_id)
        VALUES(source_project,'assignment',a.id,to_jsonb(a),a.id);
    END LOOP;
    -- Establish the complete historical chain before withdrawing any disabled
    -- propagation source. A child must not lose proof because its parent sorted first.
    UPDATE lodge_private.marking_source_provenance p
    SET root_source_id=lodge_private.marking_original_source(p.source_id);
    FOR source IN SELECT p.source_id FROM lodge_private.marking_source_provenance p
        WHERE p.origin IN ('inherited','derived','reconciled') LOOP
        IF lodge_private.robot_marking_source_current(source.source_id,false) THEN
            UPDATE lodge_private.marking_source_provenance SET verified_at=clock_timestamp() WHERE source_id=source.source_id;
        END IF;
    END LOOP;
    FOR source IN SELECT current_source.*,p.origin,p.original_property_name,p.verified_at FROM lodge_private.steward_markings current_source
        JOIN lodge_private.marking_source_provenance p ON p.source_id=current_source.id ORDER BY current_source.id LOOP
        IF source.origin IN ('inherited','derived','reconciled')
            AND source.verified_at IS NULL THEN
            IF cardinality(source.operations)>0 THEN
                INSERT INTO lodge_private.access_record_holds(project_id,target_kind,target_id,source_kind,rule_id,instance_id,operations)
                VALUES(source.project_id,source.target_kind,source.target_id,'maintenance',source.id,
                    '00000000-0000-0000-0000-000000000000',source.operations);
            END IF;
            PERFORM lodge_private.capture_marking_control(source.id,true);
        ELSIF source.origin IN ('inherited','derived','reconciled') AND NOT lodge_private.robot_marking_source_current(source.id) THEN
            PERFORM lodge_private.retract_marking_source(source.id);
        ELSE
            PERFORM lodge_private.project_steward_marking(source.id,true);
            PERFORM lodge_private.capture_marking_control(source.id);
            IF source.target_kind='datatable' AND source.property_name<>'' THEN
                UPDATE public.access_requirement_contributions SET original_property_names=ARRAY[source.original_property_name]
                    WHERE project_id=source.project_id AND source_kind='direct' AND source_id=source.id
                        AND property_name=source.property_name;
                UPDATE lodge_private.operation_rule_contributions SET original_property_names=ARRAY[source.original_property_name]
                    WHERE project_id=source.project_id AND source_kind='steward' AND source_id=source.id AND property_name<>'';
            END IF;
        END IF;
    END LOOP;
END
$assignments$;

-- A schema label was enforced by the table reader regardless of the vocabulary's
-- blocks_read flag. Preserve that actual read restriction and the original bytes.
DO $columns$
DECLARE t record; column_value jsonb; reference text; legacy uuid; key uuid; source uuid; requirement uuid;
    logical uuid; property text; floor record;
BEGIN
    FOR t IN SELECT * FROM public.data_tables WHERE jsonb_path_exists(columns::jsonb,
        '$[*].access_markings[*]') ORDER BY id LOOP
        logical:=lodge_private.logical_access_target(t.project_id,'datatable',t.id);
        FOR column_value IN SELECT value FROM jsonb_array_elements(t.columns::jsonb) LOOP
            FOR reference IN SELECT value FROM jsonb_array_elements_text(coalesce(column_value->'access_markings','[]'::jsonb)) LOOP
                IF coalesce(column_value->>'name','')='' THEN
                    RAISE EXCEPTION 'Saved column marking has no exact column name' USING ERRCODE='23514';
                END IF;
                BEGIN legacy:=reference::uuid;
                EXCEPTION WHEN invalid_text_representation THEN
                    RAISE EXCEPTION 'Saved column marking UUID is malformed' USING ERRCODE='23514';
                END;
                SELECT column_key INTO key FROM lodge_private.legacy_marking_keys
                    WHERE project_id=t.project_id AND marking_id=legacy;
                IF key IS NULL THEN
                    IF EXISTS(SELECT 1 FROM public.access_keys k JOIN public.access_dimensions d ON d.id=k.dimension_id
                        WHERE k.id=legacy AND k.project_id=t.project_id AND d.kind='marking') THEN CONTINUE; END IF;
                    RAISE EXCEPTION 'Saved column marking has no same-project vocabulary mapping' USING ERRCODE='23514';
                END IF;
                source:=gen_random_uuid(); property:=lower(column_value->>'name');
                INSERT INTO lodge_private.steward_markings(id,project_id,key_id,target_kind,target_id,property_name,operations,assigned_by)
                VALUES(source,t.project_id,key,'datatable',logical,property,ARRAY['read'],NULL);
                INSERT INTO lodge_private.marking_source_provenance(source_id,marking_id,origin,original_property_name,original_snapshot)
                VALUES(source,legacy,'column',column_value->>'name',jsonb_build_object('table',to_jsonb(t),'column',column_value,'marking_id',legacy));
                PERFORM lodge_private.project_steward_marking(source,true);
                UPDATE public.access_requirement_contributions SET original_property_names=ARRAY[column_value->>'name']
                WHERE project_id=t.project_id AND source_kind='direct' AND source_id=source AND property_name=property;
                FOR floor IN SELECT id FROM lodge_private.sealed_requirements WHERE project_id=t.project_id
                    AND target_kind='datatable' AND target_id=logical AND property_name=property AND key_id=key
                    AND removed_at IS NULL AND NOT control_only LOOP
                    UPDATE public.access_requirement_contributions SET original_property_names=ARRAY(
                        SELECT DISTINCT unnest(coalesce(original_property_names,'{}'::text[])||ARRAY[column_value->>'name']))
                    WHERE project_id=t.project_id AND source_kind='direct' AND source_id=floor.id AND property_name=property;
                END LOOP;
                INSERT INTO lodge_private.marking_retirement_evidence(project_id,source_kind,source_id,source_snapshot,canonical_id)
                VALUES(t.project_id,'column',source,jsonb_build_object('table',to_jsonb(t),'column',column_value,'marking_id',legacy),source);
            END LOOP;
        END LOOP;
    END LOOP;
END
$columns$;
DROP FUNCTION lodge_private.import_marking_clearance(uuid,uuid,jsonb);
