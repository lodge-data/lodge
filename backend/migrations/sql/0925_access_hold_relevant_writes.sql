-- A write holds a record only under the classification rules whose result for
-- it can change. A hold hides the record from every other reader until the
-- governance pass classifies it, so a hold that cannot change anything is a
-- pure outage.
--
-- Two kinds of rule cannot change their result for a write:
--  * A rule whose selector excludes the record both before and after the
--    write. It gave the record no requirement and still gives none. Only the
--    conditions this trigger can decide with certainty from the row exclude a
--    rule; everything else counts as a possible match.
--  * A rule whose inputs the write left unchanged. Entities and relationships
--    already skipped these (rule_reads_change). Every other kind held under
--    every selecting rule on any change, so a sync that rewrote a table's
--    column statistics hid the table under a constant "source tables are for
--    administrators" rule. Those records are the JSON of their row
--    (record_source._row_json), so the same projection decides it: identity,
--    project, tenant, branch, archival and the fields the rule reads.

-- The value at `p_path`, following object keys only, as the evaluator does
-- (evaluation._field_value). NULL means the path is missing.
CREATE OR REPLACE FUNCTION lodge_private.access_row_field(p_row jsonb, p_path text[])
RETURNS jsonb LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $fn$
DECLARE value jsonb := p_row; key text;
BEGIN
    FOREACH key IN ARRAY p_path LOOP
        IF jsonb_typeof(value) IS DISTINCT FROM 'object' OR NOT value ? key THEN
            RETURN NULL;
        END IF;
        value := value -> key;
    END LOOP;
    RETURN value;
END
$fn$;

