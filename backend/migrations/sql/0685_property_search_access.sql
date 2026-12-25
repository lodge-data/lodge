-- Return authorized property identifiers before the outer branch, marking and
-- object-policy checks. This preserves partial and numeric indexes whose
-- predicates PostgreSQL cannot push through row-security boundaries.
CREATE FUNCTION lodge_property_value_candidate_ids(
    p_project uuid, p_key text, p_column text, p_operator text, p_values jsonb,
    p_target text DEFAULT 'entity', p_target_ids uuid[] DEFAULT NULL
) RETURNS SETOF uuid LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    tenant uuid := NULLIF(current_setting('lodge.tenant_id', true), '')::uuid;
    project_tenant uuid;
    visible uuid[];
    privileged boolean;
    value_type text;
    value_kind text;
    comparison text;
    predicate text;
    target_column text;
    short_values text[];
    long_values text[];
    long_hashes text[];
    caller_role text := CASE current_setting('role')
        WHEN 'none' THEN session_user ELSE current_setting('role') END;
BEGIN
    target_column := CASE p_target WHEN 'entity' THEN 'entity_id'
        WHEN 'relationship' THEN 'relationship_id' END;
    value_type := CASE p_column WHEN 'value_text' THEN 'text'
        WHEN 'value_number' THEN 'numeric' WHEN 'value_date' THEN 'date'
        WHEN 'value_boolean' THEN 'boolean' END;
    value_kind := CASE p_column WHEN 'value_number' THEN 'number'
        WHEN 'value_boolean' THEN 'boolean' ELSE 'string' END;
    comparison := CASE p_operator WHEN 'eq' THEN '=' WHEN 'neq' THEN '<>'
        WHEN 'gt' THEN '>' WHEN 'gte' THEN '>=' WHEN 'lt' THEN '<' WHEN 'lte' THEN '<=' END;
    IF p_project IS NULL OR p_key IS NULL OR p_key = '' OR value_type IS NULL
       OR target_column IS NULL
       OR p_operator IS NULL OR p_operator NOT IN ('eq', 'neq', 'gt', 'gte', 'lt', 'lte',
                                                  'in', 'between', 'contains')
       OR p_values IS NULL OR jsonb_typeof(p_values) <> 'array' THEN
        RAISE EXCEPTION 'invalid scoped property search' USING ERRCODE = '22023';
    END IF;
    IF jsonb_array_length(p_values) = 0
       OR (p_operator = 'between' AND jsonb_array_length(p_values) <> 2)
       OR (p_operator NOT IN ('in', 'between') AND jsonb_array_length(p_values) <> 1)
       OR (p_operator = 'contains' AND p_column <> 'value_text')
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(p_values) v
                  WHERE jsonb_typeof(v) <> value_kind) THEN
        RAISE EXCEPTION 'invalid property search values' USING ERRCODE = '22023';
    END IF;
    SELECT p.tenant_id INTO project_tenant FROM public.projects p WHERE p.id = p_project;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE') INTO privileged
    FROM pg_roles r JOIN pg_class c ON c.oid = 'public.ontology_property_values'::regclass
    WHERE r.rolname = caller_role;
    IF NOT privileged AND NOT public.lodge_has_access_principal() THEN
        RETURN;
    END IF;
    IF NOT privileged AND tenant IS NOT NULL
       AND project_tenant IS NOT NULL AND tenant <> project_tenant THEN
        RETURN;
    END IF;
    SELECT ARRAY(
        SELECT tuple_id FROM public.principal_visible_tuples
        WHERE project_id = p_project
          AND (tenant_id IS NOT DISTINCT FROM tenant
               OR (tenant_id IS NULL AND project_tenant IS NULL))
          AND principal_kind = NULLIF(current_setting('lodge.principal_kind', true), '')
          AND principal_id = NULLIF(current_setting('lodge.principal_id', true), '')
    ) INTO visible;
    IF p_operator = 'contains' THEN
        predicate := 'v.value_text ILIKE ($3->>0) ESCAPE ''\''';
    ELSIF p_column = 'value_text' AND p_operator IN ('eq', 'in') THEN
        SELECT ARRAY(SELECT value FROM jsonb_array_elements_text(p_values)
                     WHERE octet_length(value) <= 512),
               ARRAY(SELECT value FROM jsonb_array_elements_text(p_values)
                     WHERE octet_length(value) > 512)
            INTO short_values, long_values;
        SELECT ARRAY(SELECT md5(value) FROM unnest(long_values) value) INTO long_hashes;
        IF cardinality(long_values) = 0 THEN
            predicate := 'octet_length(v.value_text) <= 512 AND v.value_text = ANY($9)';
        ELSIF cardinality(short_values) = 0 THEN
            predicate := 'octet_length(v.value_text) > 512 AND md5(v.value_text) = ANY($11) '
                         'AND v.value_text = ANY($10)';
        ELSE
            predicate := '(octet_length(v.value_text) <= 512 AND v.value_text = ANY($9)) '
                'OR (octet_length(v.value_text) > 512 AND md5(v.value_text) = ANY($11) '
                'AND v.value_text = ANY($10))';
        END IF;
    ELSIF p_operator = 'in' THEN
        predicate := format('v.%I = ANY(ARRAY(SELECT value::%s '
                            'FROM jsonb_array_elements_text($3)))', p_column, value_type);
    ELSIF p_operator = 'between' THEN
        predicate := format('v.%I BETWEEN ($3->>0)::%s AND ($3->>1)::%s',
                            p_column, value_type, value_type);
    ELSE
        predicate := format('v.%I %s ($3->>0)::%s', p_column, comparison, value_type);
    END IF;
    RETURN QUERY EXECUTE
        'SELECT v.id FROM public.ontology_property_values v '
        'WHERE v.project_id = $1 AND v.property_name = $2 AND (' || predicate || ') '
        || format('AND v.%I IS NOT NULL AND ($8 IS NULL OR v.%I = ANY($8)) ',
                  target_column, target_column) ||
        'AND ($4 OR ((
            $6 IS NULL OR v.tenant_id = $6 OR (v.tenant_id IS NULL AND ($7 IS NULL OR $7 = $6))
        ) AND (v.access_tuple_id IS NULL OR v.access_tuple_id = ANY($5))))'
        USING p_project, p_key, p_values, privileged, visible, tenant, project_tenant,
              p_target_ids, short_values, long_values, long_hashes;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_property_value_candidate_ids(uuid, text, text, text, jsonb, text, uuid[])
    FROM PUBLIC;
