-- What changed the inputs of access, kept when the change itself erases them.
--
-- A sync that drops a source row deletes the links the row made, archives the
-- record it made, and the access engine then rewrites the requirement on every
-- record that followed those links and the grants of every person who held
-- them. None of those writes keeps the row it replaced, so a persona check that
-- finds a person who lost a record cannot say why. These triggers keep one
-- evidence row per ended input, at the moment Lodge observed it ending:
--
-- * link_removed: a relationship row or a bundled tabular link observation;
-- * record_archived: a record archived by its source or by a person;
-- * requirement_changed: a record's access requirement, with the one it replaced;
-- * grant_removed: a key or whole dimension a principal stopped holding altogether.
--
-- ``observed_at`` is when Lodge saw the input end, never when the fact stopped
-- holding in the world: a sheet edit carries no such date. Rows are appended
-- only; a project's deletion removes its evidence with it.
CREATE TABLE lodge_private.access_change_evidence (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    project_branch_id uuid,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    change text NOT NULL CHECK (
        change IN ('link_removed', 'record_archived', 'requirement_changed', 'grant_removed')
    ),
    -- Every record the change touches: both ends of a link, the archived record,
    -- the record whose requirement changed. Searched with ``&&``.
    record_ids uuid[] NOT NULL DEFAULT '{}',
    relationship_id uuid,
    relationship_type text,
    from_id uuid,
    to_id uuid,
    before_tuple_id uuid,
    after_tuple_id uuid,
    -- The replaced requirement as access_tuples held it: {"scopes": [...], "markings": [...]}.
    -- NULL with a NULL before_tuple_id means the record was open to everyone in the project.
    before_requirement jsonb,
    principal text,
    key_id uuid,
    dimension_id uuid,
    source_id uuid,
    -- Where the ended input came from: mapping, source row, projector, record kind.
    source jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- The principal the writing session acted as, 'kind:id', when it had one.
    actor text
);
-- When this ledger began. A check whose baseline is older can find no
-- evidence for what moved before then, and says so instead of "nothing changed".
CREATE TABLE lodge_private.access_change_evidence_start (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
INSERT INTO lodge_private.access_change_evidence_start DEFAULT VALUES;
CREATE INDEX ix_access_change_evidence_project_time
    ON lodge_private.access_change_evidence (project_id, observed_at);
CREATE INDEX ix_access_change_evidence_records
    ON lodge_private.access_change_evidence USING gin (record_ids);
CREATE INDEX ix_access_change_evidence_principal
    ON lodge_private.access_change_evidence (project_id, principal, observed_at)
    WHERE principal IS NOT NULL;

CREATE FUNCTION lodge_private.access_evidence_actor() RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog AS $fn$
    SELECT CASE WHEN coalesce(current_setting('lodge.principal_id', true), '') = '' THEN NULL
        ELSE coalesce(nullif(current_setting('lodge.principal_kind', true), ''), 'user')
            || ':' || current_setting('lodge.principal_id', true) END
$fn$;

-- Relationship rows deleted in one statement. Rows of a project being deleted
-- are skipped: the project row is already gone when the cascade reaches them.
CREATE FUNCTION lodge_private.evidence_relationships_deleted() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    INSERT INTO lodge_private.access_change_evidence (
        project_id, project_branch_id, change, record_ids, relationship_id,
        relationship_type, from_id, to_id, source, actor
    )
    SELECT gone.project_id, gone.project_branch_id, 'link_removed',
        ARRAY[gone.from_entity_id, gone.to_entity_id], gone.id, gone.relationship_type,
        gone.from_entity_id, gone.to_entity_id,
        jsonb_strip_nulls(jsonb_build_object(
            'mapping_id', coalesce(
                gone.properties::jsonb #>> '{_tabular,mapping_id}',
                CASE WHEN gone.write_scope = gone.projector_id
                    AND gone.projector_id LIKE 'tabular_relationship_join:%'
                    THEN substr(gone.projector_id, length('tabular_relationship_join:') + 1) END),
            'row_key', coalesce(
                gone.properties::jsonb #>> '{_tabular,row_key}',
                gone.source_locator ->> 'row_key'),
            'projector_id', gone.projector_id,
            'source_asset_kind', gone.source_asset_kind,
            'source_asset_id', gone.source_asset_id
        )),
        lodge_private.access_evidence_actor()
    FROM gone JOIN public.projects p ON p.id = gone.project_id;
    RETURN NULL;
END
$fn$;

-- Bundled tabular links: each observation is one link from the row's record.
-- A deleted bundle ends all of its links; an updated one ends those it no longer lists.
CREATE FUNCTION lodge_private.evidence_bundle_links_ended() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        INSERT INTO lodge_private.access_change_evidence (
            project_id, project_branch_id, change, record_ids, relationship_id,
            relationship_type, from_id, to_id, source, actor
        )
        SELECT bundle.project_id, bundle.project_branch_id, 'link_removed',
            ARRAY[bundle.source_entity_id, observation.target_entity_id],
            observation.relationship_id,
            mapping.mapping_config -> 'relationship_mappings' -> observation.mapping_ordinal
                ->> 'relationship_type',
            bundle.source_entity_id, observation.target_entity_id,
            jsonb_build_object('mapping_id', bundle.mapping_id, 'row_key', bundle.row_key),
            lodge_private.access_evidence_actor()
        FROM gone bundle
        JOIN public.projects p ON p.id = bundle.project_id
        CROSS JOIN LATERAL unnest(
            bundle.relationship_ids, bundle.target_entity_ids, bundle.mapping_ordinals
        ) AS observation(relationship_id, target_entity_id, mapping_ordinal)
        LEFT JOIN public.tabular_ontology_mappings mapping ON mapping.id = bundle.mapping_id;
    ELSE
        INSERT INTO lodge_private.access_change_evidence (
            project_id, project_branch_id, change, record_ids, relationship_id,
            relationship_type, from_id, to_id, source, actor
        )
        SELECT before.project_id, before.project_branch_id, 'link_removed',
            ARRAY[before.source_entity_id, observation.target_entity_id],
            observation.relationship_id,
            mapping.mapping_config -> 'relationship_mappings' -> observation.mapping_ordinal
                ->> 'relationship_type',
            before.source_entity_id, observation.target_entity_id,
            jsonb_build_object('mapping_id', before.mapping_id, 'row_key', before.row_key),
            lodge_private.access_evidence_actor()
        FROM gone before
        JOIN made after ON after.branch_scope_id = before.branch_scope_id
            AND after.mapping_id = before.mapping_id AND after.row_key = before.row_key
            AND after.chunk_ordinal = before.chunk_ordinal
            -- A sync rewrites every bundle it touches; only changed links are looked at.
            AND (after.relationship_ids IS DISTINCT FROM before.relationship_ids
                OR after.source_entity_id IS DISTINCT FROM before.source_entity_id)
        CROSS JOIN LATERAL unnest(
            before.relationship_ids, before.target_entity_ids, before.mapping_ordinals
        ) AS observation(relationship_id, target_entity_id, mapping_ordinal)
        LEFT JOIN public.tabular_ontology_mappings mapping ON mapping.id = before.mapping_id
        WHERE after.source_entity_id IS DISTINCT FROM before.source_entity_id
            OR NOT EXISTS (
                SELECT 1 FROM unnest(after.relationship_ids) AS kept(relationship_id)
                WHERE kept.relationship_id = observation.relationship_id
            );
    END IF;
    RETURN NULL;
END
$fn$;

CREATE FUNCTION lodge_private.evidence_record_archived() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    INSERT INTO lodge_private.access_change_evidence (
        project_id, project_branch_id, change, record_ids, source, actor
    )
    SELECT NEW.project_id, NEW.project_branch_id, 'record_archived', ARRAY[NEW.id],
        jsonb_strip_nulls(jsonb_build_object(
            'kind', 'entity',
            'entity_type', NEW.entity_type,
            'name', NEW.canonical_name,
            'mapping_id', NEW.source_mapping_id,
            'identity_key', NEW.source_identity_key,
            'reason', NEW.archived_reason
        )),
        lodge_private.access_evidence_actor()
    WHERE EXISTS (SELECT 1 FROM public.projects p WHERE p.id = NEW.project_id);
    RETURN NULL;
END
$fn$;

-- Any record kind: TG_ARGV[0] names it, and TG_ARGV[1] is 'branch' when its
-- table has project_branch_id. The replaced requirement is copied, so the
-- evidence survives the old tuple being cleaned up.
CREATE FUNCTION lodge_private.evidence_requirement_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    branch uuid;
BEGIN
    IF TG_ARGV[1] = 'branch' THEN
        branch := NEW.project_branch_id;
    END IF;
    INSERT INTO lodge_private.access_change_evidence (
        project_id, project_branch_id, change, record_ids, before_tuple_id,
        after_tuple_id, before_requirement, source, actor
    )
    SELECT NEW.project_id, branch,
        'requirement_changed', ARRAY[NEW.id], OLD.access_tuple_id, NEW.access_tuple_id,
        (SELECT jsonb_build_object('scopes', t.scope_requirements, 'markings', to_jsonb(t.markings))
            FROM public.access_tuples t WHERE t.id = OLD.access_tuple_id),
        jsonb_build_object('kind', TG_ARGV[0]),
        lodge_private.access_evidence_actor()
    WHERE EXISTS (SELECT 1 FROM public.projects p WHERE p.id = NEW.project_id);
    RETURN NULL;
END
$fn$;

-- Access work often withdraws a person's grants and gives back what still holds
-- in the same transaction. Checked at commit, only a key or dimension the
-- principal no longer holds from any source counts as removed.
CREATE FUNCTION lodge_private.evidence_grant_removed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    still_held boolean;
BEGIN
    -- A grant names exactly one key or one dimension: plain equality keeps the
    -- lookup on the principal's grant index.
    IF OLD.key_id IS NOT NULL THEN
        SELECT EXISTS (
            SELECT 1 FROM public.access_principal_grants g
            WHERE g.project_id = OLD.project_id AND g.principal_kind = OLD.principal_kind
              AND g.principal_id = OLD.principal_id AND g.key_id = OLD.key_id
        ) INTO still_held;
    ELSE
        SELECT EXISTS (
            SELECT 1 FROM public.access_principal_grants g
            WHERE g.project_id = OLD.project_id AND g.principal_kind = OLD.principal_kind
              AND g.principal_id = OLD.principal_id AND g.key_id IS NULL
              AND g.dimension_id = OLD.dimension_id
        ) INTO still_held;
    END IF;
    IF still_held THEN
        RETURN NULL;
    END IF;
    INSERT INTO lodge_private.access_change_evidence (
        project_id, change, principal, key_id, dimension_id, source_id, source, actor
    )
    SELECT OLD.project_id, 'grant_removed', OLD.principal_kind || ':' || OLD.principal_id,
        OLD.key_id, OLD.dimension_id, OLD.source_id,
        jsonb_build_object('source_kind', OLD.source_kind, 'granted_at', OLD.created_at),
        lodge_private.access_evidence_actor()
    WHERE EXISTS (SELECT 1 FROM public.projects p WHERE p.id = OLD.project_id);
    RETURN NULL;
END
$fn$;

CREATE TRIGGER lodge_access_evidence_deleted AFTER DELETE ON public.entity_relationships
    REFERENCING OLD TABLE AS gone FOR EACH STATEMENT
    EXECUTE FUNCTION lodge_private.evidence_relationships_deleted();
CREATE TRIGGER lodge_access_evidence_deleted AFTER DELETE ON public.tabular_relationship_bundles
    REFERENCING OLD TABLE AS gone FOR EACH STATEMENT
    EXECUTE FUNCTION lodge_private.evidence_bundle_links_ended();
CREATE TRIGGER lodge_access_evidence_updated AFTER UPDATE ON public.tabular_relationship_bundles
    REFERENCING OLD TABLE AS gone NEW TABLE AS made FOR EACH STATEMENT
    EXECUTE FUNCTION lodge_private.evidence_bundle_links_ended();
CREATE TRIGGER lodge_access_evidence_archived AFTER UPDATE OF archived_at ON public.entities
    FOR EACH ROW WHEN (OLD.archived_at IS NULL AND NEW.archived_at IS NOT NULL)
    EXECUTE FUNCTION lodge_private.evidence_record_archived();
CREATE CONSTRAINT TRIGGER lodge_access_evidence_grants
    AFTER DELETE ON public.access_principal_grants DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION lodge_private.evidence_grant_removed();

-- Only the triggers write the ledger, and only the access check reads it.
REVOKE ALL ON lodge_private.access_change_evidence FROM PUBLIC;
REVOKE ALL ON lodge_private.access_change_evidence_start FROM PUBLIC;
REVOKE ALL ON FUNCTION
    lodge_private.access_evidence_actor(),
    lodge_private.evidence_relationships_deleted(),
    lodge_private.evidence_bundle_links_ended(),
    lodge_private.evidence_record_archived(),
    lodge_private.evidence_requirement_changed(),
    lodge_private.evidence_grant_removed()
FROM PUBLIC;