-- Whether the record the evaluator loads from this row certainly fails the
-- selector condition (evaluation.predicate_matches). False means it may pass.
-- Fields the loader adds to or replaces in the row (record_source._ADDED_FIELDS,
-- _ADDED_BY_KIND, HIDDEN_COLUMNS, branch views' _access_scope_id) are not in the
-- trigger row, so a condition on them may pass. `id` conditions are left to
-- rules_concerning, which matches every id in the record's family. Numbers and
-- arrays may pass unless the comparison is certain: Python compares 1 and 1.0
-- equal and flattens arrays.
CREATE OR REPLACE FUNCTION lodge_private.access_condition_excludes(p_condition jsonb, p_row jsonb)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $fn$
    WITH actual AS (
        SELECT p_condition->>'operator' AS operator,
            coalesce(p_condition->'values','[]'::jsonb) AS expected,
            lodge_private.access_row_field(p_row,
                ARRAY(SELECT jsonb_array_elements_text(p_condition->'path'))) AS value
        WHERE jsonb_typeof(p_condition->'path')='array'
          AND jsonb_array_length(p_condition->'path')>0
          AND NOT (p_condition->'path'->>0 LIKE '\_%' OR p_condition->'path'->>0 IN (
              'id','properties','context_summary','source_mapping_ids','asset_kind',
              'own_access_tuple_id','access_tuple_id'))
    ), typed AS (
        -- Element columns are named: jsonb_array_elements' own `value` would
        -- shadow the row's value.
        SELECT actual.operator, coalesce(jsonb_typeof(actual.value),'missing') AS value_type,
            EXISTS (
                SELECT 1 FROM jsonb_array_elements(actual.expected) AS e(item)
                WHERE jsonb_typeof(e.item)=jsonb_typeof(actual.value)
                  AND jsonb_typeof(e.item) IN ('string','boolean')
                  AND (e.item #>> '{}') COLLATE "C" = (actual.value #>> '{}') COLLATE "C"
            ) AS certainly_equal,
            EXISTS (
                SELECT 1 FROM jsonb_array_elements(actual.expected) AS e(item)
                WHERE jsonb_typeof(e.item)='number'
            ) AS expects_number
        FROM actual
    )
    SELECT coalesce((SELECT CASE
        WHEN operator='exists' THEN value_type IN ('missing','null')
        WHEN operator IN ('equals','in') THEN CASE
            WHEN value_type IN ('missing','null','object') THEN true
            WHEN value_type IN ('string','boolean') THEN NOT certainly_equal
            WHEN value_type='number' THEN NOT expects_number
            ELSE false
        END
        WHEN operator='not_in' THEN certainly_equal
        ELSE false
    END FROM typed), false)
$fn$;

-- Whether a rule may select the record this row is (classification.classify_batch,
-- evaluation.classify_record): its type, then every selector condition. A NULL
-- row is no record.
CREATE OR REPLACE FUNCTION lodge_private.rule_may_select_row(p_definition jsonb, p_row jsonb)
RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT p_row IS NOT NULL
        AND lodge_private.rule_selects_type(p_definition,
            coalesce(p_row->>'entity_type', p_row->>'relationship_type'))
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(CASE
                WHEN jsonb_typeof(p_definition #> '{selector,conditions}')='array'
                THEN p_definition #> '{selector,conditions}' ELSE '[]'::jsonb END) AS c(condition)
            WHERE lodge_private.access_condition_excludes(c.condition, p_row)
        )
$fn$;

-- Whether a write can change a classification rule's result for the written
-- record, given at least one of its rows. An insert can whenever the rule may
-- select the new row: the record has no requirement yet.
CREATE OR REPLACE FUNCTION lodge_private.hold_reads_change(
    p_definition jsonb, p_kind text, p_old jsonb, p_new jsonb
) RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN NOT (lodge_private.rule_may_select_row(p_definition, p_old)
                  OR lodge_private.rule_may_select_row(p_definition, p_new)) THEN false
        WHEN p_old IS NULL OR p_new IS NULL THEN true
        WHEN p_kind IN ('entity', 'relationship') THEN
            lodge_private.rule_reads_change(p_definition, p_kind, p_old, p_new, false)
        -- access_input_projection includes identifier facts for entities only, so
        -- an identifier-reading rule on another kind is never decided from the row.
        WHEN jsonb_path_exists(p_definition, '$.** ? (@.source == "identifier")') THEN true
        ELSE lodge_private.access_input_changed(p_definition, p_kind, p_old, p_new)
    END
$fn$;

-- Without either row (the three-argument form) only the stored type is known,
-- so every rule selecting that type holds.
CREATE OR REPLACE FUNCTION lodge_private.hold_access_record(
    p_project uuid, p_kind text, p_id uuid, p_old jsonb, p_new jsonb
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $fn$
DECLARE
    unknown boolean := p_old IS NULL AND p_new IS NULL;
    record_type text;
    -- The rules that can concern these ids, found by index before any
    -- per-rule check runs: id-scoped projects have a rule per record.
    concerned uuid[] := ARRAY(SELECT lodge_private.rules_concerning(ARRAY[p_project],
        lodge_private.access_family_ids(ARRAY[p_project],p_kind,ARRAY[p_id]),false));
BEGIN
    IF unknown THEN
        record_type := lodge_private.access_record_type(p_kind,p_id);
    END IF;
    INSERT INTO lodge_private.access_record_holds(
        project_id,target_kind,target_id,rule_id,instance_id,operations,writer_xact)
    SELECT p_project,p_kind,lodge_private.logical_access_target(p_project,p_kind,p_id),r.id,p_id,
        ARRAY(SELECT jsonb_array_elements_text(coalesce(r.definition->'operations',
            '["read","write","export","embed","agent","aggregate"]'::jsonb))),
        pg_current_xact_id()
    FROM public.access_rules r WHERE r.id=ANY(concerned) AND r.project_id=p_project AND r.enabled
      AND r.kind='classification' AND coalesce(r.definition->>'target','record')='record'
      AND (r.definition #> '{selector,asset_kinds}') ? p_kind
      AND CASE WHEN unknown THEN lodge_private.rule_selects_type(r.definition,record_type)
          ELSE lodge_private.hold_reads_change(r.definition,p_kind,p_old,p_new) END
    -- An existing hold keeps its writer: a hold this transaction did not place
    -- stays in force for it.
    ON CONFLICT(project_id,target_kind,target_id,source_kind,rule_id,instance_id)
    DO UPDATE SET operations=EXCLUDED.operations;
END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.on_record_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    new_row jsonb := to_jsonb(NEW);
    record_type text := coalesce(new_row->>'entity_type', new_row->>'relationship_type');
BEGIN
    IF NEW.project_id IS NULL OR NOT lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN RETURN NULL; END IF;
    IF lodge_private.rules_select(NEW.project_id, TG_ARGV[0], record_type) THEN
        PERFORM lodge_private.hold_access_record(NEW.project_id, TG_ARGV[0], NEW.id, NULL, new_row);
    END IF;
    PERFORM lodge_private.enqueue_record(NEW.tenant_id, NEW.project_id, TG_ARGV[0], NEW.id::text);
    RETURN NULL;
END
$fn$;

-- A record that changes type can leave a rule that selected its old type; that
-- rule's requirement must be withdrawn before the new values show.
CREATE OR REPLACE FUNCTION lodge_private.on_record_update() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    ignored text[] := ARRAY['own_access_tuple_id', 'access_tuple_id', 'updated_at'];
    old_row jsonb := to_jsonb(OLD);
    new_row jsonb := to_jsonb(NEW);
    record_type text := coalesce(new_row->>'entity_type', new_row->>'relationship_type');
    old_type text := coalesce(old_row->>'entity_type', old_row->>'relationship_type');
BEGIN
    IF NEW.project_id IS NULL OR old_row - ignored = new_row - ignored
       OR NOT lodge_private.rules_watch(NEW.project_id, TG_ARGV[0]) THEN
        RETURN NULL;
    END IF;
    IF lodge_private.rules_select(NEW.project_id, TG_ARGV[0], record_type)
       OR (old_type IS DISTINCT FROM record_type
           AND lodge_private.rules_select(NEW.project_id, TG_ARGV[0], old_type)) THEN
        PERFORM lodge_private.hold_access_record(NEW.project_id, TG_ARGV[0], NEW.id, old_row, new_row);
    END IF;
    PERFORM lodge_private.invalidate_rule_dependents(NEW.project_id, TG_ARGV[0], old_row, new_row);
    PERFORM lodge_private.enqueue_record(NEW.tenant_id, NEW.project_id, TG_ARGV[0], NEW.id::text);
    RETURN NULL;
END
$fn$;

REVOKE ALL ON FUNCTION lodge_private.access_row_field(jsonb, text[]) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.access_condition_excludes(jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.rule_may_select_row(jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.hold_reads_change(jsonb, text, jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.hold_access_record(uuid, text, uuid, jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_record_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.on_record_update() FROM PUBLIC;
