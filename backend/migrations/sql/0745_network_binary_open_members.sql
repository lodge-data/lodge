-- Shared binary artifacts contain only records open for read, counting and embed.
-- Grants never widen this population. The source is bounded by a known projection;
-- neither receiver returns a restricted identifier or private requirement.
CREATE FUNCTION lodge_private.network_binary_projection(p_projection uuid)
RETURNS public.network_graph_projections LANGUAGE plpgsql STABLE
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE projection public.network_graph_projections%ROWTYPE; proof jsonb;
    payload text:=nullif(current_setting('lodge.network_binary_payload',true),'');
    signature text:=nullif(current_setting('lodge.network_binary_signature',true),'');
    secret bytea; expected bytea;
BEGIN
    SELECT * INTO projection FROM public.network_graph_projections WHERE id=p_projection;
    IF projection.id IS NULL THEN RETURN NULL; END IF;
    -- Inspect the actual invoking role, not current_user inside this definer.
    IF EXISTS (SELECT 1 FROM pg_roles actor
        JOIN pg_class content ON content.oid='public.entities'::regclass
        WHERE actor.rolname=CASE WHEN current_setting('role',true)='none'
            THEN session_user ELSE current_setting('role',true) END
          AND (actor.rolsuper OR actor.rolbypassrls
               OR pg_has_role(actor.oid,content.relowner,'USAGE'))) THEN RETURN projection; END IF;
    IF payload IS NULL OR octet_length(payload)>65536 OR signature IS NULL
        OR signature !~ '^[0-9a-f]{64}$' THEN RETURN NULL; END IF;
    SELECT key INTO secret FROM lodge_private.auth_assertion_key WHERE singleton;
    IF secret IS NULL THEN RETURN NULL; END IF;
    expected:=public.hmac(convert_to(payload,'UTF8'),secret,'sha256');
    IF public.digest(expected,'sha256') IS DISTINCT FROM public.digest(decode(signature,'hex'),'sha256') THEN RETURN NULL; END IF;
    proof:=payload::jsonb;
    IF proof->>'aud' IS DISTINCT FROM 'lodge-db:network-binary-read'
       OR proof->>'v' IS DISTINCT FROM '1'
       OR proof->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
       OR proof->>'projection' IS DISTINCT FROM projection.id::text
       OR proof->>'project' IS DISTINCT FROM projection.project_id::text
       OR proof->>'tenant' IS DISTINCT FROM projection.tenant_id::text
       OR proof->>'branch' IS DISTINCT FROM projection.project_branch_id::text
       OR proof->>'kind' IS DISTINCT FROM current_setting('lodge.principal_kind',true)
       OR proof->>'actor' IS DISTINCT FROM current_setting('lodge.principal_id',true)
       OR (proof->>'exp')::bigint<=floor(extract(epoch FROM clock_timestamp()))
       OR NOT EXISTS(SELECT 1 FROM lodge_private.auth_claim_receipts
            WHERE nonce=(proof->>'nonce')::uuid)
       OR projection.tenant_id IS DISTINCT FROM nullif(current_setting('lodge.tenant_id',true),'')::uuid
       OR NOT lodge_private.network_analysis_actor_current(projection.project_id,
            proof->>'kind',proof->>'actor') THEN RETURN NULL; END IF;
    RETURN projection;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_binary_projection(uuid) FROM PUBLIC;

