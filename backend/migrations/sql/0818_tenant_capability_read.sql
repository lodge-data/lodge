-- Reading every project of a tenant for the routes a tenant capability gates.
--
-- A holder of a tenant capability such as tenant.retention.manage runs reports
-- and maintenance across the tenant's projects without being a member of them.
-- The server checks the capability, signs a short-lived assertion for this exact
-- transaction, and the function below records a receipt that the project-read
-- policy honors for the rest of that transaction. Agent SQL running as the
-- runtime role cannot sign, so it cannot obtain a receipt, and registration
-- re-checks in the database that the person still holds the capability.

CREATE OR REPLACE FUNCTION lodge_private.tenant_capability_held(
    p_capability text, p_actor uuid, p_tenant uuid
) RETURNS boolean LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    person record;
BEGIN
    SELECT u.is_admin, u.is_active, u.tenant_id INTO person
    FROM public.users u WHERE u.id = p_actor;
    -- With no tenant in scope only a deployment administrator (no home tenant) qualifies.
    IF NOT FOUND OR NOT person.is_active
       OR (p_tenant IS NOT NULL AND person.tenant_id IS NOT NULL
           AND person.tenant_id IS DISTINCT FROM p_tenant)
       OR (p_tenant IS NULL AND person.tenant_id IS NOT NULL) THEN
        RETURN false;
    END IF;
    -- An administrator holds every tenant capability in the tenant in scope.
    IF person.is_admin THEN
        RETURN true;
    END IF;
    RETURN p_tenant IS NOT NULL AND EXISTS (
        SELECT 1
        FROM public.tenant_role_grants g
        JOIN public.role_definitions r ON r.id = g.role_id
        WHERE g.tenant_id = p_tenant AND r.scope = 'tenant'
          AND (r.tenant_id IS NULL OR r.tenant_id = p_tenant)
          AND (g.user_id = p_actor OR g.group_id IN (
                   SELECT gm.group_id FROM public.group_members gm WHERE gm.user_id = p_actor))
          AND ((r.builtin AND r.key = 'tenant_admin') OR r.capabilities ? p_capability)
    );
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.tenant_capability_held(text, uuid, uuid) FROM PUBLIC;

CREATE TABLE IF NOT EXISTS lodge_private.tenant_read_receipts (
    backend_pid integer NOT NULL,
    transaction_id text NOT NULL,
    actor_id uuid NOT NULL,
    tenant_id uuid,
    capability text NOT NULL CHECK (capability ~ '^[a-z][a-z0-9_.]{0,63}$'),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (backend_pid, transaction_id, actor_id, capability)
);
CREATE INDEX IF NOT EXISTS tenant_read_receipts_expiry
    ON lodge_private.tenant_read_receipts(expires_at);
ALTER TABLE lodge_private.tenant_read_receipts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.tenant_read_receipts FROM PUBLIC;

-- A receipt lasts for the transaction that registered it, bounded by this lifetime.
CREATE OR REPLACE FUNCTION lodge_authorize_tenant_capability_read(p_payload text, p_signature text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    receipt jsonb;
    v_actor uuid;
    v_tenant uuid;
    v_capability text;
    v_stamped uuid;
BEGIN
    receipt := lodge_private.verify_auth_assertion(
        p_payload, p_signature, 'lodge-db:tenant-capability-read'
    );
    BEGIN
        v_actor := (receipt->>'actor')::uuid;
        v_tenant := (receipt->>'tenant')::uuid;
        v_capability := receipt->>'capability';
        v_stamped := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    EXCEPTION WHEN invalid_text_representation THEN
        RAISE EXCEPTION 'Invalid tenant capability authorization' USING ERRCODE = '42501';
    END;
    IF v_actor IS NULL OR v_capability IS NULL
       OR v_capability !~ '^[a-z][a-z0-9_.]{0,63}$'
       OR current_setting('lodge.principal_kind', true) IS DISTINCT FROM 'user'
       OR v_actor::text IS DISTINCT FROM current_setting('lodge.principal_id', true)
       OR v_tenant IS DISTINCT FROM v_stamped
       OR receipt->>'transaction' IS DISTINCT FROM pg_current_xact_id()::text
       OR NOT lodge_private.tenant_capability_held(v_capability, v_actor, v_tenant) THEN
        RAISE EXCEPTION 'Invalid tenant capability authorization' USING ERRCODE = '42501';
    END IF;
    DELETE FROM lodge_private.tenant_read_receipts WHERE ctid IN (
        SELECT ctid FROM lodge_private.tenant_read_receipts
        WHERE expires_at < clock_timestamp() LIMIT 1000 FOR UPDATE SKIP LOCKED
    );
    INSERT INTO lodge_private.tenant_read_receipts
        (backend_pid, transaction_id, actor_id, tenant_id, capability, expires_at)
    VALUES (pg_backend_pid(), pg_current_xact_id()::text, v_actor, v_tenant, v_capability,
            clock_timestamp() + interval '12 hours')
    ON CONFLICT (backend_pid, transaction_id, actor_id, capability)
    DO UPDATE SET expires_at = EXCLUDED.expires_at;
END
$fn$;

-- The projects the stamped person reads through a receipt of this transaction.
-- The project-read policy calls this inside its once-per-statement array.
CREATE OR REPLACE FUNCTION public.lodge_tenant_read_projects()
RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    receipt record;
BEGIN
    IF current_setting('lodge.principal_kind', true) IS DISTINCT FROM 'user' THEN
        RETURN;
    END IF;
    SELECT r.actor_id, r.tenant_id INTO receipt
    FROM lodge_private.tenant_read_receipts r
    WHERE r.backend_pid = pg_backend_pid()
      AND r.transaction_id = pg_current_xact_id_if_assigned()::text
      AND r.actor_id::text = current_setting('lodge.principal_id', true)
      AND r.tenant_id IS NOT DISTINCT FROM
          NULLIF(current_setting('lodge.tenant_id', true), '')::uuid
      AND r.expires_at > statement_timestamp()
      AND lodge_private.tenant_capability_held(r.capability, r.actor_id, r.tenant_id)
    LIMIT 1;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT p.id FROM public.projects p
    WHERE receipt.tenant_id IS NULL OR p.tenant_id = receipt.tenant_id;
END
$fn$;

DO $grant$
DECLARE
    fn text;
BEGIN
    FOREACH fn IN ARRAY ARRAY[
        'public.lodge_authorize_tenant_capability_read(text, text)',
        'public.lodge_tenant_read_projects()'
    ] LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', fn);
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO lodge_app', fn);
        END IF;
    END LOOP;
END
$grant$;
