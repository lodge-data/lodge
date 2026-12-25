-- A classification change that can only add acceptable keys leaves every
-- record's current requirement at least as strict as the new one. Records
-- keep that requirement while the change is applied, instead of the whole
-- project being hidden until the apply finishes.

-- Whether `p_new` accepts every key `p_old` accepts: the same rule except that
-- alternative scopes matched on any key may list more options. A record passes
-- an alternatives scope by holding every key of one option, so adding an option
-- only adds ways in. Every old option must appear unchanged; an option is never
-- compared by containment, because an option naming more sources is stricter.
-- A single source is not an alternative: it passes on any one of its keys,
-- while the option holding that source requires all of them, so turning one
-- into alternatives can narrow access and never counts as widening.
CREATE FUNCTION lodge_private.classification_widens(p_old jsonb, p_new jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $fn$
    SELECT p_old->>'kind'='classification' AND p_new->>'kind'='classification'
        AND (p_old-'scopes')=(p_new-'scopes')
        AND jsonb_typeof(p_old->'scopes')='array' AND jsonb_typeof(p_new->'scopes')='array'
        AND jsonb_array_length(p_old->'scopes')=jsonb_array_length(p_new->'scopes')
        AND NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(p_old->'scopes') WITH ORDINALITY o(scope,position)
            JOIN jsonb_array_elements(p_new->'scopes') WITH ORDINALITY n(scope,position)
                ON n.position=o.position
            WHERE (o.scope-'values') IS DISTINCT FROM (n.scope-'values')
               OR (o.scope->'values' IS DISTINCT FROM n.scope->'values' AND (
                    coalesce(n.scope->>'match','any')<>'any'
                    OR o.scope->'values'->>'source' IS DISTINCT FROM 'alternatives'
                    OR n.scope->'values'->>'source' IS DISTINCT FROM 'alternatives'
                    OR jsonb_typeof(o.scope->'values'->'any_of') IS DISTINCT FROM 'array'
                    OR jsonb_typeof(n.scope->'values'->'any_of') IS DISTINCT FROM 'array'
                    OR EXISTS (
                        SELECT 1 FROM jsonb_array_elements(o.scope->'values'->'any_of') old_option
                        WHERE NOT EXISTS (
                            SELECT 1 FROM jsonb_array_elements(n.scope->'values'->'any_of')
                                new_option
                            WHERE new_option=old_option)))))
$fn$;

ALTER TABLE public.access_rules ADD COLUMN pending_widens boolean NOT NULL DEFAULT false;

-- Only this trigger sets the flag. It is true while the saved version is
-- unapplied and differs from the applied one only by widening; a stricter or
-- unrelated edit, enabling a rule, or a rule never applied clears it. It runs
-- as its owner because the roles that edit rules cannot use lodge_private.
CREATE FUNCTION lodge_private.access_rule_pending_widens() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $fn$
BEGIN
    IF TG_OP='INSERT' OR NOT NEW.enabled OR NEW.kind<>'classification'
       OR NEW.applied_version=NEW.version THEN
        NEW.pending_widens := false;
    ELSIF NEW.version IS DISTINCT FROM OLD.version OR NEW.enabled IS DISTINCT FROM OLD.enabled
          OR NEW.definition IS DISTINCT FROM OLD.definition
          OR NEW.applied_version IS DISTINCT FROM OLD.applied_version THEN
        NEW.pending_widens := OLD.enabled AND OLD.kind='classification'
            AND NEW.applied_version=OLD.applied_version AND OLD.applied_version>0
            AND (OLD.applied_version=OLD.version OR OLD.pending_widens)
            AND lodge_private.classification_widens(OLD.definition, NEW.definition);
    ELSE
        NEW.pending_widens := OLD.pending_widens;
    END IF;
    RETURN NEW;
END
$fn$;
CREATE TRIGGER lodge_access_rule_pending_widens BEFORE INSERT OR UPDATE ON public.access_rules
FOR EACH ROW EXECUTE FUNCTION lodge_private.access_rule_pending_widens();

REVOKE ALL ON FUNCTION lodge_private.classification_widens(jsonb, jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION lodge_private.access_rule_pending_widens() FROM PUBLIC;
