-- A relationship type may name the project that owns the entity type on each side
-- (from_type_project_id / to_type_project_id). That project must belong to the
-- type's own tenant. A deletion or tenant move of a project holds its row FOR UPDATE
-- before it looks for dependents, so the declaration locks every project it names
-- FOR SHARE in id order (as the edge stamp trigger does) and the two cannot pass
-- one another. A type that names no other project pays nothing.
CREATE OR REPLACE FUNCTION lodge_private.check_relationship_type_projects()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    home_tenant uuid;
BEGIN
    IF NEW.from_type_project_id IS NULL AND NEW.to_type_project_id IS NULL THEN
        RETURN NEW;
    END IF;
    PERFORM p.id FROM public.projects p
     WHERE p.id = ANY (ARRAY[NEW.project_id, NEW.from_type_project_id, NEW.to_type_project_id])
     ORDER BY p.id FOR SHARE;
    SELECT p.tenant_id INTO home_tenant FROM public.projects p WHERE p.id = NEW.project_id;
    IF home_tenant IS NULL
       OR NEW.tenant_id IS DISTINCT FROM home_tenant
       OR EXISTS (
           SELECT 1
             FROM unnest(ARRAY[NEW.from_type_project_id, NEW.to_type_project_id]) named(id)
             LEFT JOIN public.projects p ON p.id = named.id
            WHERE named.id IS NOT NULL AND p.tenant_id IS DISTINCT FROM home_tenant
       ) THEN
        RAISE EXCEPTION 'relationship type names a project of another organization'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END
$fn$;
