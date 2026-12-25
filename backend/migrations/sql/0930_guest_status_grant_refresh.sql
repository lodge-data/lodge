-- A guest's grants follow their status: grant rules give a guest nothing until
-- they are active (principal_is_active). Every other input a grant rule reads
-- (record links, verified claims, roles) already queues the principal's
-- refresh, but nothing did when the status itself changed. A guest linked to
-- their record while invited was refreshed then, correctly given nothing, and
-- their first sign-in made them active without a second refresh, so they saw
-- none of their records until some unrelated change refreshed them.
--
-- Now inserting an active guest, or any change of status or tenant, queues the guest's refresh in every
-- project of their tenant that has grant rules. Leaving active, or leaving the
-- tenant, also withdraws their rule grants at once rather than when the worker
-- gets to them, as a user's deactivation does.
CREATE OR REPLACE FUNCTION lodge_private.on_guest_status_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    held record;
BEGIN
    -- A guest an identity provider creates is inserted already active, and a
    -- rule that selects every active guest grants them something at once.
    IF TG_OP = 'INSERT' THEN
        IF NEW.status = 'active' AND NEW.tenant_id IS NOT NULL THEN
            PERFORM lodge_private.enqueue_principal_work(NEW.tenant_id, NULL, 'guest', NEW.id::text);
        END IF;
        RETURN NULL;
    END IF;
    IF NEW.status IS NOT DISTINCT FROM OLD.status
        AND NEW.tenant_id IS NOT DISTINCT FROM OLD.tenant_id THEN
        RETURN NULL;
    END IF;
    IF NEW.status <> 'active' OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        FOR held IN
            SELECT DISTINCT project_id FROM public.access_principal_grants
            WHERE principal_kind = 'guest' AND principal_id = OLD.id::text
            ORDER BY project_id
        LOOP
            PERFORM lodge_private.revoke_rule_grants(held.project_id, 'guest', OLD.id::text);
        END LOOP;
    END IF;
    -- A guest outside any tenant matches no project's rules
    -- (principal_is_active), and a NULL tenant would queue every tenant's projects.
    IF NEW.tenant_id IS NOT NULL THEN
        PERFORM lodge_private.enqueue_principal_work(NEW.tenant_id, NULL, 'guest', NEW.id::text);
    END IF;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.on_guest_status_change() FROM PUBLIC;

CREATE OR REPLACE TRIGGER lodge_guest_status_changed AFTER INSERT OR UPDATE OF status, tenant_id ON guests
FOR EACH ROW EXECUTE FUNCTION lodge_private.on_guest_status_change();
