CREATE TABLE lodge_private.access_admin_receipts (
    backend_pid integer NOT NULL,
    transaction_id text NOT NULL,
    principal_kind text NOT NULL CHECK (principal_kind IN ('user', 'service_account')),
    actor_id uuid NOT NULL,
    tenant_id uuid,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    operation text NOT NULL CHECK (operation ~ '^[a-z][a-z0-9_.]{0,63}$'),
    target text NOT NULL CHECK (length(target) BETWEEN 1 AND 2048),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (backend_pid, transaction_id, principal_kind, actor_id, project_id, operation, target)
);
CREATE INDEX access_admin_receipts_expiry ON lodge_private.access_admin_receipts(expires_at);
ALTER TABLE lodge_private.access_admin_receipts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.access_admin_receipts FROM PUBLIC;

CREATE FUNCTION lodge_private.register_access_authorization(receipt jsonb, p_kind text DEFAULT 'user')
RETURNS void LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    actor uuid;
    project uuid;
    tenant uuid;
    project_tenant uuid;
BEGIN
    BEGIN
        actor := (receipt->>'actor')::uuid;
        project := (receipt->>'project')::uuid;
        tenant := (receipt->>'tenant')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'Invalid access authorization' USING ERRCODE = '42501';
    END;
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id=project;
    IF NOT FOUND OR actor IS NULL
       OR tenant IS DISTINCT FROM project_tenant
       OR (nullif(current_setting('lodge.tenant_id', true), '') IS NOT NULL
           AND project_tenant IS NOT NULL
           AND project_tenant IS DISTINCT FROM
               nullif(current_setting('lodge.tenant_id', true), '')::uuid)
       OR p_kind IS NULL OR p_kind NOT IN ('user', 'service_account')
       OR current_setting('lodge.principal_kind', true) IS DISTINCT FROM p_kind
       OR (p_kind='service_account' AND coalesce(receipt->>'operation','') NOT LIKE 'library.%')
       OR actor::text IS DISTINCT FROM current_setting('lodge.principal_id', true)
       OR receipt->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
       OR coalesce(receipt->>'operation', '') !~ '^[a-z][a-z0-9_.]{0,63}$'
       OR jsonb_typeof(receipt->'targets') IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Invalid access authorization' USING ERRCODE = '42501';
    END IF;
    IF NOT (
        (p_kind='user' AND EXISTS (
            SELECT 1 FROM public.users u WHERE u.id=actor AND u.is_active
              AND (u.tenant_id IS NOT DISTINCT FROM project_tenant OR u.is_admin)
        )) OR (p_kind='service_account' AND EXISTS (
            SELECT 1 FROM public.service_accounts a WHERE a.id=actor AND a.deactivated_at IS NULL
              AND a.tenant_id IS NOT DISTINCT FROM project_tenant
        ))
    ) OR jsonb_array_length(receipt->'targets') NOT BETWEEN 1 AND 1000
       OR EXISTS (
           SELECT 1 FROM jsonb_array_elements(receipt->'targets') t(value)
           WHERE jsonb_typeof(value) <> 'string' OR length(value#>>'{}') NOT BETWEEN 1 AND 2048
       ) THEN
        RAISE EXCEPTION 'Invalid access authorization' USING ERRCODE = '42501';
    END IF;
    DELETE FROM lodge_private.access_admin_receipts WHERE ctid IN (
        SELECT ctid FROM lodge_private.access_admin_receipts
        WHERE expires_at < clock_timestamp() LIMIT 1000 FOR UPDATE SKIP LOCKED
    );
    INSERT INTO lodge_private.access_admin_receipts
        (backend_pid, transaction_id, principal_kind, actor_id, tenant_id, project_id, operation, target, expires_at)
    SELECT pg_backend_pid(), pg_current_xact_id()::text, p_kind, actor, tenant, project,
        receipt->>'operation', value, to_timestamp((receipt->>'exp')::bigint)
    FROM jsonb_array_elements_text(receipt->'targets') targets(value)
    ON CONFLICT (backend_pid, transaction_id, principal_kind, actor_id, project_id, operation, target)
    DO UPDATE SET expires_at=EXCLUDED.expires_at;
END
$fn$;

CREATE FUNCTION lodge_authorize_access_admin(p_payload text, p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM lodge_private.register_access_authorization(
        lodge_private.verify_auth_assertion(p_payload, p_signature, 'lodge-db:access-admin'), 'user'
    );
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.register_access_authorization(jsonb, text) FROM PUBLIC;

CREATE FUNCTION lodge_access_admin_write_allowed(p_project uuid, p_operation text, p_target text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM lodge_private.access_admin_receipts r
        WHERE r.backend_pid=pg_backend_pid()
          AND r.transaction_id=pg_current_xact_id_if_assigned()::text
          AND r.principal_kind=current_setting('lodge.principal_kind', true)
          AND r.actor_id::text=current_setting('lodge.principal_id', true)
          AND ((r.principal_kind='user' AND EXISTS (
              SELECT 1 FROM public.users u WHERE u.id=r.actor_id AND u.is_active
                AND (u.tenant_id IS NOT DISTINCT FROM r.tenant_id OR u.is_admin)
          )) OR (r.principal_kind='service_account' AND p_operation LIKE 'library.%' AND EXISTS (
              SELECT 1 FROM public.service_accounts a WHERE a.id=r.actor_id
                AND a.deactivated_at IS NULL AND a.tenant_id IS NOT DISTINCT FROM r.tenant_id
          )))
          AND r.project_id=p_project AND r.operation=p_operation AND r.target=p_target
          AND r.expires_at > statement_timestamp()
          AND (nullif(current_setting('lodge.tenant_id', true), '') IS NULL
               OR r.tenant_id IS NULL
               OR r.tenant_id=nullif(current_setting('lodge.tenant_id', true), '')::uuid)
    )
$fn$;

CREATE FUNCTION lodge_access_admin_claims_allowed(p_tenant uuid, p_kind text, p_principal text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM lodge_private.access_admin_receipts r
        WHERE r.tenant_id IS NOT DISTINCT FROM p_tenant
          AND r.backend_pid=pg_backend_pid()
          AND r.transaction_id=pg_current_xact_id_if_assigned()::text
          AND (public.lodge_access_admin_write_allowed(
              r.project_id, 'links', p_kind || ':' || p_principal)
              OR public.lodge_access_admin_write_allowed(
              r.project_id, 'claims.read', p_kind || ':' || p_principal))
    )
$fn$;

DO $policies$
DECLARE
    item record;
    expression text;
BEGIN
    FOR item IN SELECT * FROM (VALUES
        ('access_dimensions', 'vocabulary', 'id::text'),
        ('access_keys', 'vocabulary', 'dimension_id::text'),
        ('access_rules', 'rules', 'id::text'),
        ('access_key_authorities', 'authorities', 'dimension_id::text'),
        ('access_principal_links', 'links', 'principal_kind || '':'' || principal_id')
    ) inventory(relation, operation, target)
    LOOP
        EXECUTE format('DROP POLICY IF EXISTS lodge_access_no_insert ON %I', item.relation);
        EXECUTE format('DROP POLICY IF EXISTS lodge_access_no_update ON %I', item.relation);
        EXECUTE format('DROP POLICY IF EXISTS lodge_access_no_delete ON %I', item.relation);
        expression := format('public.lodge_access_admin_write_allowed(project_id, %L, %s)',
                             item.operation, item.target);
        EXECUTE format('CREATE POLICY lodge_access_no_insert ON %I AS RESTRICTIVE '
                       'FOR INSERT WITH CHECK (%s)', item.relation, expression);
        EXECUTE format('CREATE POLICY lodge_access_no_update ON %I AS RESTRICTIVE '
                       'FOR UPDATE USING (%s) WITH CHECK (%s)', item.relation, expression, expression);
        EXECUTE format('CREATE POLICY lodge_access_no_delete ON %I AS RESTRICTIVE '
                       'FOR DELETE USING (%s)', item.relation, expression);
    END LOOP;
END
$policies$;

-- Metadata reads are admitted separately, before dimension authority checks.
DO $reads$
DECLARE relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'access_dimensions', 'access_keys', 'access_rules', 'access_key_authorities',
        'access_principal_links', 'access_work', 'access_principal_grants', 'access_tuples'
    ] LOOP
        EXECUTE format('DROP POLICY IF EXISTS lodge_access_private ON %I', relation);
        EXECUTE format('CREATE POLICY lodge_access_private ON %I AS RESTRICTIVE FOR SELECT '
                       'USING (public.lodge_access_admin_write_allowed(project_id, ''read'', project_id::text))',
                       relation);
    END LOOP;
END
$reads$;

DROP POLICY IF EXISTS lodge_access_no_insert ON access_work;
DROP POLICY IF EXISTS lodge_access_no_update ON access_work;
DROP POLICY IF EXISTS lodge_access_no_delete ON access_work;
CREATE POLICY lodge_access_no_insert ON access_work AS RESTRICTIVE FOR INSERT WITH CHECK (
    lodge_access_admin_write_allowed(project_id, 'jobs', id::text)
    OR (rule_id IS NOT NULL AND lodge_access_admin_write_allowed(project_id, 'rules', rule_id::text))
);
CREATE POLICY lodge_access_no_update ON access_work AS RESTRICTIVE FOR UPDATE USING (
    lodge_access_admin_write_allowed(project_id, 'jobs', id::text)
    OR (rule_id IS NOT NULL AND lodge_access_admin_write_allowed(project_id, 'rules', rule_id::text))
) WITH CHECK (
    lodge_access_admin_write_allowed(project_id, 'jobs', id::text)
    OR (rule_id IS NOT NULL AND lodge_access_admin_write_allowed(project_id, 'rules', rule_id::text))
);
CREATE POLICY lodge_access_no_delete ON access_work AS RESTRICTIVE FOR DELETE USING (false);

-- An admitted cancel/retry never authorizes changing the privileged worker's
-- inputs, forging its result or moving a job to another project.
CREATE FUNCTION lodge_private.guard_access_work_command() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    privileged boolean;
    -- Invoker security preserves the caller here: ordinary DML is lodge_app;
    -- private enqueue triggers and verified-auth helpers run as their owner.
    caller text := current_user;
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE')
      INTO privileged FROM pg_roles r JOIN pg_class c ON c.oid=TG_RELID
      WHERE r.rolname=caller;
    IF privileged THEN
        RETURN CASE WHEN TG_OP='DELETE' THEN OLD ELSE NEW END;
    END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.kind IN ('rule_preview', 'check_access', 'rule_apply', 'rule_remove')
           AND NEW.requested_by::text=current_setting('lodge.principal_id', true)
           AND NEW.status='queued' AND NEW.processed=0 AND NEW.attempts=0
           AND NEW.started_at IS NULL AND NEW.finished_at IS NULL
           AND NEW.lease_until IS NULL AND NEW.error IS NULL AND NEW.result IS NULL
           AND NEW.total IS NULL AND NEW.cursor IS NULL THEN
            RETURN NEW;
        END IF;
    ELSIF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['status','finished_at']) =
           (to_jsonb(OLD)-ARRAY['status','finished_at']) AND (
            (OLD.status='queued' AND NEW.status='cancelled'
             AND NEW.finished_at=transaction_timestamp())
            OR (OLD.status='running' AND NEW.status='cancelling' AND NEW.finished_at IS NULL)
        ) THEN
            RETURN NEW;
        END IF;
        IF public.lodge_access_admin_write_allowed(OLD.project_id, 'jobs', OLD.id::text)
           AND OLD.status IN ('failed', 'cancelled') AND NEW.status='queued'
           AND NEW.attempts=OLD.attempts AND NEW.retry_attempt_base=OLD.attempts
           AND NEW.processed=0 AND NEW.error IS NULL
           AND NEW.lease_until IS NULL AND NEW.finished_at IS NULL AND NEW.started_at IS NULL
           AND NEW.total IS NULL AND NEW.cursor IS NULL AND NEW.result IS NULL
           AND (to_jsonb(NEW)-ARRAY['status','retry_attempt_base','processed','error','lease_until',
                                  'finished_at','started_at','total','cursor','result']) =
               (to_jsonb(OLD)-ARRAY['status','retry_attempt_base','processed','error','lease_until',
                                  'finished_at','started_at','total','cursor','result']) THEN
            RETURN NEW;
        END IF;
    END IF;
    RAISE EXCEPTION 'Access work command is not authorized' USING ERRCODE='42501';
