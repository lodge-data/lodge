-- Preserve exact source spelling at insertion, before seal capture. Canonical
-- keys use PostgreSQL lower; original names remain complete source evidence.
CREATE FUNCTION lodge_private.marking_column_originals() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE original text;
BEGIN
    IF NEW.target_kind<>'datatable' OR coalesce(NEW.property_name,'')='' THEN RETURN NEW; END IF;
    IF NOT EXISTS(SELECT 1 FROM lodge_private.steward_markings a WHERE a.id=NEW.source_id
        AND a.project_id=NEW.project_id AND a.target_kind=NEW.target_kind
        AND a.target_id=NEW.target_id AND a.property_name=NEW.property_name) THEN RETURN NEW; END IF;
    SELECT original_property_name INTO original FROM lodge_private.marking_source_provenance WHERE source_id=NEW.source_id;
    IF original IS NOT NULL THEN NEW.original_property_names:=ARRAY[original];
    ELSE
        SELECT array_agg(DISTINCT c->>'name' ORDER BY c->>'name') INTO NEW.original_property_names
        FROM public.data_tables t CROSS JOIN LATERAL jsonb_array_elements(t.columns::jsonb) c
        WHERE t.project_id=NEW.project_id AND (t.id=NEW.target_id OR EXISTS(
            SELECT 1 FROM lodge_private.asset_access_instances i WHERE i.project_id=t.project_id
              AND i.asset_kind='datatable' AND i.asset_id=t.id AND i.logical_asset_id=NEW.target_id))
          AND lower(c->>'name')=NEW.property_name;
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER aaa_marking_column_originals BEFORE INSERT OR UPDATE ON public.access_requirement_contributions
FOR EACH ROW EXECUTE FUNCTION lodge_private.marking_column_originals();
CREATE TRIGGER aaa_marking_column_originals BEFORE INSERT OR UPDATE ON lodge_private.operation_rule_contributions
FOR EACH ROW EXECUTE FUNCTION lodge_private.marking_column_originals();

-- Adding source evidence cannot lower an access requirement. The remaining row
-- must be identical; removing evidence or changing any requirement stays guarded.
DO $provenance_only$
DECLARE definition text; changed text;
BEGIN
    definition:=pg_get_functiondef('lodge_private.guard_sealed_projection()'::regprocedure);
    changed:=replace(definition,'IF EXISTS(SELECT 1 FROM lodge_private.sealed_requirements WHERE id=source AND removed_at IS NULL)',
        'IF TG_OP=''UPDATE'' AND to_jsonb(NEW)-''original_property_names''=to_jsonb(OLD)-''original_property_names''
           AND (to_jsonb(NEW)->''original_property_names'') IS NOT NULL
           AND coalesce(OLD.original_property_names,''{}''::text[]) <@ NEW.original_property_names THEN RETURN NEW; END IF;
         IF EXISTS(SELECT 1 FROM lodge_private.sealed_requirements WHERE id=source AND removed_at IS NULL)');
    IF changed=definition THEN RAISE EXCEPTION 'Sealed provenance guard inventory changed'; END IF;
    EXECUTE changed;
END
$provenance_only$;

CREATE FUNCTION lodge_private.merge_marking_column_originals() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE floor record; selected_operation text;
BEGIN
    IF NEW.target_kind<>'datatable' OR coalesce(NEW.property_name,'')=''
       OR NEW.original_property_names IS NULL OR NOT EXISTS(
        SELECT 1 FROM lodge_private.steward_markings a WHERE a.id=NEW.source_id
          AND a.project_id=NEW.project_id AND a.target_kind=NEW.target_kind AND a.target_id=NEW.target_id
          AND a.property_name=NEW.property_name) THEN RETURN NULL; END IF;
    selected_operation:=CASE WHEN TG_TABLE_NAME='operation_rule_contributions' THEN to_jsonb(NEW)->>'operation' ELSE 'read' END;
    FOR floor IN SELECT s.id FROM lodge_private.sealed_requirements s JOIN public.access_tuples t
        ON t.id=NEW.tuple_id AND t.project_id=NEW.project_id AND s.key_id=ANY(t.markings)
        WHERE s.project_id=NEW.project_id AND s.target_kind=NEW.target_kind AND s.target_id=NEW.target_id
          AND s.property_name=NEW.property_name AND s.operation=selected_operation AND NOT s.control_only AND s.removed_at IS NULL
    LOOP
        IF selected_operation='read' THEN
            UPDATE public.access_requirement_contributions SET original_property_names=ARRAY(
                SELECT DISTINCT name FROM unnest(coalesce(original_property_names,'{}'::text[])||NEW.original_property_names) name ORDER BY name)
            WHERE project_id=NEW.project_id AND target_kind=NEW.target_kind AND target_id=NEW.target_id
              AND property_name=NEW.property_name AND source_kind='direct' AND source_id=floor.id;
        ELSE
            UPDATE lodge_private.operation_rule_contributions SET original_property_names=ARRAY(
                SELECT DISTINCT name FROM unnest(coalesce(original_property_names,'{}'::text[])||NEW.original_property_names) name ORDER BY name)
            WHERE project_id=NEW.project_id AND target_kind=NEW.target_kind AND target_id=NEW.target_id
              AND property_name=NEW.property_name AND source_kind='steward' AND source_id=floor.id;
        END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;
CREATE TRIGGER zzz_merge_marking_column_originals AFTER INSERT OR UPDATE ON public.access_requirement_contributions
FOR EACH ROW EXECUTE FUNCTION lodge_private.merge_marking_column_originals();
CREATE TRIGGER zzz_merge_marking_column_originals AFTER INSERT OR UPDATE ON lodge_private.operation_rule_contributions
FOR EACH ROW EXECUTE FUNCTION lodge_private.merge_marking_column_originals();
REVOKE ALL ON FUNCTION lodge_private.marking_column_originals(),lodge_private.merge_marking_column_originals() FROM PUBLIC;
