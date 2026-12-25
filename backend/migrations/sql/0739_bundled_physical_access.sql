-- Every logical observation retains a restriction carried by an overlapping
-- physical relationship, including changes made before the current transaction
-- commits. Physical and bundled own requirements are independent inputs.
CREATE OR REPLACE FUNCTION lodge_private.bundle_access_slots(
    p_project uuid, p_source_tuple uuid, p_relationships uuid[], p_targets uuid[],
    OUT tuples uuid[], OUT complete boolean
) LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    WITH slot AS MATERIALIZED (
        SELECT s.ord, own.own_access_tuple_id AS own,
               physical.own_access_tuple_id AS physical_own,
               target.access_tuple_id AS target_tuple, target.id IS NOT NULL AS found
        FROM unnest(p_relationships, p_targets) WITH ORDINALITY s(relationship_id, target_id, ord)
        LEFT JOIN lodge_private.asset_access_instances instance
          ON instance.project_id = p_project AND instance.asset_kind = 'relationship'
         AND instance.asset_id = s.relationship_id
        LEFT JOIN lodge_private.bundled_relationship_access own
          ON own.project_id = p_project
         AND own.relationship_id = coalesce(instance.logical_asset_id, s.relationship_id)
        LEFT JOIN public.entity_relationships physical
          ON physical.id = s.relationship_id AND physical.project_id = p_project
        LEFT JOIN public.entities target ON target.id = s.target_id AND target.project_id = p_project
    ), combined AS (
        SELECT c.own, c.physical_own, c.target_tuple,
               public.lodge_combine_access_tuples(p_project,
                   ARRAY[c.own, c.physical_own, p_source_tuple, c.target_tuple]) AS tuple
        FROM (SELECT DISTINCT own, physical_own, target_tuple FROM slot) c
    )
    SELECT CASE WHEN bool_or(c.tuple IS NOT NULL) THEN array_agg(c.tuple ORDER BY s.ord) END,
           coalesce(bool_and(s.found), true)
    INTO tuples, complete
    FROM slot s JOIN combined c ON c.own IS NOT DISTINCT FROM s.own
      AND c.physical_own IS NOT DISTINCT FROM s.physical_own
      AND c.target_tuple IS NOT DISTINCT FROM s.target_tuple;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.bundle_access_slots(uuid, uuid, uuid[], uuid[]) FROM PUBLIC;

-- A physical observation cannot bypass the logical relationship's bundled
-- own requirement. Run after the normal guard validates caller-supplied stamps.
CREATE FUNCTION lodge_private.stamp_physical_bundle_own() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE own uuid;
BEGIN
    -- Most projects carry no bundled requirement. Resolving a relationship's
    -- logical target walks its branch family, so skip it when none can match.
    IF NOT EXISTS (SELECT 1 FROM lodge_private.bundled_relationship_access a
        WHERE a.project_id=NEW.project_id) THEN
        RETURN NEW;
    END IF;
    SELECT a.own_access_tuple_id INTO own FROM lodge_private.bundled_relationship_access a
    WHERE a.project_id=NEW.project_id AND a.relationship_id=
        lodge_private.logical_access_target(NEW.project_id,'relationship',NEW.id);
    IF own IS NOT NULL THEN
        NEW.access_tuple_id := public.lodge_combine_access_tuples(
            NEW.project_id,ARRAY[NEW.access_tuple_id,own]);
    END IF;
    RETURN NEW;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.stamp_physical_bundle_own() FROM PUBLIC;
CREATE TRIGGER zzzz_lodge_physical_bundle_own BEFORE INSERT OR UPDATE ON entity_relationships
FOR EACH ROW EXECUTE FUNCTION lodge_private.stamp_physical_bundle_own();

-- Unlike endpoint changes, physical own requirements can hide the only physical
-- observation immediately. Restamp its bounded bundle cohort in this statement
-- so a subsequent read in this transaction cannot resurrect it from a bundle.
CREATE FUNCTION lodge_private.on_physical_bundle_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE changed text; affected record;
BEGIN
    changed := CASE TG_OP
      WHEN 'INSERT' THEN 'SELECT project_id,id FROM new_physical WHERE own_access_tuple_id IS NOT NULL'
      WHEN 'DELETE' THEN 'SELECT project_id,id FROM old_physical WHERE own_access_tuple_id IS NOT NULL'
      ELSE 'SELECT n.project_id,n.id FROM new_physical n JOIN old_physical o USING(id) '
        ||'WHERE n.own_access_tuple_id IS DISTINCT FROM o.own_access_tuple_id' END;
    FOR affected IN EXECUTE 'SELECT project_id,array_agg(id ORDER BY id) AS ids FROM ('
        ||changed||') c WHERE project_id IS NOT NULL GROUP BY project_id ORDER BY project_id'
    LOOP
        PERFORM lodge_private.restamp_bundle_access(affected.project_id,NULL,NULL,affected.ids);
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.on_physical_bundle_access() FROM PUBLIC;
CREATE TRIGGER lodge_physical_bundle_insert AFTER INSERT ON entity_relationships
REFERENCING NEW TABLE AS new_physical FOR EACH STATEMENT
EXECUTE FUNCTION lodge_private.on_physical_bundle_access();
CREATE TRIGGER lodge_physical_bundle_update AFTER UPDATE ON entity_relationships
REFERENCING OLD TABLE AS old_physical NEW TABLE AS new_physical FOR EACH STATEMENT
EXECUTE FUNCTION lodge_private.on_physical_bundle_access();
CREATE TRIGGER lodge_physical_bundle_delete AFTER DELETE ON entity_relationships
REFERENCING OLD TABLE AS old_physical FOR EACH STATEMENT
EXECUTE FUNCTION lodge_private.on_physical_bundle_access();

