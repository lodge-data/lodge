-- History keeps the strongest operation restrictions its saved source has held.
-- A source-owned floor applies to all of that logical asset's saved versions,
-- matching the monotonic read requirement used by the history collector.
CREATE TABLE lodge_private.history_operation_requirements (
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    asset_kind text NOT NULL,
    logical_asset_id uuid NOT NULL,
    operation text NOT NULL CHECK(operation IN ('write','export','embed','agent','aggregate')),
    tuple_id uuid NOT NULL,
    PRIMARY KEY(project_id,asset_kind,logical_asset_id,operation),
    FOREIGN KEY(tuple_id,project_id) REFERENCES public.access_tuples(id,project_id)
);
ALTER TABLE lodge_private.history_operation_requirements ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.history_operation_requirements FROM PUBLIC;

CREATE FUNCTION lodge_private.retain_history_operations(p_project uuid,p_kind text,p_asset uuid,
    p_operation text DEFAULT NULL,p_extra uuid DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE logical_id uuid;
BEGIN
    IF NOT EXISTS(SELECT 1 FROM public.projects WHERE id=p_project) THEN RETURN; END IF;
    logical_id:=lodge_private.logical_access_target(p_project,p_kind,p_asset);
    IF NOT EXISTS(SELECT 1 FROM lodge_private.history_access_sources s
        WHERE s.project_id=p_project AND s.asset_kind=p_kind AND (s.asset_id IN (p_asset,logical_id)
            OR EXISTS(SELECT 1 FROM lodge_private.asset_access_instances i WHERE i.project_id=p_project
                AND i.asset_kind=p_kind AND i.logical_asset_id=logical_id AND i.asset_id=s.asset_id))) THEN RETURN; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text,1963));
    INSERT INTO lodge_private.history_operation_requirements(project_id,asset_kind,logical_asset_id,operation,tuple_id)
    SELECT p_project,p_kind,logical_id,operation,public.lodge_combine_access_tuples(p_project,array_agg(tuple_id))
    FROM (
        SELECT operation,tuple_id FROM lodge_private.operation_rule_contributions
            WHERE project_id=p_project AND target_kind=p_kind AND target_id=logical_id
        UNION ALL SELECT p_operation,p_extra WHERE p_operation IS NOT NULL AND p_extra IS NOT NULL
    ) inputs GROUP BY operation
    ON CONFLICT(project_id,asset_kind,logical_asset_id,operation) DO UPDATE SET
        tuple_id=public.lodge_combine_access_tuples(p_project,
            ARRAY[history_operation_requirements.tuple_id,EXCLUDED.tuple_id]);
END
$fn$;

CREATE FUNCTION lodge_private.capture_history_operations() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE kind text; asset uuid;
BEGIN
    IF TG_ARGV[0]='workspace' THEN
        kind:=lodge_private.history_workspace_asset_kind(NEW.workspace_kind); asset:=NEW.workspace_id;
    ELSIF TG_ARGV[0]='datatable' THEN kind:='datatable'; asset:=NEW.datatable_id;
    ELSIF TG_ARGV[0]='ontology_operation' THEN kind:='ontology_operation'; asset:=NEW.operation_run_id;
    ELSE kind:=NEW.asset_kind; asset:=NEW.asset_id;
    END IF;
    PERFORM lodge_private.retain_history_operations(NEW.project_id,kind,asset);
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.propagate_history_operations() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN
        PERFORM lodge_private.retain_history_operations(OLD.project_id,OLD.target_kind,OLD.target_id,OLD.operation,OLD.tuple_id);
    END IF;
    IF TG_OP IN ('INSERT','UPDATE') THEN
        PERFORM lodge_private.retain_history_operations(NEW.project_id,NEW.target_kind,NEW.target_id,NEW.operation,NEW.tuple_id);
    END IF;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_history_operation_changed AFTER INSERT OR UPDATE OR DELETE
ON lodge_private.operation_rule_contributions FOR EACH ROW EXECUTE FUNCTION lodge_private.propagate_history_operations();

-- The caller must first load the requested history through its governed reader.
-- This additional probe never returns saved content or private requirement IDs.
CREATE FUNCTION lodge_history_operation_denied(p_project uuid,p_kind text,p_asset uuid,p_operation text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS(SELECT 1 FROM public.lodge_denied_access_operations(p_project,p_kind,ARRAY[p_asset],p_operation))
        OR EXISTS(SELECT 1 FROM lodge_private.history_operation_requirements h
            WHERE h.project_id=p_project AND h.asset_kind=p_kind
              AND h.logical_asset_id=lodge_private.logical_access_target(p_project,p_kind,p_asset)
              AND h.operation=p_operation AND NOT EXISTS(
                  SELECT 1 FROM public.principal_visible_tuples v WHERE v.project_id=p_project AND v.tuple_id=h.tuple_id
                    AND v.principal_kind=current_setting('lodge.principal_kind',true)
                    AND v.principal_id=current_setting('lodge.principal_id',true)))
$fn$;
REVOKE ALL ON FUNCTION lodge_history_operation_denied(uuid,text,uuid,text) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        GRANT EXECUTE ON FUNCTION lodge_history_operation_denied(uuid,text,uuid,text) TO lodge_app;
    END IF;
END
$grants$;

ALTER FUNCTION public.lodge_inherit_history_access(text,uuid,uuid) RENAME TO lodge_inherit_history_read_access;
ALTER FUNCTION public.lodge_inherit_history_read_access(text,uuid,uuid) SET SCHEMA lodge_private;
REVOKE ALL ON FUNCTION lodge_private.lodge_inherit_history_read_access(text,uuid,uuid) FROM PUBLIC;

CREATE FUNCTION public.lodge_inherit_history_access(p_kind text,p_asset uuid,p_version uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE saved public.asset_versions%ROWTYPE; target_logical uuid; source_logical uuid;
BEGIN
    PERFORM lodge_private.lodge_inherit_history_read_access(p_kind,p_asset,p_version);
    SELECT * INTO STRICT saved FROM public.asset_versions WHERE id=p_version;
    PERFORM pg_advisory_xact_lock(hashtextextended(saved.project_id::text,1963));
    source_logical:=lodge_private.logical_access_target(saved.project_id,p_kind,saved.asset_id);
    target_logical:=lodge_private.logical_access_target(saved.project_id,p_kind,p_asset);
    INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,target_id,
        operation,property_name,source_kind,source_id,tuple_id)
    SELECT saved.project_id,p_kind,target_logical,h.operation,'','history',saved.id,h.tuple_id
    FROM lodge_private.history_operation_requirements h WHERE h.project_id=saved.project_id
        AND h.asset_kind=p_kind AND h.logical_asset_id=source_logical
    ON CONFLICT(project_id,target_kind,target_id,operation,property_name,source_kind,source_id)
    DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(saved.project_id,
        ARRAY[operation_rule_contributions.tuple_id,EXCLUDED.tuple_id]);
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_inherit_history_access(text,uuid,uuid) FROM PUBLIC;
DO $grants$
BEGIN
    IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='lodge_app') THEN
        REVOKE ALL ON FUNCTION lodge_private.lodge_inherit_history_read_access(text,uuid,uuid) FROM lodge_app;
        GRANT EXECUTE ON FUNCTION public.lodge_inherit_history_access(text,uuid,uuid) TO lodge_app;
    END IF;
END
$grants$;
REVOKE ALL ON FUNCTION lodge_private.retain_history_operations(uuid,text,uuid,text,uuid),
    lodge_private.capture_history_operations(),lodge_private.propagate_history_operations() FROM PUBLIC;
