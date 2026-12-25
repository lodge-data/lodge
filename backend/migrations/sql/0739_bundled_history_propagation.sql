-- Captures and writers lock the same bundle rows. A source change already in
-- flight commits before capture; a later change sees and tightens that history.
CREATE OR REPLACE FUNCTION lodge_private.lock_history_source_rows(p_kind text, p_ids uuid[])
RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE source_table text := CASE WHEN p_kind='model_studio' THEN 'projects'
    ELSE lodge_private.access_asset_table(p_kind) END;
BEGIN
    IF source_table IS NULL OR p_ids IS NULL OR cardinality(p_ids)=0 THEN RETURN; END IF;
    EXECUTE format('SELECT 1 FROM public.%I WHERE id=ANY($1) ORDER BY id FOR UPDATE', source_table)
        USING p_ids;
    IF p_kind='relationship' THEN
        PERFORM 1 FROM public.tabular_relationship_bundles b
        WHERE b.relationship_ids && p_ids
        ORDER BY b.branch_scope_id,b.bundle_id FOR UPDATE;
    END IF;
END
$fn$;

CREATE FUNCTION lodge_private.propagate_bundled_history_inputs() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed text; affected record;
BEGIN
    changed := CASE TG_OP
        WHEN 'INSERT' THEN 'SELECT * FROM new_bundles'
        WHEN 'DELETE' THEN 'SELECT * FROM old_bundles'
        ELSE 'SELECT * FROM new_bundles UNION ALL SELECT * FROM old_bundles' END;
    FOR affected IN EXECUTE
        'SELECT b.project_id,slot.id,array_agg(DISTINCT slot.requirement) AS requirements '
        'FROM ('||changed||') b CROSS JOIN LATERAL '
        'unnest(b.relationship_ids,b.access_tuple_ids) slot(id,requirement) '
        'WHERE EXISTS(SELECT 1 FROM lodge_private.history_graph_inputs i '
        'WHERE i.project_id=b.project_id AND i.source_kind=''relationship'' '
        'AND i.access_source_id=slot.id) GROUP BY b.project_id,slot.id ORDER BY b.project_id,slot.id'
    LOOP
        PERFORM lodge_private.refresh_history_graph_inputs(
            'relationship',affected.id,affected.requirements,affected.project_id);
    END LOOP;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER lodge_bundle_history_insert AFTER INSERT ON tabular_relationship_bundles
REFERENCING NEW TABLE AS new_bundles FOR EACH STATEMENT
EXECUTE FUNCTION lodge_private.propagate_bundled_history_inputs();
CREATE TRIGGER lodge_bundle_history_update AFTER UPDATE ON tabular_relationship_bundles
REFERENCING OLD TABLE AS old_bundles NEW TABLE AS new_bundles FOR EACH STATEMENT
EXECUTE FUNCTION lodge_private.propagate_bundled_history_inputs();
CREATE TRIGGER lodge_bundle_history_delete AFTER DELETE ON tabular_relationship_bundles
REFERENCING OLD TABLE AS old_bundles FOR EACH STATEMENT
EXECUTE FUNCTION lodge_private.propagate_bundled_history_inputs();
REVOKE ALL ON FUNCTION lodge_private.lock_history_source_rows(text,uuid[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.propagate_bundled_history_inputs() FROM PUBLIC;