CREATE OR REPLACE FUNCTION lodge_private.set_bundled_relationship_requirement(
    p_project uuid, p_relationship uuid, p_requirement uuid
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE previous uuid;
BEGIN
    SELECT own_access_tuple_id INTO previous FROM lodge_private.bundled_relationship_access
    WHERE project_id = p_project AND relationship_id = p_relationship;
    IF previous IS NOT DISTINCT FROM p_requirement THEN
        RETURN;
    END IF;
    IF p_requirement IS NULL THEN
        DELETE FROM lodge_private.bundled_relationship_access
        WHERE project_id = p_project AND relationship_id = p_relationship;
    ELSE
        INSERT INTO lodge_private.bundled_relationship_access(project_id, relationship_id, own_access_tuple_id)
        VALUES (p_project, p_relationship, p_requirement)
        ON CONFLICT (project_id, relationship_id) DO UPDATE SET own_access_tuple_id = EXCLUDED.own_access_tuple_id;
    END IF;
    UPDATE public.entity_relationships r SET access_tuple_id=r.access_tuple_id
    WHERE r.project_id=p_project AND r.id=ANY(ARRAY(
        SELECT p_relationship UNION SELECT i.asset_id FROM lodge_private.asset_access_instances i
        WHERE i.project_id=p_project AND i.asset_kind='relationship'
          AND i.logical_asset_id=p_relationship));
    PERFORM lodge_private.queue_bundle_access(p_project, NULL, NULL, ARRAY(
        SELECT p_relationship UNION
        SELECT i.asset_id FROM lodge_private.asset_access_instances i
        WHERE i.project_id = p_project AND i.asset_kind = 'relationship' AND i.logical_asset_id = p_relationship
    ));
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.set_bundled_relationship_requirement(uuid, uuid, uuid) FROM PUBLIC;

-- Restamp only the existing observations with a physical own requirement.
DO $fn$
DECLARE affected record;
BEGIN
    -- Driven from the bundled requirements: only a relationship in a
    -- requirement's branch family can resolve to it, and the exact logical
    -- target check runs on those candidates alone, never on every relationship.
    UPDATE public.entity_relationships r SET access_tuple_id=r.access_tuple_id
    FROM (
        WITH RECURSIVE family(project_id, logical_id, id) AS (
            SELECT a.project_id, a.relationship_id, a.relationship_id
            FROM lodge_private.bundled_relationship_access a
            UNION
            SELECT f.project_id, f.logical_id, link.other
            FROM family f CROSS JOIN LATERAL (
                SELECT c.resource_id AS other FROM public.project_branch_changes c
                WHERE c.project_id=f.project_id AND c.resource_kind='relationship'
                  AND c.logical_resource_id=f.id
                UNION ALL SELECT c.logical_resource_id FROM public.project_branch_changes c
                WHERE c.project_id=f.project_id AND c.resource_kind='relationship'
                  AND c.resource_id=f.id
                UNION ALL SELECT i.asset_id FROM lodge_private.asset_access_instances i
                WHERE i.project_id=f.project_id AND i.asset_kind='relationship'
                  AND i.logical_asset_id=f.id
            ) link
        ) SELECT DISTINCT project_id, logical_id, id FROM family
    ) candidate
    WHERE r.id=candidate.id AND r.project_id=candidate.project_id
      AND candidate.logical_id=
        lodge_private.logical_access_target(r.project_id,'relationship',r.id);
    -- Driven from the bundles' relationship ids rather than testing every
    -- restricted relationship against every bundle.
    FOR affected IN SELECT r.project_id,array_agg(DISTINCT r.id ORDER BY r.id) AS ids
      FROM public.tabular_relationship_bundles b
      CROSS JOIN LATERAL unnest(b.relationship_ids) member(id)
      JOIN public.entity_relationships r ON r.id=member.id AND r.project_id=b.project_id
      WHERE r.own_access_tuple_id IS NOT NULL
      GROUP BY r.project_id ORDER BY r.project_id
    LOOP
        PERFORM lodge_private.restamp_bundle_access(affected.project_id,NULL,NULL,affected.ids);
    END LOOP;
END
$fn$;
