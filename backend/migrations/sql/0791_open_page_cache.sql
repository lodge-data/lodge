-- Page projections may be shared when their ontology inputs and profiles are
-- open, even if an unrelated document in the project is private. The private
-- authority journal changes on every relevant access-policy statement.
CREATE FUNCTION public.lodge_open_entity_page_fence(p_project uuid) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    policy_top bigint;
    policy_count bigint;
BEGIN
    IF NOT public.lodge_summary_inputs_open(p_project) THEN RETURN NULL; END IF;
    IF EXISTS (
        SELECT 1 FROM public.entity_profiles
        WHERE project_id = p_project AND access_tuple_id IS NOT NULL
    ) THEN RETURN NULL; END IF;

    -- A disabled or missing policy clock trigger makes sharing unsafe. Require
    -- every event on the live record, field, operation and principal sources.
    IF EXISTS (
        SELECT 1
        FROM unnest(ARRAY[
            'public.access_rules', 'public.access_tuples', 'public.access_dimensions',
            'public.access_keys', 'public.access_principal_grants',
            'public.principal_visible_tuples', 'public.access_principal_links',
            'public.access_requirement_contributions', 'public.entity_restricted_properties',
            'public.access_column_requirements',
            'public.project_members', 'public.project_group_members', 'public.role_definitions',
            'public.tenant_role_grants', 'public.group_members', 'public.groups',
            'public.users', 'public.service_accounts', 'public.guests', 'public.projects',
            'public.tenants', 'public.public_app_publications', 'public.public_app_access_policies',
            'lodge_private.access_record_holds', 'lodge_private.property_rule_contributions',
            'lodge_private.operation_rule_contributions', 'lodge_private.asset_access_instances',
            'lodge_private.bundled_relationship_access'
        ]) AS required_table(name)
        CROSS JOIN unnest(ARRAY['insert', 'update', 'delete', 'truncate']) AS required_event(name)
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_trigger t
            WHERE t.tgrelid = to_regclass(required_table.name)
              AND t.tgname = 'lodge_network_analysis_' || required_event.name
              AND t.tgenabled IN ('O', 'A') AND NOT t.tgisinternal
              AND t.tgfoid = to_regprocedure('lodge_private.network_analysis_changed()')
        )
    ) THEN RETURN NULL; END IF;

    IF pg_current_xact_id_if_assigned() IS NOT NULL AND EXISTS (
        SELECT 1 FROM lodge_private.network_analysis_changes
        WHERE project_id = p_project
          AND xact_id = (pg_current_xact_id_if_assigned()::text)::bigint
    ) THEN RETURN NULL; END IF;
    SELECT coalesce(max(id), 0), count(*) INTO policy_top, policy_count
      FROM lodge_private.network_analysis_changes WHERE project_id = p_project;
    RETURN encode(public.digest(convert_to(
        'open-entity-page-v1:' || p_project::text || ':' || policy_top::text || ':' || policy_count::text,
        'UTF8'
    ), 'sha256'), 'hex');
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_open_entity_page_fence(uuid) FROM PUBLIC;
DO $grant$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
        GRANT EXECUTE ON FUNCTION public.lodge_open_entity_page_fence(uuid) TO lodge_app;
    END IF;
END $grant$;