CREATE FUNCTION lodge_authorize_network_binary_read(p_payload text,p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE proof jsonb; projection public.network_graph_projections%ROWTYPE;
BEGIN
    proof:=lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:network-binary-read');
    PERFORM set_config('lodge.network_binary_payload',p_payload,true);
    PERFORM set_config('lodge.network_binary_signature',p_signature,true);
    SELECT * INTO projection FROM lodge_private.network_binary_projection((proof->>'projection')::uuid);
    IF projection.id IS NULL THEN
        RAISE EXCEPTION 'Packed graph reader is unavailable' USING ERRCODE='42501';
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_authorize_network_binary_read(text,text) FROM PUBLIC;

CREATE FUNCTION lodge_private.network_binary_pending(p_project uuid,p_kind text)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM public.access_rules rule
        WHERE rule.project_id=p_project AND rule.enabled AND rule.kind='classification'
          AND rule.applied_version<>rule.version
          AND coalesce(rule.definition->>'target','record')='record'
          AND (rule.definition #> '{selector,asset_kinds}') ? p_kind
          AND (NOT rule.definition ? 'operations'
               OR (rule.definition->'operations') ?| ARRAY['read','aggregate','embed']))
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_binary_pending(uuid,text) FROM PUBLIC;

CREATE FUNCTION lodge_private.network_binary_blocked_targets(p_project uuid,p_kind text)
RETURNS SETOF uuid LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT contribution.target_id FROM lodge_private.operation_rule_contributions contribution
    JOIN public.access_tuples requirement ON requirement.project_id=contribution.project_id
        AND requirement.id=contribution.tuple_id
    WHERE contribution.project_id=p_project AND contribution.target_kind=p_kind
      AND contribution.operation IN ('aggregate','embed') AND contribution.property_name=''
      AND (requirement.scope_requirements<>'[]'::jsonb OR cardinality(requirement.markings)>0)
    UNION SELECT contribution.target_id FROM lodge_private.property_rule_contributions contribution
    WHERE contribution.project_id=p_project AND contribution.target_kind=p_kind
    UNION SELECT hold.target_id FROM lodge_private.access_record_holds hold
    WHERE hold.project_id=p_project AND hold.target_kind=p_kind
      AND hold.operations && ARRAY['read','aggregate','embed']
$fn$;
REVOKE ALL ON FUNCTION lodge_private.network_binary_blocked_targets(uuid,text) FROM PUBLIC;

CREATE FUNCTION lodge_network_binary_open_members(p_projection uuid,p_kind text)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE projection_row public.network_graph_projections%ROWTYPE;
BEGIN
    IF p_kind NOT IN ('entity','relationship') OR p_kind IS NULL THEN
        RAISE EXCEPTION 'unsupported packed graph member kind' USING ERRCODE='23514';
    END IF;
    SELECT * INTO projection_row FROM lodge_private.network_binary_projection(p_projection);
    IF projection_row.id IS NULL OR lodge_private.network_binary_pending(projection_row.project_id,p_kind) THEN RETURN; END IF;
    IF p_kind='entity' THEN
        RETURN QUERY
        WITH blocked AS MATERIALIZED (
            SELECT lodge_private.network_binary_blocked_targets(projection_row.project_id,'entity') AS id
        )
        SELECT node.entity_id FROM public.network_graph_projection_nodes node
        JOIN public.entities entity ON entity.id=node.entity_id
          AND entity.project_id=projection_row.project_id AND entity.tenant_id IS NOT DISTINCT FROM projection_row.tenant_id
        LEFT JOIN lodge_private.asset_access_instances instance
          ON instance.project_id=projection_row.project_id AND instance.asset_kind='entity'
         AND instance.asset_id=node.entity_id
        WHERE node.projection_id=p_projection AND entity.archived_at IS NULL
          AND entity.access_tuple_id IS NULL
          AND NOT EXISTS(SELECT 1 FROM blocked WHERE blocked.id=coalesce(instance.logical_asset_id,node.entity_id));
    ELSE
        RETURN QUERY
        WITH open_nodes AS MATERIALIZED (
            SELECT lodge_network_binary_open_members(p_projection,'entity') AS id
        ), blocked AS MATERIALIZED (
            SELECT lodge_private.network_binary_blocked_targets(projection_row.project_id,'relationship') AS id
        ), readable AS (__RELATIONSHIP_ACCESS__)
        SELECT edge.relationship_id FROM public.network_graph_projection_edges edge
        JOIN open_nodes source ON source.id=edge.from_entity_id
        JOIN open_nodes target ON target.id=edge.to_entity_id
        JOIN readable ON readable.id=edge.relationship_id AND readable.is_open
        LEFT JOIN lodge_private.asset_access_instances instance
          ON instance.project_id=projection_row.project_id AND instance.asset_kind='relationship'
         AND instance.asset_id=edge.relationship_id
        WHERE edge.projection_id=p_projection
          AND NOT EXISTS(SELECT 1 FROM blocked WHERE blocked.id=coalesce(instance.logical_asset_id,edge.relationship_id));
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_network_binary_open_members(uuid,text) FROM PUBLIC;

CREATE FUNCTION lodge_network_binary_open_property_values(p_projection uuid,p_property text)
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE projection_row public.network_graph_projections%ROWTYPE;
BEGIN
    SELECT * INTO projection_row FROM lodge_private.network_binary_projection(p_projection);
    IF projection_row.id IS NULL OR p_property IS NULL OR length(p_property) NOT BETWEEN 1 AND 256 THEN RETURN; END IF;
    RETURN QUERY
    WITH blocked AS MATERIALIZED (
        SELECT contribution.target_id AS id FROM lodge_private.operation_rule_contributions contribution
        JOIN public.access_tuples requirement ON requirement.project_id=contribution.project_id
            AND requirement.id=contribution.tuple_id
        WHERE contribution.project_id=projection_row.project_id AND contribution.target_kind='entity'
          AND contribution.operation IN ('aggregate','embed') AND contribution.property_name=p_property
          AND (requirement.scope_requirements<>'[]'::jsonb OR cardinality(requirement.markings)>0)
        UNION SELECT contribution.target_id FROM lodge_private.property_rule_contributions contribution
        WHERE contribution.project_id=projection_row.project_id AND contribution.target_kind='entity'
          AND contribution.property_name=p_property
        UNION SELECT protected.entity_id FROM public.entity_restricted_properties protected
        WHERE protected.project_id=projection_row.project_id AND protected.property_name=p_property
          AND protected.entity_id IS NOT NULL
    ), open_nodes AS MATERIALIZED (
        SELECT lodge_network_binary_open_members(p_projection,'entity') AS id
    )
    SELECT value.id FROM __PROPERTY_VALUE_SOURCE__ value
    JOIN open_nodes node ON node.id=value.entity_id
    LEFT JOIN lodge_private.asset_access_instances instance
      ON instance.project_id=projection_row.project_id AND instance.asset_kind='entity'
     AND instance.asset_id=value.entity_id
    WHERE value.project_id=projection_row.project_id
      AND value.tenant_id IS NOT DISTINCT FROM projection_row.tenant_id
      AND value.property_name=p_property
      AND value.access_tuple_id IS NULL
      AND NOT EXISTS(SELECT 1 FROM blocked WHERE blocked.id IN (coalesce(instance.logical_asset_id,value.entity_id),value.entity_id))
    ;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_network_binary_open_property_values(uuid,text) FROM PUBLIC;

CREATE FUNCTION lodge_network_binary_admission_identity(p_projection uuid)
RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE scope public.network_graph_projections%ROWTYPE; result text;
BEGIN
    SELECT * INTO scope FROM lodge_private.network_binary_projection(p_projection);
    IF scope.id IS NULL THEN RETURN NULL; END IF;
    PERFORM lodge_private.compact_network_analysis_changes(scope.project_id);
    SELECT encode(public.digest(convert_to(jsonb_build_array('shared-open-binary-v1',scope.id,
        scope.project_id,scope.tenant_id,scope.project_branch_id,scope.graph_signature,
        scope.node_count,scope.edge_count,
        coalesce(changes.top,0),coalesce(changes.total,0))::text,'UTF8'),'sha256'),'hex') INTO result
    FROM (SELECT max(id) top,count(*) total FROM lodge_private.network_analysis_changes
        WHERE project_id=scope.project_id) changes;
    RETURN result;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_network_binary_admission_identity(uuid) FROM PUBLIC;
DO $grants$ BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_authorize_network_binary_read(text,text),
            lodge_network_binary_open_members(uuid,text),
            lodge_network_binary_open_property_values(uuid,text),
            lodge_network_binary_admission_identity(uuid) TO lodge_app;
    END IF;
END $grants$;
