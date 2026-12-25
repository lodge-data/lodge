-- Shared by retained-payload evidence writers: admission metadata can change
-- the emitted source without changing its saved text or workbook bytes.
CREATE FUNCTION lodge_private.bump_sealed_source(p_project uuid,p_kind text,p_id uuid)
RETURNS void LANGUAGE sql SET search_path=pg_catalog,public,pg_temp AS $fn$
    UPDATE lodge_private.sealed_requirements s SET version=version+1
    WHERE s.project_id=p_project AND s.target_kind=p_kind AND s.removed_at IS NULL
        AND s.target_id=coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances
            WHERE project_id=p_project AND asset_kind=p_kind AND asset_id=p_id),p_id)
$fn$;

CREATE FUNCTION lodge_private.clock_sealed_pointer() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE before jsonb; after jsonb; changed jsonb; kind text; identifier uuid;
    fields text[]:=ARRAY['project_id','tenant_id','branch_id','resource_kind','resource_id','logical_resource_id','change_type'];
BEGIN
    IF TG_OP<>'INSERT' THEN before:=to_jsonb(OLD)-ARRAY['updated_at','own_access_tuple_id','access_tuple_id']; END IF;
    IF TG_OP<>'DELETE' THEN after:=to_jsonb(NEW)-ARRAY['updated_at','own_access_tuple_id','access_tuple_id']; END IF;
    IF TG_TABLE_NAME='project_branch_changes' THEN
        SELECT jsonb_object_agg(key,value) INTO before FROM jsonb_each(before) WHERE key=ANY(fields);
        SELECT jsonb_object_agg(key,value) INTO after FROM jsonb_each(after) WHERE key=ANY(fields);
    END IF;
    IF before IS NOT DISTINCT FROM after THEN RETURN NULL; END IF;
    FOR changed IN SELECT DISTINCT value FROM (VALUES(before),(after)) changes(value) WHERE value IS NOT NULL LOOP
        IF TG_TABLE_NAME='project_main_members' THEN
            -- Main membership changes every inherited view of this project.
            UPDATE lodge_private.sealed_requirements SET version=version+1
            WHERE project_id=(changed->>'project_id')::uuid AND removed_at IS NULL;
        ELSE
            kind:=changed->>TG_ARGV[0]; identifier:=(changed->>TG_ARGV[1])::uuid;
            IF lodge_private.access_asset_table(kind) IS NOT NULL AND identifier IS NOT NULL THEN
                PERFORM lodge_private.bump_sealed_source((changed->>'project_id')::uuid,kind,identifier);
                IF TG_TABLE_NAME='project_branch_changes' AND changed->>'logical_resource_id' IS NOT NULL THEN
                    PERFORM lodge_private.bump_sealed_source((changed->>'project_id')::uuid,kind,(changed->>'logical_resource_id')::uuid);
                END IF;
            END IF;
        END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_sealed_collab_changed AFTER INSERT OR UPDATE OR DELETE ON public.collab_documents
FOR EACH ROW EXECUTE FUNCTION lodge_private.clock_sealed_pointer('asset_kind','asset_id');
CREATE TRIGGER lodge_sealed_branch_changed AFTER INSERT OR UPDATE OR DELETE ON public.project_branch_changes
FOR EACH ROW EXECUTE FUNCTION lodge_private.clock_sealed_pointer('resource_kind','resource_id');
CREATE TRIGGER lodge_sealed_main_changed AFTER INSERT OR UPDATE OR DELETE ON public.project_main_members
FOR EACH ROW EXECUTE FUNCTION lodge_private.clock_sealed_pointer();
REVOKE ALL ON FUNCTION lodge_private.bump_sealed_source(uuid,text,uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.clock_sealed_pointer() FROM PUBLIC;
