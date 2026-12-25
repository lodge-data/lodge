-- A value released on a merged-away entity reaches its survivor.
-- Activation folds members' public properties onto the survivor once. A
-- protected member value is read through until its rule is withdrawn, and
-- withdrawal writes it back to the member's own row, past that fold. Without
-- this step the released value would be shown on neither entity a reader
-- opens. The released names gap-fill the survivor under the merge fold rule:
-- the member has no record requirement or exactly the survivor's, the
-- survivor's own value (public or protected) wins, and the survivor is then
-- re-projected so its own property rules still apply.
CREATE FUNCTION lodge_private.fold_released_member_values(p_project uuid,p_member uuid,p_names text[])
RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE member public.entities; target record; fill jsonb;
BEGIN
    IF coalesce(cardinality(p_names),0)=0 THEN RETURN; END IF;
    SELECT * INTO member FROM public.entities WHERE id=p_member AND project_id=p_project;
    IF NOT FOUND THEN RETURN; END IF;
    -- Main's active revision writes Main's survivors and a branch's active
    -- revision writes that branch's own rows, never a Main row it inherits.
    FOR target IN
        SELECT survivor.id, survivor.properties::jsonb AS properties
        FROM (
            SELECT p.active_entity_graph_revision_id AS revision_id, NULL::uuid AS branch_id
            FROM public.projects p WHERE p.id=p_project
              AND p.active_entity_graph_revision_id IS NOT NULL
            UNION ALL
            SELECT b.active_entity_graph_revision_id, b.id
            FROM public.project_branches b WHERE b.project_id=p_project
              AND b.active_entity_graph_revision_id IS NOT NULL
        ) active
        JOIN public.entity_graph_effective_memberships m
          ON m.revision_id=active.revision_id AND m.member_entity_id=p_member
        JOIN public.entities survivor
          ON survivor.id=m.canonical_entity_id AND survivor.project_id=p_project
         AND survivor.project_branch_id IS NOT DISTINCT FROM active.branch_id
        WHERE m.canonical_entity_id<>p_member
          AND (member.access_tuple_id IS NULL
               OR member.access_tuple_id=survivor.access_tuple_id)
        ORDER BY survivor.id
        FOR UPDATE OF survivor
    LOOP
        SELECT jsonb_object_agg(name, member.properties::jsonb->name) INTO fill
        FROM unnest(p_names) name
        WHERE member.properties::jsonb ? name
          AND member.properties::jsonb->name NOT IN ('null'::jsonb,'""'::jsonb)
          AND coalesce(target.properties->name,'null'::jsonb) IN ('null'::jsonb,'""'::jsonb)
          AND NOT EXISTS (SELECT 1 FROM public.entity_restricted_properties r
              WHERE r.entity_id=target.id AND r.property_name=name);
        IF fill IS NULL THEN CONTINUE; END IF;
        UPDATE public.entities SET properties=coalesce(properties::jsonb,'{}')||fill
        WHERE id=target.id;
        PERFORM lodge_private.project_property_values(p_project,'entity',target.id);
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.fold_released_member_values(uuid,uuid,text[]) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.project_property_values(p_project uuid, p_kind text, p_id uuid)
RETURNS void LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    target_table text := CASE p_kind WHEN 'entity' THEN 'entities' WHEN 'relationship' THEN 'entity_relationships' END;
    root_properties jsonb;
    final_properties jsonb;
    protected record;
    required uuid;
    logical_id uuid;
    all_required uuid;
    root_summary text;
    final_summary text;
    released text[] := '{}';
