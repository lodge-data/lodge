-- Metadata-only access columns need statistics even when existing rows were
-- not rewritten. Otherwise RLS's IS NULL predicate gets the default estimate.
DO $statistics$
DECLARE
    targets jsonb;
    authorized boolean;
    target jsonb;
    previous_lock_timeout text := current_setting('lock_timeout');
BEGIN
    SELECT jsonb_agg(jsonb_build_object(
               'schema', governed.schema_name,
               'table', governed.table_name,
               'columns', governed.columns
           ) ORDER BY governed.table_name),
           bool_and(governed.can_analyze)
      INTO targets, authorized
    FROM (
        SELECT namespace.nspname AS schema_name, relation.relname AS table_name,
               string_agg(format('%I', attribute.attname), ', ' ORDER BY attribute.attname)
                   AS columns,
               role.rolsuper OR pg_has_role(role.oid, relation.relowner, 'USAGE') AS can_analyze
        FROM pg_class relation
        JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
        JOIN pg_attribute attribute ON attribute.attrelid = relation.oid
        JOIN pg_roles role ON role.rolname = current_user
        WHERE namespace.nspname = 'public' AND relation.relkind IN ('r', 'p')
          AND attribute.attname IN ('access_tuple_id', 'own_access_tuple_id')
          AND attribute.attnum > 0 AND NOT attribute.attisdropped
          AND EXISTS (
              SELECT 1 FROM pg_policy policy WHERE policy.polrelid = relation.oid
                AND policy.polname IN (
                    'lodge_record_access', 'lodge_vector_access', 'lodge_endpoint_access'
                )
          )
        GROUP BY namespace.nspname, relation.relname, role.rolsuper, role.oid, relation.relowner
    ) governed;
    IF authorized IS FALSE THEN
        RAISE EXCEPTION 'refreshing access statistics requires the table owner'
            USING ERRCODE = '42501';
    END IF;
    PERFORM set_config('lock_timeout', '2s', true);
    FOR target IN SELECT value FROM jsonb_array_elements(COALESCE(targets, '[]'::jsonb)) LOOP
        EXECUTE format('ANALYZE %I.%I (%s)',
            target->>'schema', target->>'table', target->>'columns');
        RAISE NOTICE 'Refreshed access statistics for %.% (%)',
            target->>'schema', target->>'table', target->>'columns';
    END LOOP;
    PERFORM set_config('lock_timeout', previous_lock_timeout, true);
END
$statistics$;
