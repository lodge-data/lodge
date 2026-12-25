-- Stamp the owning project of each endpoint that is not the edge's own project.
--
-- A definer lookup: the stamp must not depend on what the writer can read, or a
-- writer could hide the project an endpoint belongs to. Same-project edges, the
-- overwhelming majority, pay one primary-key probe per endpoint and take no
-- lock. Only an edge that reaches another project locks rows and checks tenants.
--
-- An update that keeps the endpoints keeps their stamps without any lookup, so a
-- working copy, a relabel or a property edit of an edge whose foreign target was
-- archived since still succeeds. A new edge, or an endpoint that changes, may not
-- attach to an archived foreign entity, except a branch's copy of a Main edge that
-- already links it.
CREATE OR REPLACE FUNCTION lodge_private.stamp_relationship_endpoint_projects()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    from_project uuid;
    to_project uuid;
    home_tenant uuid;
    attach_from boolean := true;
    attach_to boolean := true;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        attach_from := NEW.from_entity_id IS DISTINCT FROM OLD.from_entity_id
            OR NEW.project_id IS DISTINCT FROM OLD.project_id;
        attach_to := NEW.to_entity_id IS DISTINCT FROM OLD.to_entity_id
            OR NEW.project_id IS DISTINCT FROM OLD.project_id;
        IF NOT attach_from AND NOT attach_to THEN
            NEW.from_entity_project_id := OLD.from_entity_project_id;
            NEW.to_entity_project_id := OLD.to_entity_project_id;
            RETURN NEW;
        END IF;
    END IF;
    -- Two cached primary-key lookups. One lookup of both ids through
    -- array_agg costs about three times as much per edge.
    SELECT e.project_id INTO from_project FROM public.entities e WHERE e.id = NEW.from_entity_id;
    SELECT e.project_id INTO to_project FROM public.entities e WHERE e.id = NEW.to_entity_id;
    NEW.from_entity_project_id :=
        CASE WHEN from_project IS DISTINCT FROM NEW.project_id THEN from_project END;
    NEW.to_entity_project_id :=
        CASE WHEN to_project IS DISTINCT FROM NEW.project_id THEN to_project END;
    IF NEW.from_entity_project_id IS NULL AND NEW.to_entity_project_id IS NULL THEN
        RETURN NEW;
    END IF;
    -- A deletion or tenant move holds the corresponding project row FOR UPDATE
    -- before checking for links. Lock in a stable order so the check and a
    -- concurrent link creation cannot pass one another.
    PERFORM p.id FROM public.projects p
     WHERE p.id = ANY (ARRAY[NEW.project_id, from_project, to_project])
     ORDER BY p.id FOR SHARE;
    SELECT p.tenant_id INTO home_tenant FROM public.projects p WHERE p.id = NEW.project_id;
    IF home_tenant IS NULL OR EXISTS (
        SELECT 1 FROM public.projects p
         WHERE p.id = ANY (ARRAY[from_project, to_project]) AND p.id <> NEW.project_id
           AND p.tenant_id IS DISTINCT FROM home_tenant
    ) THEN
        RAISE EXCEPTION 'relationship endpoint belongs to another tenant' USING ERRCODE = '23514';
    END IF;
    -- Archiving an endpoint takes its row lock before looking for inbound links.
    -- Hold a shared lock, in id order, until this link commits so the archive
    -- sees it, or the link sees the completed archive.
    PERFORM e.id FROM public.entities e
     WHERE e.id = ANY (ARRAY[NEW.from_entity_id, NEW.to_entity_id])
     ORDER BY e.id FOR SHARE;
    IF EXISTS (
        SELECT 1 FROM public.entities e
         WHERE e.archived_at IS NOT NULL
           AND ((attach_from AND NEW.from_entity_project_id IS NOT NULL
                 AND e.id = NEW.from_entity_id)
             OR (attach_to AND NEW.to_entity_project_id IS NOT NULL
                 AND e.id = NEW.to_entity_id))
    ) AND NOT (
        TG_OP = 'INSERT' AND NEW.project_branch_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM public.entity_relationships m
             WHERE m.project_id = NEW.project_id AND m.tenant_id IS NOT DISTINCT FROM NEW.tenant_id
               AND m.from_entity_id = NEW.from_entity_id AND m.to_entity_id = NEW.to_entity_id
               AND m.relationship_type = NEW.relationship_type
               AND __MAIN_OWNED__
        )
    ) THEN
        RAISE EXCEPTION 'relationship endpoint is archived' USING ERRCODE = '23514';
    END IF;
    INSERT INTO lodge_private.cross_project_link_projects (project_id)
    VALUES (NEW.project_id) ON CONFLICT (project_id) DO NOTHING;
    RETURN NEW;
END
$fn$;
