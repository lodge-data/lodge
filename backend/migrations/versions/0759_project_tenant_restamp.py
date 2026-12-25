"""Allow only owner-controlled, atomic tenant restamps to preserve access identities."""

from alembic import op

revision = "0759"
down_revision = "0758"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE lodge_private.project_tenant_restamps (
            transaction_id xid8 NOT NULL,
            project_id uuid NOT NULL,
            source_tenant uuid,
            target_tenant uuid NOT NULL,
            PRIMARY KEY(transaction_id,project_id)
        );
        ALTER TABLE lodge_private.project_tenant_restamps ENABLE ROW LEVEL SECURITY;
        REVOKE ALL ON lodge_private.project_tenant_restamps FROM PUBLIC;
        CREATE FUNCTION public.lodge_begin_project_tenant_restamp(p_project uuid,p_target uuid)
        RETURNS void LANGUAGE plpgsql SECURITY INVOKER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
        DECLARE source uuid;
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
            SELECT tenant_id INTO STRICT source FROM public.projects WHERE id=p_project FOR UPDATE;
            INSERT INTO lodge_private.project_tenant_restamps
                VALUES(pg_current_xact_id(),p_project,source,p_target);
        END $fn$;
        REVOKE ALL ON FUNCTION public.lodge_begin_project_tenant_restamp(uuid,uuid) FROM PUBLIC;
        CREATE FUNCTION public.lodge_project_tenant_restamp(p_old jsonb,p_new jsonb)
        RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $fn$
            SELECT p_old-'tenant_id'=p_new-'tenant_id'
                AND EXISTS(SELECT 1 FROM lodge_private.project_tenant_restamps m
                    JOIN public.projects p ON p.id=m.project_id
                    WHERE m.transaction_id=pg_current_xact_id()
                        AND m.project_id=coalesce((p_new->>'project_id')::uuid,
                            (SELECT e.project_id FROM public.entities e
                             WHERE e.id=(p_new->>'entity_id')::uuid))
                        AND (p_old->>'tenant_id')::uuid IS NOT DISTINCT FROM m.source_tenant
                        AND (p_new->>'tenant_id')::uuid=m.target_tenant
                        AND p.tenant_id=m.target_tenant)
        $fn$;
        REVOKE ALL ON FUNCTION public.lodge_project_tenant_restamp(jsonb,jsonb) FROM PUBLIC;
        DO $patch$ DECLARE signature text; definition text; BEGIN
            FOREACH signature IN ARRAY ARRAY[
                'public.lodge_access_validate()',
                'lodge_private.validate_access_configuration_scope()',
                'public.lodge_record_access_guard()',
                'public.lodge_vector_access_guard()',
                'lodge_private.capture_history_access()',
                'lodge_private.guard_input_approval_identity()'
            ] LOOP
                definition:=pg_get_functiondef(signature::regprocedure);
                IF position(E'BEGIN\n' IN definition)=0 THEN
                    RAISE EXCEPTION 'Cannot install tenant restamp guard in %',signature;
                END IF;
                definition:=replace(definition,E'BEGIN\n',E'BEGIN\n'
                    '    IF TG_OP=''UPDATE'' AND public.lodge_project_tenant_restamp('
                    'to_jsonb(OLD),to_jsonb(NEW)) THEN RETURN NEW; END IF;\n');
                EXECUTE definition;
            END LOOP;
        END $patch$;
        DO $grants$ BEGIN
            IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
                GRANT EXECUTE ON FUNCTION public.lodge_project_tenant_restamp(jsonb,jsonb)
                    TO lodge_app;
            END IF;
        END $grants$;
    """)


def downgrade() -> None:
    raise RuntimeError("Atomic tenant move guards must be retained")
