-- Stamp a manual relationship run with the owning project of each endpoint that is not
-- the run's own project, and keep a manual run's inputs immutable once written. The
-- run's endpoints come from its metadata, so a writer cannot leave the stamps out.
CREATE OR REPLACE FUNCTION lodge_private.stamp_manual_relationship_run_projects()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE source_id uuid; target_id uuid; source_project uuid; target_project uuid;
        source_tenant uuid; target_tenant uuid; home_tenant uuid;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.trigger_kind = 'manual_relationship_create' THEN
        IF NEW.trigger_kind IS DISTINCT FROM OLD.trigger_kind
           OR NEW.project_id IS DISTINCT FROM OLD.project_id
           OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
           OR NEW.source_asset_kind IS DISTINCT FROM OLD.source_asset_kind
           OR NEW.source_asset_id IS DISTINCT FROM OLD.source_asset_id
           OR NEW.write_scope IS DISTINCT FROM OLD.write_scope
           OR NEW.metadata_json->>'from_entity_id'
              IS DISTINCT FROM OLD.metadata_json->>'from_entity_id'
           OR NEW.metadata_json->>'to_entity_id'
              IS DISTINCT FROM OLD.metadata_json->>'to_entity_id' THEN
            RAISE EXCEPTION 'manual relationship run inputs are immutable' USING ERRCODE='23514';
        END IF;
        NEW.from_entity_project_id := OLD.from_entity_project_id;
        NEW.to_entity_project_id := OLD.to_entity_project_id;
        RETURN NEW;
    END IF;
    IF NEW.trigger_kind IS DISTINCT FROM 'manual_relationship_create' THEN
        NEW.from_entity_project_id := NULL;
        NEW.to_entity_project_id := NULL;
        RETURN NEW;
    END IF;
    source_id := (NEW.metadata_json->>'from_entity_id')::uuid;
    target_id := (NEW.metadata_json->>'to_entity_id')::uuid;
    IF NEW.source_asset_kind IS DISTINCT FROM 'entity'
       OR NEW.source_asset_id IS DISTINCT FROM source_id THEN
        RAISE EXCEPTION 'manual relationship run source must match its endpoint'
            USING ERRCODE='23514';
    END IF;
    PERFORM id FROM public.entities WHERE id = ANY(ARRAY[source_id, target_id])
        ORDER BY id FOR SHARE;
    SELECT project_id, tenant_id INTO source_project, source_tenant
        FROM public.entities WHERE id=source_id;
    SELECT project_id, tenant_id INTO target_project, target_tenant
        FROM public.entities WHERE id=target_id;
    SELECT tenant_id INTO home_tenant FROM public.projects WHERE id=NEW.project_id;
    IF source_project IS NULL OR target_project IS NULL THEN
        RAISE EXCEPTION 'manual relationship run endpoints are unavailable' USING ERRCODE='23514';
    END IF;
    IF (source_project <> NEW.project_id OR target_project <> NEW.project_id)
       AND (home_tenant IS NULL OR NEW.tenant_id IS DISTINCT FROM home_tenant
            OR source_tenant IS DISTINCT FROM home_tenant
            OR target_tenant IS DISTINCT FROM home_tenant) THEN
        RAISE EXCEPTION 'manual relationship run endpoints must share a tenant'
            USING ERRCODE='23514';
    END IF;
    NEW.from_entity_project_id :=
        CASE WHEN source_project <> NEW.project_id THEN source_project END;
    NEW.to_entity_project_id :=
        CASE WHEN target_project <> NEW.project_id THEN target_project END;
    RETURN NEW;
END
$fn$;
