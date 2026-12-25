-- Video payloads include their linked File, and workspaces include their Video.
-- Clock every affected logical family, including inherited branch references.
CREATE FUNCTION lodge_private.clock_sealed_video_source() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE previous jsonb; current jsonb; changed jsonb; source_kind text;
    source_id uuid; project uuid; dependent record;
BEGIN
    IF TG_OP<>'INSERT' THEN previous:=to_jsonb(OLD)-'updated_at'; END IF;
    IF TG_OP<>'DELETE' THEN current:=to_jsonb(NEW)-'updated_at'; END IF;
    IF previous IS NOT DISTINCT FROM current THEN RETURN NULL; END IF;
    source_kind:=CASE WHEN TG_TABLE_NAME='files' THEN 'file' ELSE 'video' END;
    FOR changed IN SELECT DISTINCT value FROM (VALUES(previous),(current)) states(value) WHERE value IS NOT NULL LOOP
        project:=(changed->>'project_id')::uuid; source_id:=(changed->>'id')::uuid;
        FOR dependent IN
            WITH logical AS (
                SELECT coalesce((SELECT i.logical_asset_id FROM lodge_private.asset_access_instances i
                    WHERE i.project_id=project AND i.asset_kind=source_kind AND i.asset_id=source_id),source_id) id
            ), family AS (
                SELECT source_id id UNION SELECT id FROM logical
                UNION SELECT i.asset_id FROM lodge_private.asset_access_instances i,logical l
                    WHERE i.project_id=project AND i.asset_kind=source_kind AND i.logical_asset_id=l.id
            ), linked_videos AS (
                SELECT v.project_id,v.id,coalesce(i.logical_asset_id,v.id) logical_id
                FROM public.videos v LEFT JOIN lodge_private.asset_access_instances i
                    ON i.project_id=v.project_id AND i.asset_kind='video' AND i.asset_id=v.id
                WHERE (source_kind='file' AND v.source_file_id IN (SELECT id FROM family))
                   OR (source_kind='video' AND v.id IN (SELECT id FROM family))
            ), video_family AS (
                SELECT project_id,id FROM linked_videos
                UNION SELECT v.project_id,i.asset_id FROM linked_videos v
                    JOIN lodge_private.asset_access_instances i ON i.project_id=v.project_id
                    AND i.asset_kind='video' AND i.logical_asset_id=v.logical_id
            )
            SELECT project_id,'video'::text kind,id FROM linked_videos WHERE source_kind='file'
            UNION SELECT w.project_id,'video_workspace',w.id FROM public.video_workspaces w
                JOIN video_family v ON v.project_id=w.project_id AND v.id=w.video_id
        LOOP
            PERFORM lodge_private.bump_sealed_source(dependent.project_id,dependent.kind,dependent.id);
        END LOOP;
    END LOOP;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_sealed_video_file_changed AFTER INSERT OR UPDATE OR DELETE ON public.files
FOR EACH ROW EXECUTE FUNCTION lodge_private.clock_sealed_video_source();
CREATE TRIGGER lodge_sealed_video_parent_changed AFTER INSERT OR UPDATE OR DELETE ON public.videos
FOR EACH ROW EXECUTE FUNCTION lodge_private.clock_sealed_video_source();
REVOKE ALL ON FUNCTION lodge_private.clock_sealed_video_source() FROM PUBLIC;
