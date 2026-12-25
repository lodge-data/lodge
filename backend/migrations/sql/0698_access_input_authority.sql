-- This projection carries server-derived authority needs, never caller-supplied
-- role facts. A definition or version change invalidates it until republished.
CREATE TABLE lodge_private.access_input_policies (
    rule_id uuid PRIMARY KEY REFERENCES public.access_rules(id) ON DELETE CASCADE,
    rule_version integer NOT NULL,
    definition_digest text NOT NULL,
    needs jsonb NOT NULL CHECK (jsonb_typeof(needs)='array')
);
ALTER TABLE lodge_private.access_input_policies ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.access_input_policies FROM PUBLIC;

CREATE FUNCTION lodge_publish_access_input_policy(p_payload text,p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE receipt jsonb; saved public.access_rules%ROWTYPE; requirement jsonb;
BEGIN
    receipt := lodge_private.verify_auth_assertion(p_payload,p_signature,'lodge-db:access-input-policy');
    SELECT * INTO saved FROM public.access_rules WHERE id=(receipt->>'rule')::uuid;
    IF NOT FOUND OR saved.project_id IS DISTINCT FROM (receipt->>'project')::uuid
       OR saved.version IS DISTINCT FROM (receipt->>'version')::integer
       OR encode(public.digest(saved.definition::text,'sha256'),'hex') IS DISTINCT FROM receipt->>'definition_digest'
       OR jsonb_typeof(receipt->'needs') IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Invalid input policy' USING ERRCODE='42501';
    END IF;
    FOR requirement IN SELECT value FROM jsonb_array_elements(receipt->'needs') LOOP
        IF requirement->>'action' NOT IN ('assign','remove','grant') OR NOT EXISTS (
            SELECT 1 FROM public.access_dimensions d WHERE d.id=(requirement->>'dimension')::uuid
              AND d.project_id=saved.project_id
              AND (requirement->>'key' IS NULL OR EXISTS (
                  SELECT 1 FROM public.access_keys k WHERE k.id=(requirement->>'key')::uuid
                    AND k.dimension_id=d.id AND k.project_id=saved.project_id
              ))
        ) THEN RAISE EXCEPTION 'Invalid input policy' USING ERRCODE='42501'; END IF;
    END LOOP;
    INSERT INTO lodge_private.access_input_policies(rule_id,rule_version,definition_digest,needs)
    VALUES(saved.id,saved.version,receipt->>'definition_digest',receipt->'needs')
    ON CONFLICT(rule_id) DO UPDATE SET rule_version=EXCLUDED.rule_version,
        definition_digest=EXCLUDED.definition_digest,needs=EXCLUDED.needs;
END
$fn$;

CREATE FUNCTION lodge_access_input_purposes(p_project uuid,p_kind text)
RETURNS TABLE(operation text) LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
    WITH actor AS (
        SELECT u.id,u.is_admin,p.tenant_id FROM public.users u JOIN public.projects p ON p.id=p_project
        WHERE current_setting('lodge.principal_kind',true)='user'
          AND u.id::text=current_setting('lodge.principal_id',true) AND u.is_active
          AND (u.is_admin OR u.tenant_id IS NOT DISTINCT FROM p.tenant_id)
          AND (nullif(current_setting('lodge.tenant_id',true),'') IS NULL
               OR p.tenant_id IS NULL OR p.tenant_id::text=current_setting('lodge.tenant_id',true))
    ), groups AS (
        SELECT g.id FROM public.groups g JOIN public.group_members gm ON gm.group_id=g.id,actor a
        WHERE gm.user_id=a.id AND g.tenant_id IS NOT DISTINCT FROM a.tenant_id
          AND (gm.tenant_id IS NULL OR gm.tenant_id IS NOT DISTINCT FROM a.tenant_id)
    ), tenant_roles AS (
        SELECT r.* FROM public.role_definitions r JOIN public.tenant_role_grants t ON t.role_id=r.id,actor a
        WHERE t.tenant_id IS NOT DISTINCT FROM a.tenant_id
          AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
          AND r.project_id IS NULL AND (t.user_id=a.id OR t.group_id IN (SELECT id FROM groups))
    ), roles AS (
        SELECT id FROM tenant_roles
        UNION SELECT r.id FROM public.role_definitions r JOIN public.project_members m ON m.role_id=r.id,actor a
          WHERE m.project_id=p_project AND m.user_id=a.id
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
            AND (r.project_id IS NULL OR r.project_id=p_project)
        UNION SELECT r.id FROM public.role_definitions r JOIN public.project_group_members m ON m.role_id=r.id,actor a
          WHERE m.project_id=p_project AND m.group_id IN (SELECT id FROM groups)
            AND (r.tenant_id IS NULL OR r.tenant_id IS NOT DISTINCT FROM a.tenant_id)
            AND (r.project_id IS NULL OR r.project_id=p_project)
    ), purposes(kind,operation) AS (VALUES ('grant','grant_inputs'),('classification','classification_inputs'))
    SELECT purpose.operation FROM purposes purpose,actor a
    WHERE EXISTS (
        SELECT 1 FROM public.access_rules watched WHERE watched.project_id=p_project AND watched.enabled
          AND watched.kind=purpose.kind AND coalesce(watched.definition->>'target','record')<>'table_rows'
          AND (p_kind=ANY(watched.watch_kinds) OR (p_kind='asset_edge' AND
              jsonb_path_exists(watched.definition,'$.** ? (@.domain == "lineage")')))
    ) AND NOT EXISTS (
        SELECT 1 FROM public.access_rules r LEFT JOIN lodge_private.access_input_policies policy ON policy.rule_id=r.id
        WHERE r.project_id=p_project AND r.enabled AND r.kind=purpose.kind AND (p_kind=ANY(r.watch_kinds) OR (p_kind='asset_edge' AND
              jsonb_path_exists(r.definition,'$.** ? (@.domain == "lineage")')))
          AND coalesce(r.definition->>'target','record')<>'table_rows'
          AND (policy.rule_version IS DISTINCT FROM r.version
            OR policy.definition_digest IS DISTINCT FROM encode(public.digest(r.definition::text,'sha256'),'hex')
            OR EXISTS (
                SELECT 1 FROM jsonb_array_elements(policy.needs) need
                LEFT JOIN public.access_dimensions d ON d.id=(need->>'dimension')::uuid AND d.project_id=p_project
                WHERE d.id IS NULL OR NOT (
                    (d.kind='scope' AND (a.is_admin OR EXISTS (
                        SELECT 1 FROM tenant_roles t WHERE (t.builtin AND t.key='tenant_admin')
                          OR (NOT t.builtin AND t.capabilities::jsonb ? 'tenant.administer')
                    ))) OR EXISTS (
                        SELECT 1 FROM public.access_key_authorities auth
                        WHERE auth.project_id=p_project AND auth.dimension_id=d.id
                          AND (auth.key_id IS NULL OR auth.key_id=(need->>'key')::uuid)
                          AND CASE need->>'action' WHEN 'grant' THEN auth.may_grant
                              WHEN 'assign' THEN auth.may_assign WHEN 'remove' THEN auth.may_remove ELSE false END
                          AND ((auth.holder_kind='user' AND auth.holder_id=a.id)
                            OR (auth.holder_kind='group' AND auth.holder_id IN (SELECT id FROM groups))
                            OR (auth.holder_kind='role' AND auth.holder_id IN (SELECT id FROM roles)))
                    )
                )
            ))
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_publish_access_input_policy(text,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_access_input_purposes(uuid,text) FROM PUBLIC;
DO $grant$ BEGIN IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
    GRANT EXECUTE ON FUNCTION lodge_publish_access_input_policy(text,text),lodge_access_input_purposes(uuid,text) TO lodge_app;
END IF; END $grant$;
