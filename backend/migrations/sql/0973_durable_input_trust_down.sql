CREATE OR REPLACE FUNCTION public.lodge_mapping_input(snapshot jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE SECURITY INVOKER
SET search_path=pg_catalog AS $fn$
    SELECT snapshot - ARRAY['source_writeback','updated_at']::text[]
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_rule_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.version = OLD.version AND NEW.enabled = OLD.enabled THEN
        RETURN NULL;
    END IF;
    IF OLD.kind = 'grant' THEN
        DELETE FROM public.access_principal_grants
        WHERE project_id = OLD.project_id AND source_id = OLD.id;
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION public.lodge_revoke_access_input_approval(p_project uuid,p_rule uuid,p_approval uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF NOT public.lodge_access_admin_write_allowed(p_project,'rules',p_rule::text) THEN
        RAISE EXCEPTION 'Exact rule administration receipt required' USING ERRCODE='42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    UPDATE public.access_input_approvals SET revoked_at=coalesce(revoked_at,now())
        WHERE id=p_approval AND project_id=p_project AND rule_id=p_rule;
    RETURN FOUND;
END
$fn$;
