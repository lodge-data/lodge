CREATE TABLE vector_access_collections (table_name text PRIMARY KEY);
ALTER TABLE vector_access_collections ENABLE ROW LEVEL SECURITY;

CREATE FUNCTION lodge_vector_access_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    source_table text;
    source_field text;
    parent_tuple uuid;
    source_project uuid;
    source_tenant uuid;
    supplied_project uuid;
    count integer;
    privileged boolean;
BEGIN
    SELECT r.rolsuper OR r.rolbypassrls OR pg_has_role(r.oid, c.relowner, 'USAGE') INTO privileged
    FROM pg_roles r JOIN pg_class c ON c.oid = TG_RELID WHERE r.rolname = current_user;
    IF NOT privileged AND (
        (TG_OP = 'INSERT' AND NEW.own_access_tuple_id IS NOT NULL)
        OR (TG_OP = 'UPDATE' AND NEW.own_access_tuple_id IS DISTINCT FROM OLD.own_access_tuple_id)
    ) THEN
        RAISE EXCEPTION 'vector access can only be changed by governance' USING ERRCODE = '42501';
    END IF;
    CASE TG_TABLE_NAME
        WHEN 'document_embeddings' THEN source_field := 'document_id';
        WHEN 'document_workspace_embeddings' THEN source_field := 'workspace_id';
        WHEN 'entity_profile_vectors' THEN source_field := 'entity_id';
        ELSE
            SELECT count(*) INTO count FROM unnest(ARRAY['document_id', 'workspace_id', 'entity_id']) f
                WHERE NULLIF(NEW.metadata->>f, '') IS NOT NULL;
            IF count <> 1 THEN
                RAISE EXCEPTION 'vectors require one unambiguous source asset' USING ERRCODE = '23514';
            END IF;
            SELECT f INTO source_field FROM unnest(ARRAY['document_id', 'workspace_id', 'entity_id']) f
                WHERE NULLIF(NEW.metadata->>f, '') IS NOT NULL;
    END CASE;
    source_table := CASE source_field
        WHEN 'document_id' THEN 'documents'
        WHEN 'workspace_id' THEN 'document_workspaces'
        WHEN 'entity_id' THEN 'entities'
    END;
    NEW.access_source_kind := source_table;
    NEW.access_source_id := (NEW.metadata->>source_field)::uuid;
    IF NEW.access_source_id IS NULL THEN
        RAISE EXCEPTION 'vector source identifier is required' USING ERRCODE = '23514';
    END IF;
    EXECUTE format('SELECT access_tuple_id, project_id, tenant_id FROM public.%I WHERE id = $1',
                   source_table)
        INTO parent_tuple, source_project, source_tenant USING NEW.access_source_id;
    GET DIAGNOSTICS count = ROW_COUNT;
    IF count <> 1 THEN
        RAISE EXCEPTION 'invalid or unavailable vector source' USING ERRCODE = '23514';
    END IF;
    IF source_tenant IS NULL THEN
        SELECT tenant_id INTO source_tenant FROM public.projects WHERE id = source_project;
    END IF;
    supplied_project := NULLIF(NEW.metadata->>'project_id', '')::uuid;
    IF supplied_project IS NOT NULL AND supplied_project <> source_project THEN
        RAISE EXCEPTION 'vector source belongs to another project' USING ERRCODE = '23514';
    END IF;
    IF NULLIF(NEW.metadata->>'tenant_id', '') IS NOT NULL
       AND (NEW.metadata->>'tenant_id')::uuid IS DISTINCT FROM source_tenant THEN
        RAISE EXCEPTION 'vector source belongs to another tenant' USING ERRCODE = '23514';
    END IF;
    NEW.project_id := source_project;
    NEW.tenant_id := source_tenant;
    NEW.metadata := NEW.metadata || jsonb_build_object('project_id', source_project);
    NEW.access_tuple_id := public.lodge_combine_access_tuples(
        source_project, ARRAY[NEW.own_access_tuple_id, parent_tuple]
    );
    NEW.access_source_valid := true;
    RETURN NEW;
END
$fn$;

