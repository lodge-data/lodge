-- Whether a guest's grant refresh is still queued or running.
--
-- A guest's sign-in waits on this, from a request session. access_work is
-- private to access administrators (lodge_access_private, 0696), so a plain
-- read from that session sees no rows and the wait never waited. This answers
-- only the boolean, only for a guest of the session's own tenant, the way
-- lodge_project_has_access_tuples answers for a project (0742). A session
-- with no tenant set gets false, so the answer never crosses tenants.
CREATE OR REPLACE FUNCTION public.lodge_guest_grants_pending(p_guest uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    guest_tenant uuid;
BEGIN
    SELECT g.tenant_id INTO guest_tenant FROM public.guests g WHERE g.id = p_guest;
    IF tenant IS NULL OR NOT FOUND OR guest_tenant IS DISTINCT FROM tenant THEN
        RETURN false;
    END IF;
    RETURN EXISTS (
        SELECT 1 FROM public.access_work w
        WHERE w.kind = 'principal' AND w.principal_kind = 'guest'
          AND w.target_id = p_guest::text AND w.status IN ('queued', 'running')
    );
END
$fn$;
