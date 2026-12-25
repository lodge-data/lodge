-- Whether the asset a notification names still exists, for the notification's
-- own recipient only. The inbox shows a notification whose target is gone
-- (deleted, or created on a purged branch) without its link, and withholds one
-- whose target exists but is not readable. Row-level security cannot tell those
-- apart for the recipient, so this answers existence alone: it takes the
-- caller's own notification ids and returns one boolean per id, never content
-- and never an answer about an arbitrary (kind, id).
CREATE FUNCTION public.lodge_notification_targets_exist(p_notification_ids uuid[])
RETURNS TABLE(notification_id uuid, target_exists boolean)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    note record;
    source_table text;
    has_deleted_at boolean;
    found boolean;
BEGIN
    IF NOT public.lodge_has_access_principal()
       OR current_setting('lodge.principal_kind', true) IS DISTINCT FROM 'user' THEN
        RETURN;
    END IF;
    FOR note IN
        SELECT n.id, n.asset_kind, n.asset_id
        FROM public.notifications n
        WHERE n.id = ANY(p_notification_ids)
          AND n.user_id::text = current_setting('lodge.principal_id', true)
          AND n.asset_kind IS NOT NULL AND n.asset_id IS NOT NULL
          AND (n.tenant_id IS NULL OR n.tenant_id IS NOT DISTINCT FROM
               nullif(current_setting('lodge.tenant_id', true), '')::uuid)
    LOOP
        source_table := lodge_private.access_asset_table(note.asset_kind);
        IF source_table IS NULL THEN
            CONTINUE;
        END IF;
        SELECT EXISTS (
            SELECT 1 FROM pg_catalog.pg_attribute a
            WHERE a.attrelid = format('public.%I', source_table)::regclass
              AND a.attname = 'deleted_at' AND NOT a.attisdropped
        ) INTO has_deleted_at;
        EXECUTE format(
            'SELECT EXISTS (SELECT 1 FROM public.%I WHERE id = $1%s)',
            source_table,
            CASE WHEN has_deleted_at THEN ' AND deleted_at IS NULL' ELSE '' END
        ) INTO found USING note.asset_id;
        notification_id := note.id;
        target_exists := found;
        RETURN NEXT;
    END LOOP;
END
$fn$;
REVOKE ALL ON FUNCTION public.lodge_notification_targets_exist(uuid[]) FROM PUBLIC;
DO $grants$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN
    GRANT EXECUTE ON FUNCTION public.lodge_notification_targets_exist(uuid[]) TO lodge_app;
END IF; END $grants$;