CREATE FUNCTION lodge_secure_vector_collection(p_name text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    relation regclass;
    source record;
BEGIN
    IF p_name !~ '^[a-z_][a-z0-9_]{0,48}$' THEN
        RAISE EXCEPTION 'invalid vector collection name' USING ERRCODE = '22023';
    END IF;
    relation := to_regclass(format('public.%I', p_name));
    IF relation IS NULL OR (
        SELECT count(*) FROM pg_attribute a
        WHERE a.attrelid = relation AND NOT a.attisdropped AND (
            (a.attname = 'metadata' AND a.atttypid = 'jsonb'::regtype)
            OR (a.attname = 'embedding' AND a.atttypid = 'vector'::regtype)
            OR (a.attname IN ('id', 'content') AND a.atttypid = 'text'::regtype)
        )
    ) <> 4 THEN
        RAISE EXCEPTION 'not a vector collection' USING ERRCODE = '23514';
    END IF;
    IF EXISTS (SELECT 1 FROM public.vector_access_collections WHERE table_name = p_name) THEN
        RETURN;
    END IF;
    EXECUTE format('ALTER TABLE public.%I ADD COLUMN tenant_id uuid, '
                   'ADD COLUMN project_id uuid REFERENCES public.projects(id) ON DELETE CASCADE, '
                   'ADD COLUMN own_access_tuple_id uuid REFERENCES public.access_tuples(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED, '
                   'ADD COLUMN access_tuple_id uuid REFERENCES public.access_tuples(id) ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED, '
                   'ADD COLUMN access_source_kind text, ADD COLUMN access_source_id uuid, '
                   'ADD COLUMN access_source_valid boolean NOT NULL DEFAULT false', p_name);
    FOR source IN SELECT * FROM (VALUES
        ('documents', 'document_id'), ('document_workspaces', 'workspace_id'), ('entities', 'entity_id')
    ) AS sources(relation, field) LOOP
        -- Preserve unresolved legacy vectors, but keep them outside all reads
        -- until a source-backed reindex supplies their access evidence.
        EXECUTE format(
            'UPDATE public.%I v SET tenant_id = coalesce(p.tenant_id, '
            '(SELECT tenant_id FROM public.projects WHERE id = p.project_id)), project_id = p.project_id, '
            'access_tuple_id = p.access_tuple_id, access_source_kind = $1, '
            'access_source_id = p.id, access_source_valid = true '
            'FROM public.%I p WHERE v.metadata->>$2 = p.id::text '
            'AND NOT v.access_source_valid '
            'AND CASE $3 WHEN ''document_embeddings'' THEN $2 = ''document_id'' '
            'WHEN ''document_workspace_embeddings'' THEN $2 = ''workspace_id'' '
            'WHEN ''entity_profile_vectors'' THEN $2 = ''entity_id'' '
            'ELSE (SELECT count(*) FROM unnest(ARRAY[''document_id'', ''workspace_id'', ''entity_id'']) f '
            'WHERE NULLIF(v.metadata->>f, '''') IS NOT NULL) = 1 END '
            'AND (v.metadata->>''project_id'' IS NULL OR v.metadata->>''project_id'' = p.project_id::text) '
            'AND (v.metadata->>''tenant_id'' IS NULL OR v.metadata->>''tenant_id'' = '
            'coalesce(p.tenant_id, (SELECT tenant_id FROM public.projects WHERE id = p.project_id))::text)',
            p_name, source.relation
        ) USING source.relation, source.field, p_name;
    END LOOP;
    EXECUTE format('CREATE INDEX %I ON public.%I(access_source_kind, access_source_id)',
                   'ix_' || p_name || '_access_source', p_name);
    EXECUTE format('CREATE INDEX %I ON public.%I(access_tuple_id)',
                   'ix_' || p_name || '_access_tuple', p_name);
    EXECUTE format('CREATE TRIGGER lodge_vector_access BEFORE INSERT OR UPDATE ON public.%I '
                   'FOR EACH ROW EXECUTE FUNCTION public.lodge_vector_access_guard()', p_name);
    IF EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public'
               AND tablename = 'entities' AND policyname = 'lodge_record_access') THEN
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', p_name);
    END IF;
    EXECUTE format('CREATE POLICY lodge_tenant_read_open ON public.%I FOR SELECT USING (true)', p_name);
    EXECUTE format('CREATE POLICY lodge_tenant_insert ON public.%I FOR INSERT WITH CHECK (true)', p_name);
    EXECUTE format('CREATE POLICY lodge_tenant_update ON public.%I FOR UPDATE USING (true) WITH CHECK (true)', p_name);
    EXECUTE format('CREATE POLICY lodge_tenant_delete ON public.%I FOR DELETE USING (true)', p_name);
    EXECUTE format(
        'CREATE POLICY lodge_vector_access ON public.%I AS RESTRICTIVE FOR ALL USING ('
        '(SELECT public.lodge_has_access_principal()) AND access_source_valid AND ((SELECT NULLIF(current_setting(''lodge.tenant_id'', true), '''')) '
        'IS NULL OR tenant_id IS NOT DISTINCT FROM '
        '(SELECT NULLIF(current_setting(''lodge.tenant_id'', true), '''')::uuid) '
        'OR (tenant_id IS NULL AND project_id = ANY(ARRAY('
        'SELECT id FROM public.projects WHERE tenant_id IS NULL)))) '
        'AND (access_tuple_id IS NULL OR access_tuple_id = ANY(ARRAY('
        'SELECT tuple_id FROM public.principal_visible_tuples)))) '
        'WITH CHECK ((SELECT public.lodge_has_access_principal()) AND access_source_valid AND '
        '((SELECT NULLIF(current_setting(''lodge.tenant_id'', true), '''')) '
        'IS NULL OR tenant_id IS NOT DISTINCT FROM '
        '(SELECT NULLIF(current_setting(''lodge.tenant_id'', true), '''')::uuid) '
        'OR (tenant_id IS NULL AND project_id = ANY(ARRAY('
        'SELECT id FROM public.projects WHERE tenant_id IS NULL)))) '
        'AND (access_tuple_id IS NULL OR access_tuple_id = ANY(ARRAY('
        'SELECT tuple_id FROM public.principal_visible_tuples))))', p_name
    );
    INSERT INTO public.vector_access_collections(table_name) VALUES(p_name);
END
$fn$;
REVOKE ALL ON FUNCTION lodge_secure_vector_collection(text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION lodge_ensure_vector_collection(
    p_name text, p_dimension integer, p_index_max_dimension integer
) RETURNS void LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    index_name text := 'idx_' || p_name || '_embedding';
BEGIN
    IF p_name !~ '^[a-z_][a-z0-9_]{0,48}$' OR p_dimension IS NULL OR p_dimension <= 0 THEN
        RAISE EXCEPTION 'invalid vector collection definition' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        RAISE EXCEPTION 'the vector extension is not installed' USING ERRCODE = '0A000';
    END IF;
    IF to_regclass(format('public.%I', p_name)) IS NULL THEN
        EXECUTE format(
            'CREATE TABLE public.%I (id text PRIMARY KEY, embedding vector(%s), '
            'metadata jsonb NOT NULL DEFAULT ''{}''::jsonb, content text NOT NULL DEFAULT '''')',
            p_name, p_dimension
        );
    END IF;
    PERFORM public.lodge_secure_vector_collection(p_name);
    IF p_dimension <= p_index_max_dimension AND to_regclass(format('public.%I', index_name)) IS NULL THEN
        EXECUTE format('CREATE INDEX %I ON public.%I '
                       'USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)', index_name, p_name);
    END IF;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_ensure_vector_collection(text, integer, integer) FROM PUBLIC;

CREATE FUNCTION lodge_propagate_vector_access() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE
    collection record;
    source_id uuid;
    identity_patch jsonb;
BEGIN
    IF TG_OP = 'DELETE' THEN
        source_id := OLD.id;
    ELSE
        source_id := NEW.id;
        identity_patch := jsonb_build_object(
            'project_id', NEW.project_id,
            'tenant_id', coalesce(NEW.tenant_id, (
                SELECT tenant_id FROM public.projects WHERE id = NEW.project_id
            ))
        );
    END IF;
    FOR collection IN SELECT table_name FROM public.vector_access_collections LOOP
        IF TG_OP = 'DELETE' THEN
            EXECUTE format('DELETE FROM public.%I '
                           'WHERE access_source_kind = $1 AND access_source_id = $2',
                           collection.table_name) USING TG_TABLE_NAME, source_id;
        ELSE
            EXECUTE format('UPDATE public.%I SET metadata = metadata || $3 '
                           'WHERE access_source_kind = $1 AND access_source_id = $2',
                           collection.table_name) USING TG_TABLE_NAME, source_id, identity_patch;
        END IF;
    END LOOP;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION lodge_propagate_vector_access() FROM PUBLIC;

CREATE TRIGGER lodge_propagate_vector_access AFTER UPDATE ON documents
FOR EACH ROW WHEN (OLD.access_tuple_id IS DISTINCT FROM NEW.access_tuple_id
                   OR OLD.project_id IS DISTINCT FROM NEW.project_id
                   OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id)
EXECUTE FUNCTION lodge_propagate_vector_access();
CREATE TRIGGER lodge_propagate_vector_access AFTER UPDATE ON document_workspaces
FOR EACH ROW WHEN (OLD.access_tuple_id IS DISTINCT FROM NEW.access_tuple_id
                   OR OLD.project_id IS DISTINCT FROM NEW.project_id
                   OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id)
EXECUTE FUNCTION lodge_propagate_vector_access();
CREATE TRIGGER lodge_propagate_vector_access AFTER UPDATE ON entities
FOR EACH ROW WHEN (OLD.access_tuple_id IS DISTINCT FROM NEW.access_tuple_id
                   OR OLD.project_id IS DISTINCT FROM NEW.project_id
                   OR OLD.tenant_id IS DISTINCT FROM NEW.tenant_id)
EXECUTE FUNCTION lodge_propagate_vector_access();

CREATE TRIGGER lodge_delete_vector_access AFTER DELETE ON documents
FOR EACH ROW EXECUTE FUNCTION lodge_propagate_vector_access();

CREATE TRIGGER lodge_delete_vector_access AFTER DELETE ON document_workspaces
FOR EACH ROW EXECUTE FUNCTION lodge_propagate_vector_access();

CREATE TRIGGER lodge_delete_vector_access AFTER DELETE ON entities
FOR EACH ROW EXECUTE FUNCTION lodge_propagate_vector_access();
