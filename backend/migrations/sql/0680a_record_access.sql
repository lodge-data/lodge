CREATE FUNCTION lodge_combine_access_tuples(p_project uuid, p_tuples uuid[])
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    requirements jsonb;
    markings uuid[];
    expected integer;
    found integer;
BEGIN
    SELECT count(DISTINCT value) INTO expected FROM unnest(p_tuples) value WHERE value IS NOT NULL;
    IF expected = 0 THEN
        RETURN NULL;
    END IF;
    SELECT count(*) INTO found FROM public.access_tuples
        WHERE id = ANY(p_tuples) AND project_id = p_project;
    IF found <> expected THEN
        RAISE EXCEPTION 'invalid access requirement references' USING ERRCODE = '23514';
    END IF;
    IF expected = 1 THEN
        RETURN (SELECT id FROM public.access_tuples WHERE id = ANY(p_tuples) AND project_id = p_project);
    END IF;
    SELECT coalesce(jsonb_agg(DISTINCT r.value), '[]'::jsonb) INTO requirements
    FROM public.access_tuples t CROSS JOIN LATERAL jsonb_array_elements(t.scope_requirements) r(value)
    WHERE t.id = ANY(p_tuples);
    SELECT ARRAY(
        SELECT DISTINCT m FROM public.access_tuples t CROSS JOIN LATERAL unnest(t.markings) m
        WHERE t.id = ANY(p_tuples) ORDER BY m
    ) INTO markings;
    RETURN public.lodge_intern_access_tuple(p_project, requirements, markings);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_combine_access_tuples(uuid, uuid[]) FROM PUBLIC;

CREATE FUNCTION lodge_record_access_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    parent_id uuid;
    parent_tuple uuid;
    parent_project uuid;
    parent_tenant uuid;
    owning_project uuid;
    input_tuples uuid[];
    parent_index integer := 0;
    matched integer;
    privileged boolean;
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE') INTO privileged
    FROM pg_roles r JOIN pg_class c ON c.oid = TG_RELID WHERE r.rolname = current_user;
    IF NOT privileged THEN
        IF (TG_OP = 'INSERT' AND (
            NEW.own_access_tuple_id IS NOT NULL OR NEW.access_tuple_id IS NOT NULL
        )) OR (TG_OP = 'UPDATE' AND (
            NEW.own_access_tuple_id IS DISTINCT FROM OLD.own_access_tuple_id
            OR NEW.access_tuple_id IS DISTINCT FROM OLD.access_tuple_id
        )) THEN
            RAISE EXCEPTION 'record access can only be changed by governance'
                USING ERRCODE = '42501';
        END IF;
    END IF;
    owning_project := (to_jsonb(NEW)->>'project_id')::uuid;
    input_tuples := ARRAY[NEW.own_access_tuple_id];
    WHILE parent_index < TG_NARGS LOOP
        parent_id := (to_jsonb(NEW)->>TG_ARGV[parent_index + 1])::uuid;
        IF parent_id IS NOT NULL THEN
            EXECUTE format(
                'SELECT access_tuple_id, (to_jsonb(p)->>''project_id'')::uuid, tenant_id '
                'FROM public.%I p WHERE id = $1', TG_ARGV[parent_index]
            ) INTO parent_tuple, parent_project, parent_tenant USING parent_id;
            GET DIAGNOSTICS matched = ROW_COUNT;
            IF matched <> 1 THEN
                RAISE EXCEPTION 'invalid or unavailable access parent' USING ERRCODE = '23514';
            END IF;
            IF owning_project IS NULL THEN
                owning_project := parent_project;
            ELSIF parent_project IS DISTINCT FROM owning_project THEN
                RAISE EXCEPTION 'access parent belongs to another project' USING ERRCODE = '23514';
            END IF;
            IF NEW.tenant_id IS NULL THEN
                NEW.tenant_id := parent_tenant;
            ELSIF NEW.tenant_id IS DISTINCT FROM parent_tenant AND parent_tenant IS NOT NULL THEN
                RAISE EXCEPTION 'access parent belongs to another tenant' USING ERRCODE = '23514';
            END IF;
            input_tuples := array_append(input_tuples, parent_tuple);
        END IF;
        parent_index := parent_index + 2;
    END LOOP;
    IF owning_project IS NULL THEN
        IF TG_NARGS = 0 AND NEW.own_access_tuple_id IS NULL THEN
            -- Personal drafts and conversations can exist before placement in
            -- a project. They cannot carry project-governed requirements.
            NEW.access_tuple_id := NULL;
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'record requires an owning project' USING ERRCODE = '23514';
    END IF;
    IF NEW.own_access_tuple_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.access_tuples t
        WHERE t.id = NEW.own_access_tuple_id AND t.project_id = owning_project
    ) AND privileged THEN
        RAISE EXCEPTION 'record access tuple belongs to another project' USING ERRCODE = '23514';
    END IF;
    NEW.access_tuple_id := public.lodge_combine_access_tuples(owning_project, input_tuples);
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_propagate_record_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    index integer := 0;
BEGIN
    WHILE index < TG_NARGS LOOP
        EXECUTE format(
            'UPDATE public.%I SET access_tuple_id = access_tuple_id WHERE %I = $1',
            TG_ARGV[index], TG_ARGV[index + 1]
        ) USING NEW.id;
        index := index + 2;
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_propagate_record_access() FROM PUBLIC;
