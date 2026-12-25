-- A hold names the transaction whose own write placed it. That transaction
-- already holds the values it wrote, so it may finish its dependent writes and
-- read the record back. Every other reader waits for classification.
ALTER TABLE lodge_private.access_record_holds ADD COLUMN IF NOT EXISTS writer_xact xid8;

-- A classification rule that names entity or relationship types selects only
-- records of those types. An unknown type (NULL) keeps the conservative hold.
CREATE OR REPLACE FUNCTION lodge_private.rule_selects_type(p_definition jsonb, p_type text)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT p_type IS NULL
        OR coalesce(jsonb_array_length(p_definition #> '{selector,entity_types}'),0)=0
        OR (p_definition #> '{selector,entity_types}') ? p_type
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.access_record_type(p_kind text, p_id uuid)
RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE p_kind
        WHEN 'entity' THEN (SELECT e.entity_type FROM public.entities e WHERE e.id=p_id)
        WHEN 'relationship' THEN
            (SELECT r.relationship_type FROM public.entity_relationships r WHERE r.id=p_id)
    END
$fn$;

-- Whether a write changed anything a rule reads from the written record: the
-- semantic projection its access evidence is attested over, plus the values of
-- the properties a classification rule restricts. An unknown side (NULL)
-- counts as changed.
CREATE OR REPLACE FUNCTION lodge_private.access_input_changed(
    p_definition jsonb, p_kind text, p_old jsonb, p_new jsonb
) RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT p_old IS NULL OR p_new IS NULL
        OR lodge_private.access_input_projection(p_definition, p_kind, p_old)
           IS DISTINCT FROM lodge_private.access_input_projection(p_definition, p_kind, p_new)
        OR EXISTS (
            SELECT 1 FROM jsonb_array_elements_text(coalesce(p_definition->'properties', '[]'))
                AS restricted(name)
            WHERE (p_old->'properties'->restricted.name)
                  IS DISTINCT FROM (p_new->'properties'->restricted.name)
        )
$fn$;

-- Whether a content write can make a rule's current result stale.
-- Relationship paths are typed, so a relationship write matters only when its
-- old or new type is on one of the rule's entity paths and the write changed
-- the relationship's projection. An entity write matters when it changed the
-- record's projection for the rule: its type, archival, branch, identity or a
-- field the rule reads. Grants are a union over the records a path reaches, so
-- an insert can only add keys: `p_widening_only_inserts` lets grant rules skip
-- withdrawal for inserts, which still queue a refresh. Every other kind, and
-- an unknown change (both sides NULL), always matters.
CREATE OR REPLACE FUNCTION lodge_private.rule_reads_change(
    p_definition jsonb, p_kind text, p_old jsonb, p_new jsonb, p_widening_only_inserts boolean
) RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN p_old IS NULL AND p_new IS NULL THEN true
        WHEN p_kind NOT IN ('entity', 'relationship') THEN true
        WHEN p_old IS NULL AND p_widening_only_inserts THEN false
        WHEN p_kind = 'relationship' THEN EXISTS (
                SELECT 1 FROM jsonb_path_query(p_definition,
                    '$.**.path[*] ? (exists(@.relationship_type) && !(@.domain == "lineage"))') step
                WHERE step->>'relationship_type'
                      IN (p_old->>'relationship_type', p_new->>'relationship_type')
            ) AND lodge_private.access_input_changed(p_definition, p_kind, p_old, p_new)
        ELSE lodge_private.access_input_changed(p_definition, p_kind, p_old, p_new)
    END
$fn$;

-- Whether inserting this row needs grant authority. A new entity is reached by
-- no path until a link to it exists, and it carries no access evidence, so
-- grant evaluation ignores it: creating one is ordinary work. A new
-- relationship of a type on one of the rule's paths can give someone keys, so
-- it needs authority; other relationship types are not grant inputs. Any other
-- kind, or a row whose type is unknown, keeps the refusal.
CREATE OR REPLACE FUNCTION lodge_private.grant_insert_protected(p_rule uuid, p_kind text, p_row jsonb)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN p_kind = 'entity' THEN false
        WHEN p_kind = 'relationship' THEN coalesce(p_row->>'relationship_type' IS NULL OR EXISTS (
            SELECT 1 FROM public.access_rules r,
                jsonb_path_query(r.definition,
                    '$.**.path[*] ? (exists(@.relationship_type) && !(@.domain == "lineage"))') step
            WHERE r.id = p_rule AND step->>'relationship_type' = p_row->>'relationship_type'
        ), true)
        ELSE true
    END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.rules_select(p_project uuid, p_kind text, p_type text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM public.access_rules
        WHERE project_id = p_project AND enabled AND kind = 'classification'
          AND (definition #> '{selector,asset_kinds}') ? p_kind
          AND lodge_private.rule_selects_type(definition, p_type)
    )
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.rules_select(p_project uuid, p_kind text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT lodge_private.rules_select(p_project, p_kind, NULL)
$fn$;

-- An update holds a record only under the rules whose inputs it changed; under
-- the others the record keeps its current requirement, which is still correct.
CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(
    p_project uuid, p_kind text, p_id uuid, p_old jsonb, p_new jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    family text[] := lodge_private.access_family_ids(ARRAY[p_project],p_kind,ARRAY[p_id]);
    record_type text := lodge_private.access_record_type(p_kind,p_id);
BEGIN
    INSERT INTO lodge_private.access_record_holds(
        project_id,target_kind,target_id,rule_id,instance_id,operations,writer_xact)
    SELECT p_project,p_kind,lodge_private.logical_access_target(p_project,p_kind,p_id),r.id,p_id,
        ARRAY(SELECT jsonb_array_elements_text(coalesce(r.definition->'operations',
            '["read","write","export","embed","agent","aggregate"]'::jsonb))),
        pg_current_xact_id()
    FROM public.access_rules r WHERE r.project_id=p_project AND r.enabled
      AND r.kind='classification' AND coalesce(r.definition->>'target','record')='record'
      AND (r.definition #> '{selector,asset_kinds}') ? p_kind
      AND lodge_private.rule_selects_type(r.definition,record_type)
      AND lodge_private.rule_reads_change(r.definition,p_kind,p_old,p_new,false)
      AND r.id IN (SELECT lodge_private.rules_concerning(ARRAY[p_project],family,false))
    -- An existing hold keeps its writer: a hold this transaction did not place
    -- stays in force for it.
    ON CONFLICT(project_id,target_kind,target_id,source_kind,rule_id,instance_id)
    DO UPDATE SET operations=EXCLUDED.operations;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(p_project uuid,p_kind text,p_id uuid)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT lodge_private.hold_access_record(p_project, p_kind, p_id, NULL, NULL)
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_record_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    record_type text := coalesce(to_jsonb(NEW)->>'entity_type', to_jsonb(NEW)->>'relationship_type');
BEGIN
    IF NEW.project_id IS NULL OR NOT lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN RETURN NULL; END IF;
    IF lodge_private.rules_select(NEW.project_id, TG_ARGV[0], record_type) THEN
        PERFORM lodge_private.hold_access_record(NEW.project_id, TG_ARGV[0], NEW.id);
    END IF;
    PERFORM lodge_private.enqueue_record(NEW.tenant_id, NEW.project_id, TG_ARGV[0], NEW.id::text);
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_record_update() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    ignored text[] := ARRAY['own_access_tuple_id', 'access_tuple_id', 'updated_at'];
    old_data jsonb := to_jsonb(OLD) - ignored;
    new_data jsonb := to_jsonb(NEW) - ignored;
    record_type text := coalesce(new_data->>'entity_type', new_data->>'relationship_type');
BEGIN
    IF NEW.project_id IS NULL OR old_data = new_data
       OR NOT lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN
        RETURN NULL;
    END IF;
    IF lodge_private.rules_select(NEW.project_id, TG_ARGV[0], record_type) THEN
        PERFORM lodge_private.hold_access_record(
            NEW.project_id, TG_ARGV[0], NEW.id, to_jsonb(OLD), to_jsonb(NEW));
    END IF;
    PERFORM lodge_private.invalidate_rule_dependents(
        NEW.project_id, TG_ARGV[0], to_jsonb(OLD), to_jsonb(NEW));
    PERFORM lodge_private.enqueue_record(NEW.tenant_id, NEW.project_id, TG_ARGV[0], NEW.id::text);
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_access_held_targets() RETURNS TABLE(kind text,id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT DISTINCT h.target_kind,coalesce(i.asset_id,h.target_id) FROM lodge_private.access_record_holds h
    JOIN public.projects p ON p.id=h.project_id
    LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=h.project_id
        AND i.asset_kind=h.target_kind AND i.logical_asset_id=h.target_id
    WHERE 'read'=ANY(h.operations)
      AND NOT coalesce(h.writer_xact = pg_current_xact_id_if_assigned(), false)
      AND (NULLIF(current_setting('lodge.tenant_id',true),'') IS NULL
           OR p.tenant_id IS NULL OR p.tenant_id=NULLIF(current_setting('lodge.tenant_id',true),'')::uuid)
$fn$;

-- A content write withdraws, in the writer's transaction, only the grants of
-- rules that read what it changed (rule_reads_change). Role, group, claim,
-- capability and direct grants read no records and stay in force. A rewrite
-- that leaves every rule's projection unchanged withdraws and queues nothing,
-- so readers keep their access while a pipeline rewrites records.
CREATE OR REPLACE FUNCTION lodge_private.invalidate_rule_dependents(
    p_project uuid, p_kind text, p_old jsonb, p_new jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    stale uuid[];
    refresh boolean;
BEGIN
    SELECT array_agg(r.id) FILTER (
               WHERE lodge_private.rule_reads_change(r.definition, p_kind, p_old, p_new, true)),
           bool_or(lodge_private.rule_reads_change(r.definition, p_kind, p_old, p_new, false))
      INTO stale, refresh
      FROM public.access_rules r
     WHERE r.project_id = p_project AND r.enabled AND r.kind = 'grant'
       AND p_kind = ANY(r.watch_kinds);
    IF stale IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
        DELETE FROM public.access_principal_grants g
        WHERE g.project_id = p_project AND g.source_id = ANY(stale);
    END IF;
    IF coalesce(refresh, false) THEN
        PERFORM lodge_private.enqueue_principal_work(NULL, p_project, NULL, NULL);
    END IF;
    WITH affected AS (
        UPDATE public.access_rules SET applied_version = 0
        WHERE project_id = p_project AND enabled AND kind = 'classification'
          AND p_kind = ANY(watch_kinds)
          AND jsonb_path_exists(definition, '$.** ? (@.source == "related")')
          AND lodge_private.rule_reads_change(definition, p_kind, p_old, p_new, false)
        RETURNING id, tenant_id, project_id
    )
    INSERT INTO public.access_work(tenant_id, project_id, kind, rule_id, payload)
    SELECT a.tenant_id, a.project_id, 'rule_apply', a.id,
           '{"rule_kind":"classification"}'::jsonb FROM affected a
    WHERE NOT EXISTS (SELECT 1 FROM public.access_work w WHERE w.rule_id = a.id
                      AND w.kind = 'rule_apply' AND w.status IN ('queued', 'running'));
END
$fn$;

-- Callers that do not pass the changed row withdraw every rule watching the kind.
CREATE OR REPLACE FUNCTION lodge_private.invalidate_rule_dependents(p_project uuid, p_kind text)
RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
    SELECT lodge_private.invalidate_rule_dependents(p_project, p_kind, NULL, NULL)
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_related_record_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF NEW.project_id IS NOT NULL AND lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN
        PERFORM lodge_private.invalidate_rule_dependents(
            NEW.project_id, TG_ARGV[0], NULL, to_jsonb(NEW));
    END IF;
    RETURN NULL;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_relationship_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF OLD.project_id IS NOT NULL AND lodge_private.rules_watch(OLD.project_id, 'relationship') THEN
        PERFORM lodge_private.invalidate_rule_dependents(
            OLD.project_id, 'relationship', to_jsonb(OLD), NULL);
        PERFORM lodge_private.enqueue_record(
            OLD.tenant_id, OLD.project_id, 'entity', OLD.from_entity_id::text);
        PERFORM lodge_private.enqueue_record(
            OLD.tenant_id, OLD.project_id, 'entity', OLD.to_entity_id::text);
    END IF;
    RETURN NULL;
END
$fn$;

-- A new input approval only admits more inputs, so no current grant can be
-- stale because of it; the refresh it queues adds what it admits. Changing or
-- removing an approval can narrow access and still withdraws grants first.
CREATE OR REPLACE FUNCTION lodge_private.on_principal_input_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    changed jsonb;
    project uuid;
    principal text;
    principal_type text;
    affected record;
    widens_only boolean := TG_TABLE_NAME = 'access_input_approvals' AND TG_OP = 'INSERT';
BEGIN
    FOR changed IN
        SELECT to_jsonb(OLD) WHERE TG_OP IN ('UPDATE', 'DELETE')
        UNION ALL SELECT to_jsonb(NEW) WHERE TG_OP IN ('INSERT', 'UPDATE')
    LOOP
        project := NULLIF(changed->>'project_id', '')::uuid;
        principal := coalesce(changed->>'user_id', changed->>'principal_id');
        IF changed ? 'group_id' AND changed->>'group_id' IS NOT NULL
            AND TG_TABLE_NAME <> 'group_members' THEN
            principal := NULL;
        END IF;
        principal_type := CASE WHEN principal IS NULL THEN NULL
                              ELSE coalesce(changed->>'principal_kind', 'user') END;
        IF NOT widens_only THEN
            FOR affected IN SELECT p.id FROM public.projects p
                WHERE (project IS NULL OR p.id = project)
                  AND (NULLIF(changed->>'tenant_id', '') IS NULL
                       OR p.tenant_id = (changed->>'tenant_id')::uuid)
            LOOP
                PERFORM lodge_private.revoke_rule_grants(affected.id, principal_type, principal);
            END LOOP;
        END IF;
        PERFORM lodge_private.enqueue_principal_work(
            NULLIF(changed->>'tenant_id', '')::uuid, project, principal_type, principal
        );
    END LOOP;
    RETURN NULL;
END
$fn$;

-- An authorized edit reuses the actor's current edit approval without
-- rewriting it: a no-op update would fire the approval-change trigger and
-- withdraw every grant in the project, the writer's own included.
CREATE OR REPLACE FUNCTION lodge_private.attest_guarded_access_inputs(p_rule uuid,p_version integer,p_kind text,p_rows jsonb)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE rule public.access_rules%ROWTYPE; actor uuid; approval uuid; group_row record; ordinary jsonb:='[]'::jsonb;
BEGIN
    IF p_rows IS NULL OR jsonb_array_length(p_rows)=0 THEN RETURN; END IF;
    actor:=nullif(current_setting('lodge.principal_id',true),'')::uuid;
    IF actor IS NULL THEN RETURN; END IF;
    SELECT * INTO rule FROM public.access_rules WHERE id=p_rule AND version=p_version AND enabled;
    IF EXISTS(SELECT 1 FROM lodge_private.access_admin_receipts WHERE backend_pid=pg_backend_pid()
        AND transaction_id=pg_current_xact_id()::text AND project_id=rule.project_id AND operation='source_inputs') THEN
        FOR group_row IN SELECT source_approval,jsonb_agg(item) AS rows FROM (
            SELECT item,lodge_private.grant_input_source_approval(rule.project_id,rule.id,p_kind,item) AS source_approval
            FROM jsonb_array_elements(p_rows) item
        ) candidates GROUP BY source_approval LOOP
            IF group_row.source_approval IS NOT NULL THEN
                PERFORM lodge_private.attest_access_inputs(group_row.source_approval,p_kind,group_row.rows);
            ELSE ordinary:=group_row.rows; END IF;
        END LOOP;
    ELSE ordinary:=p_rows; END IF;
    IF jsonb_array_length(ordinary)=0 THEN RETURN; END IF;
    SELECT id INTO approval FROM public.access_input_approvals
    WHERE rule_id=rule.id AND rule_version=rule.version AND actor_id=actor
      AND source_kind='edit' AND revoked_at IS NULL;
    IF approval IS NULL THEN
        INSERT INTO public.access_input_approvals(tenant_id,project_id,rule_id,rule_version,actor_id,source_kind,completed_at)
        VALUES(rule.tenant_id,rule.project_id,rule.id,rule.version,actor,'edit',now())
        ON CONFLICT(rule_id,rule_version,actor_id) WHERE source_kind='edit' AND revoked_at IS NULL
        DO NOTHING RETURNING id INTO approval;
    END IF;
    IF approval IS NULL THEN
        -- A concurrent writer inserted it first.
        SELECT id INTO STRICT approval FROM public.access_input_approvals
        WHERE rule_id=rule.id AND rule_version=rule.version AND actor_id=actor
          AND source_kind='edit' AND revoked_at IS NULL;
    END IF;
    PERFORM lodge_private.attest_access_inputs(approval,p_kind,ordinary);
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.on_principal_input_change() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.attest_guarded_access_inputs(uuid,integer,text,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.invalidate_rule_dependents(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.invalidate_rule_dependents(uuid, text, jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_related_record_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_relationship_delete() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.access_input_changed(jsonb, text, jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.rule_reads_change(jsonb, text, jsonb, jsonb, boolean) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.hold_access_record(uuid, text, uuid, jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.rule_selects_type(jsonb, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.grant_insert_protected(uuid, text, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.access_record_type(text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.rules_select(uuid, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.rules_select(uuid, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.hold_access_record(uuid, text, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_record_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_record_update() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_access_held_targets() FROM PUBLIC;
