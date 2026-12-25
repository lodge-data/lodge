-- Whether a rule follows a relationship of either type along one of its entity
-- paths. The one definition of "this relationship type is a rule input", used
-- by the insert check, the change guard and grant withdrawal alike.
CREATE OR REPLACE FUNCTION lodge_private.rule_follows_relationship_type(
    p_definition jsonb, p_old_type text, p_new_type text
) RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT EXISTS (
        SELECT 1 FROM jsonb_path_query(p_definition,
            '$.**.path[*] ? (exists(@.relationship_type) && !(@.domain == "lineage"))') step
        WHERE step->>'relationship_type' IN (p_old_type, p_new_type)
    )
$fn$;
REVOKE ALL ON FUNCTION lodge_private.rule_follows_relationship_type(jsonb, text, text) FROM PUBLIC;

-- Whether a changed relationship is one this rule reads, by type: its old or
-- new type is on one of the rule's entity paths, or the rule classifies
-- relationship records themselves. A relationship of unknown type stays an
-- input. `p_kind` is the guard's input kind; a property value's row carries
-- the kind of its parent record, and only relationship rows are narrowed.
CREATE OR REPLACE FUNCTION lodge_private.rule_reads_input_type(
    p_definition jsonb, p_kind text, p_old jsonb, p_new jsonb
) RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN (CASE WHEN p_kind='property_value' THEN coalesce(p_new,p_old)->>'__input_kind'
                   ELSE p_kind END) IS DISTINCT FROM 'relationship' THEN true
        WHEN p_old->>'relationship_type' IS NULL AND p_new->>'relationship_type' IS NULL THEN true
        ELSE coalesce(p_definition #> '{selector,asset_kinds}', '[]'::jsonb) ? 'relationship'
            OR lodge_private.rule_follows_relationship_type(
                p_definition, p_old->>'relationship_type', p_new->>'relationship_type')
    END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.rule_reads_input_type(jsonb, text, jsonb, jsonb) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_private.rule_reads_change(
    p_definition jsonb, p_kind text, p_old jsonb, p_new jsonb, p_widening_only_inserts boolean
) RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN p_old IS NULL AND p_new IS NULL THEN true
        WHEN p_kind NOT IN ('entity', 'relationship') THEN true
        WHEN p_old IS NULL AND p_widening_only_inserts THEN false
        WHEN p_kind = 'relationship' THEN lodge_private.rule_follows_relationship_type(
                p_definition, p_old->>'relationship_type', p_new->>'relationship_type')
            AND lodge_private.access_input_changed(p_definition, p_kind, p_old, p_new)
        ELSE lodge_private.access_input_changed(p_definition, p_kind, p_old, p_new)
    END
$fn$;

CREATE OR REPLACE FUNCTION lodge_private.grant_insert_protected(p_rule uuid, p_kind text, p_row jsonb)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT CASE
        WHEN p_kind = 'entity' THEN false
        WHEN p_kind = 'relationship' THEN coalesce(p_row->>'relationship_type' IS NULL OR EXISTS (
            SELECT 1 FROM public.access_rules r
            WHERE r.id = p_rule AND lodge_private.rule_follows_relationship_type(
                r.definition, p_row->>'relationship_type', NULL)
        ), true)
        ELSE true
    END
$fn$;