BEGIN
    SELECT coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
        WHERE project_id = p_project AND asset_kind = p_kind AND asset_id = p_id), p_id) INTO logical_id;
    SELECT public.lodge_combine_access_tuples(p_project, array_agg(tuple_id)) INTO all_required
    FROM lodge_private.property_rule_contributions WHERE project_id = p_project
      AND target_kind = p_kind AND target_id = logical_id;
    IF target_table IS NULL THEN RETURN; END IF;
    EXECUTE format('SELECT properties::jsonb FROM public.%I WHERE project_id = $1 AND id = $2 FOR UPDATE', target_table)
        INTO root_properties USING p_project, p_id;
    IF root_properties IS NULL THEN RETURN; END IF;
    final_properties := root_properties;
    FOR protected IN
        SELECT property_name, value FROM public.entity_restricted_properties
        WHERE project_id = p_project AND (entity_id = p_id OR relationship_id = p_id)
          AND property_name <> '__lodge_context_summary__'
        UNION SELECT property_name, NULL::jsonb FROM lodge_private.property_rule_contributions
        WHERE project_id = p_project AND target_kind = p_kind AND target_id = logical_id
    LOOP
        SELECT public.lodge_combine_access_tuples(p_project, array_agg(tuple_id)) INTO required
        FROM lodge_private.property_rule_contributions
        WHERE project_id = p_project AND target_kind = p_kind AND target_id = logical_id
          AND property_name = protected.property_name;
        IF required IS NULL THEN
            IF protected.value IS NOT NULL THEN
                final_properties := jsonb_build_object(protected.property_name, protected.value) || final_properties;
                released := array_append(released,protected.property_name);
            END IF;
        ELSIF root_properties ? protected.property_name OR protected.value IS NOT NULL THEN
            INSERT INTO public.entity_restricted_properties(project_id, tenant_id, entity_id,
                relationship_id, property_name, value, access_tuple_id)
            SELECT p.id, p.tenant_id, CASE WHEN p_kind = 'entity' THEN p_id END,
                CASE WHEN p_kind = 'relationship' THEN p_id END, protected.property_name,
                coalesce(root_properties->protected.property_name, protected.value), required
            FROM public.projects p WHERE p.id = p_project
            ON CONFLICT (entity_id, relationship_id, property_name) DO UPDATE
                SET value = EXCLUDED.value, access_tuple_id = EXCLUDED.access_tuple_id
                WHERE (entity_restricted_properties.value, entity_restricted_properties.access_tuple_id)
                    IS DISTINCT FROM (EXCLUDED.value, EXCLUDED.access_tuple_id);
            final_properties := final_properties - protected.property_name;
        END IF;
    END LOOP;
    IF p_kind = 'entity' THEN
        SELECT context_summary INTO root_summary FROM public.entities WHERE id = p_id;
        final_summary := root_summary;
        IF all_required IS NOT NULL THEN
            IF root_summary <> '' THEN
                INSERT INTO public.entity_restricted_properties(project_id, tenant_id, entity_id,
                    property_name, value, access_tuple_id)
                SELECT p_project, tenant_id, p_id, '__lodge_context_summary__', to_jsonb(root_summary), all_required
                FROM public.projects WHERE id = p_project
                ON CONFLICT (entity_id, relationship_id, property_name) DO UPDATE
                    SET value = EXCLUDED.value, access_tuple_id = EXCLUDED.access_tuple_id;
            ELSE
                UPDATE public.entity_restricted_properties SET access_tuple_id = all_required
                WHERE entity_id = p_id AND property_name = '__lodge_context_summary__'
                  AND access_tuple_id IS DISTINCT FROM all_required;
            END IF;
            final_summary := '';
        ELSE
            SELECT value #>> '{}' INTO final_summary FROM public.entity_restricted_properties
            WHERE entity_id = p_id AND property_name = '__lodge_context_summary__';
            final_summary := coalesce(final_summary, root_summary);
            released := array_append(released,'__lodge_context_summary__');
        END IF;
        IF final_summary IS DISTINCT FROM root_summary THEN
            UPDATE public.entities SET context_summary = final_summary WHERE id = p_id;
        END IF;
    END IF;
    IF final_properties IS DISTINCT FROM root_properties THEN
        EXECUTE format('UPDATE public.%I SET properties = $3 WHERE project_id = $1 AND id = $2', target_table)
            USING p_project, p_id, final_properties;
    END IF;
    DELETE FROM public.entity_restricted_properties WHERE project_id=p_project
        AND (entity_id=p_id OR relationship_id=p_id) AND property_name=ANY(released);
    IF p_kind = 'entity' THEN
        PERFORM lodge_private.fold_released_member_values(p_project, p_id,
            array_remove(released, '__lodge_context_summary__'));
    END IF;
END
$fn$;