END
$fn$;
CREATE TRIGGER lodge_access_work_command BEFORE INSERT OR UPDATE OR DELETE ON access_work
FOR EACH ROW EXECUTE FUNCTION lodge_private.guard_access_work_command();
REVOKE ALL ON FUNCTION lodge_private.guard_access_work_command() FROM PUBLIC;

-- Claims remain issuer-verified inputs. An administrator can inspect only the
-- principal named by an admitted links or claims.read operation; a project
-- metadata read receipt does not reveal the tenant's claims. Ordinary callers
-- see self.
DROP POLICY IF EXISTS lodge_access_private ON principal_verified_claims;
CREATE POLICY lodge_access_private ON principal_verified_claims AS RESTRICTIVE FOR SELECT USING (
    (principal_kind=current_setting('lodge.principal_kind', true)
     AND principal_id=current_setting('lodge.principal_id', true))
    OR lodge_access_admin_claims_allowed(tenant_id, principal_kind, principal_id)
);
DROP POLICY IF EXISTS lodge_access_no_insert ON principal_verified_claims;
DROP POLICY IF EXISTS lodge_access_no_update ON principal_verified_claims;
DROP POLICY IF EXISTS lodge_access_no_delete ON principal_verified_claims;
CREATE POLICY lodge_access_no_insert ON principal_verified_claims AS RESTRICTIVE FOR INSERT
    WITH CHECK (false);
CREATE POLICY lodge_access_no_update ON principal_verified_claims AS RESTRICTIVE FOR UPDATE
    USING (false) WITH CHECK (false);
CREATE POLICY lodge_access_no_delete ON principal_verified_claims AS RESTRICTIVE FOR DELETE
    USING (false);

REVOKE ALL ON FUNCTION lodge_authorize_access_admin(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_access_admin_write_allowed(uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_access_admin_claims_allowed(uuid, text, text) FROM PUBLIC;
