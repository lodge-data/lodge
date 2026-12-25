"""Batch field authorization and intersect indexed time-series candidates."""

from pathlib import Path

from alembic import op

revision = "0810"
down_revision = "0809"
branch_labels = None
depends_on = None


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError("Unexpected frozen candidate function definition")
    return source.replace(old, new)


def _definition() -> str:
    source = (
        Path(__file__).parents[1] / "sql" / "0794_indexed_timeseries_candidates.sql"
    ).read_text()
    function = source[
        source.index("CREATE OR REPLACE FUNCTION public.lodge_indexed_timeseries_candidates(") :
    ]
    function = function.replace(
        "lodge_indexed_timeseries_candidates(", "lodge_filtered_timeseries_candidates("
    )
    function = function.replace(
        "uuid,uuid,text,text[],integer)", "uuid,uuid,text,text[],integer,jsonb)"
    )
    function = _replace_once(
        function,
        "p_project uuid, p_tenant uuid, p_property text, p_values text[], p_limit integer\n",
        "p_project uuid, p_tenant uuid, p_property text, p_values text[], p_limit integer,\n"
        "    p_filters jsonb\n",
    )
    function = _replace_once(
        function,
        "OR cardinality(p_values) NOT BETWEEN 1 AND 8 OR p_limit NOT BETWEEN 1 AND 257",
        "OR cardinality(p_values) NOT BETWEEN 1 AND 8 OR p_limit NOT BETWEEN 1 AND 25001\n"
        "       OR p_filters IS NULL OR jsonb_typeof(p_filters) <> 'object'",
    )
    function = _replace_once(
        function,
        "    -- Do not acquire locks for callers lacking the underlying read privileges.",
        """    IF (SELECT count(*) FROM jsonb_each(p_filters)) > 4 OR EXISTS (
        SELECT 1 FROM jsonb_each(p_filters) f WHERE jsonb_typeof(f.value) <> 'array'
    ) THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
    IF EXISTS (
        SELECT 1 FROM jsonb_each(p_filters) f
        WHERE jsonb_array_length(f.value) NOT BETWEEN 1 AND 2500
           OR EXISTS (SELECT 1 FROM jsonb_array_elements(f.value) v
                      WHERE jsonb_typeof(v) <> 'string')
    ) THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
    -- Do not acquire locks for callers lacking the underlying read privileges.""",
    )
    # Batching is equivalent to per-entity RLS only for this reviewed helper.
    # A later helper change falls back to the ordinary row-secured path.
    helper_guard = """    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc proc
        JOIN pg_catalog.pg_language language ON language.oid = proc.prolang
        WHERE proc.oid = to_regprocedure('public.lodge_hidden_properties(text,uuid[])')
          AND proc.prosecdef AND proc.provolatile = 's' AND language.lanname = 'sql'
          AND proc.proconfig = ARRAY['search_path=pg_catalog, public, pg_temp']::text[]
          AND encode(public.digest(convert_to(proc.prosrc, 'UTF8'), 'sha256'), 'hex') =
            '8f9941f08f25c9837aac46605ea4bb37a3564a8cca1c9907723e4b9f12a04964'
    ) THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
"""
    start = function.index("    RETURN QUERY\n      SELECT true, cache.source_ref_id")
    end = function.index("    IF NOT FOUND THEN", start)
    seed = function[start:end]
    seed = _replace_once(
        seed,
        "    RETURN QUERY\n      SELECT true, cache.source_ref_id",
        "SELECT cache.source_ref_id, cache.entity_id, cache.property_name",
    )
    seed = _replace_once(
        seed,
        """        AND NOT EXISTS (
            SELECT 1 FROM public.lodge_hidden_properties('entity', ARRAY[cache.entity_id]) hidden
            WHERE hidden.property_name = cache.property_name)
""",
        "",
    )
    seed = _replace_once(seed, "      LIMIT p_limit;", "      LIMIT 100001")
    query = """    RETURN QUERY
      WITH seed_raw AS MATERIALIZED (
        __SEED__
      ), seed_hidden AS MATERIALIZED (
        SELECT * FROM public.lodge_hidden_properties('entity', ARRAY(
          SELECT DISTINCT entity_id FROM seed_raw WHERE entity_id IS NOT NULL))
      ), seed AS MATERIALIZED (
        SELECT raw.source_ref_id FROM seed_raw raw
        WHERE NOT EXISTS (SELECT 1 FROM seed_hidden hidden
                          WHERE hidden.target_id = raw.entity_id
                            AND hidden.property_name = raw.property_name)
      ), required_filters AS MATERIALIZED (
        SELECT filter.key, ARRAY(SELECT jsonb_array_elements_text(filter.value)) AS values
        FROM jsonb_each(p_filters) filter
      ), matches AS MATERIALIZED (
        SELECT filter.key, matched.source_ref_id, matched.entity_id, matched.access_tuple_id
        FROM required_filters filter
        CROSS JOIN LATERAL (
          SELECT cache.source_ref_id, cache.entity_id, cache.access_tuple_id
          FROM public.entity_timeseries_cache cache
          WHERE cache.property_name = filter.key AND cache.value_string IS NOT NULL
            AND cache.value_string && filter.values
            AND (tenant IS NULL OR cache.tenant_id = tenant)
          LIMIT 100001
        ) matched
      ), overflow AS MATERIALIZED (
        SELECT (SELECT count(*) > 100000 FROM seed_raw) OR EXISTS (
          SELECT 1 FROM matches GROUP BY key HAVING count(*) > 100000
        ) AS exceeded
      ), intersection AS MATERIALIZED (
        SELECT seed.source_ref_id FROM seed WHERE NOT EXISTS (SELECT 1 FROM required_filters)
        UNION ALL
        SELECT seed.source_ref_id FROM seed JOIN matches USING (source_ref_id)
        GROUP BY seed.source_ref_id
        HAVING count(DISTINCT matches.key) = (SELECT count(*) FROM required_filters)
      ), relevant AS MATERIALIZED (
        SELECT matches.* FROM matches JOIN intersection USING (source_ref_id)
      ), hidden AS MATERIALIZED (
        SELECT * FROM public.lodge_hidden_properties('entity', ARRAY(
          SELECT DISTINCT entity_id FROM relevant WHERE entity_id IS NOT NULL))
      ), checked AS MATERIALIZED (
        SELECT matched.source_ref_id, matched.key,
          (NOT COALESCE(matched.entity_id IS NULL OR matched.entity_id <> ALL (
                 ARRAY(SELECT public.lodge_access_held_ids('entity'))), false)
           OR EXISTS (SELECT 1 FROM hidden
                      WHERE hidden.target_id = matched.entity_id
                        AND hidden.property_name = matched.key)
           OR (matched.access_tuple_id IS NOT NULL AND NOT EXISTS (
             SELECT 1 FROM public.principal_visible_tuples visible
             WHERE visible.tuple_id = matched.access_tuple_id
               AND visible.principal_kind = current_setting('lodge.principal_kind', true)
               AND visible.principal_id = current_setting('lodge.principal_id', true)
               AND (visible.tenant_id IS NOT DISTINCT FROM tenant OR (
                 visible.tenant_id IS NULL AND EXISTS (
                   SELECT 1 FROM public.projects project
                   WHERE project.id = visible.project_id AND project.tenant_id IS NULL)))
           ))) AS is_denied
        FROM relevant matched
      ), denied AS MATERIALIZED (
        SELECT checked.source_ref_id FROM checked
        GROUP BY checked.source_ref_id, checked.key HAVING bool_and(checked.is_denied)
      )
      SELECT false, NULL::uuid FROM overflow WHERE overflow.exceeded
      UNION ALL
      SELECT true, intersection.source_ref_id FROM intersection
      WHERE NOT (SELECT exceeded FROM overflow)
        AND NOT EXISTS (SELECT 1 FROM denied
                        WHERE denied.source_ref_id = intersection.source_ref_id)
      LIMIT p_limit;
""".replace("__SEED__", seed)
    return function[:start] + helper_guard + query + function[end:]


def upgrade() -> None:
    op.execute(_definition())


def downgrade() -> None:
    import importlib

    importlib.import_module(
        "backend.migrations.versions.0808_filtered_timeseries_candidates"
    ).upgrade()
