-- A project-wide revocation withdraws grants whose inputs may have changed and
-- queues their re-derivation. A sharing rule that names one person directly
-- (an item's viewer or editor) depends on nothing but that person still being
-- current in the project. Withdrawing it anyway left the person locked out of
-- their own items until the whole project's refresh finished, which can take
-- many minutes. Such a grant now stays while the person is current; a person
-- deactivated or moved to another organization loses it at once, and a
-- revocation that names the person still withdraws all of their grants.
CREATE OR REPLACE FUNCTION lodge_private.revoke_rule_grants(
    p_project uuid, p_kind text DEFAULT NULL, p_id text DEFAULT NULL
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_project::text, 1963));
    -- Each directly named person is checked once, not once per shared item.
    WITH named AS MATERIALIZED (
        SELECT n.principal_kind, n.principal_id
        FROM (
            SELECT DISTINCT
                definition #>> '{selector,principal_kind}' AS principal_kind,
                definition #>> '{selector,principal_id}' AS principal_id
            FROM public.access_rules
            WHERE p_kind IS NULL AND project_id = p_project AND kind = 'grant'
              AND enabled AND managed_for LIKE 'sharing:%'
              AND definition #>> '{selector,source}' = 'direct'
        ) n
        WHERE coalesce(lodge_private.sharing_principal_current(
            p_project, n.principal_kind, n.principal_id::uuid), false)
    )
    DELETE FROM public.access_principal_grants g
    USING public.access_rules r
    WHERE r.project_id = p_project AND r.kind = 'grant' AND g.source_id = r.id
      AND g.project_id = p_project
      AND (p_kind IS NULL OR (g.principal_kind = p_kind AND g.principal_id = p_id))
      AND NOT (
          p_kind IS NULL
          AND r.enabled
          AND r.managed_for LIKE 'sharing:%'
          AND r.definition #>> '{selector,source}' = 'direct'
          AND r.definition #>> '{selector,principal_kind}' = g.principal_kind
          AND r.definition #>> '{selector,principal_id}' = g.principal_id
          AND EXISTS (
              SELECT 1 FROM named
              WHERE named.principal_kind = g.principal_kind
                AND named.principal_id = g.principal_id
          )
      );
END
$fn$;
REVOKE ALL ON FUNCTION lodge_private.revoke_rule_grants(uuid, text, text) FROM PUBLIC;
