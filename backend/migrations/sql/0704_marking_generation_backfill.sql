-- Canonical decisions made before this migration also retain their exact
-- source. A withdrawn decision can still support surviving human seals. Their
-- lineage is staged here and derived by the governance worker after commit.
DO $canonical_sources$
DECLARE source record;
BEGIN
    FOR source IN SELECT a.id,a.project_id,to_jsonb(a) AS original
        FROM lodge_private.steward_markings a
        LEFT JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
        WHERE p.source_id IS NULL ORDER BY a.project_id,a.id
    LOOP
        INSERT INTO lodge_private.marking_retirement_evidence(project_id,source_kind,source_id,source_snapshot,canonical_id)
        VALUES(source.project_id,'canonical_assignment',source.id,source.original,source.id);
        PERFORM lodge_private.register_marking_parent(source.id);
    END LOOP;
    FOR source IN SELECT a.id FROM lodge_private.steward_markings a
        JOIN lodge_private.marking_source_provenance p ON p.source_id=a.id
        WHERE p.origin IN ('manual','import','column') AND lodge_private.marking_source_survives(a.id)
        ORDER BY a.project_id,a.id
    LOOP
        PERFORM lodge_private.stage_marking_propagation(source.id);
    END LOOP;
END
$canonical_sources$;
