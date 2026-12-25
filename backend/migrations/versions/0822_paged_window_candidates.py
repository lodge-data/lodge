"""Page windowed candidates in source order without exposing hidden fields."""

from __future__ import annotations

import importlib

from alembic import op

revision = "0822"
down_revision = "0821"
branch_labels = None
depends_on = None

_OLD_SIGNATURE = (
    "uuid,uuid,text,text[],integer,jsonb,timestamp without time zone,timestamp without time zone"
)
_SIGNATURE = f"{_OLD_SIGNATURE},uuid"
_SYSTEM_NAME = "lodge_private.lodge_system_window_timeseries_candidates"

_SYSTEM_FUNCTION = """
CREATE FUNCTION lodge_private.lodge_system_window_timeseries_candidates(
    p_project uuid, p_tenant uuid, p_property text, p_values text[], p_limit integer,
    p_filters jsonb, p_start timestamp without time zone,
    p_end timestamp without time zone, p_after uuid
) RETURNS TABLE(usable boolean, source_ref_id uuid)
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF p_project IS NULL OR p_property IS NULL OR p_values IS NULL OR p_limit IS NULL
       OR cardinality(p_values) NOT BETWEEN 1 AND 8 OR p_limit NOT BETWEEN 1 AND 25001
       OR p_filters IS NULL OR jsonb_typeof(p_filters) <> 'object'
       OR p_start IS NULL OR p_end IS NULL OR p_start > p_end THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
    IF (SELECT count(*) FROM jsonb_each(p_filters)) > 4 OR EXISTS (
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
    RETURN QUERY
    WITH filters AS MATERIALIZED (
        SELECT f.key, ARRAY(SELECT jsonb_array_elements_text(f.value)) AS values
        FROM jsonb_each(p_filters) f
    ), seed AS MATERIALIZED (
        SELECT cache.source_ref_id
        FROM public.entity_timeseries_cache cache
        JOIN public.entity_timeseries_source_refs source ON source.id = cache.source_ref_id
        WHERE source.project_id = p_project
          AND source.tenant_id IS NOT DISTINCT FROM p_tenant
          AND (p_after IS NULL OR source.id > p_after)
          AND cache.property_name = p_property
          AND cardinality(array_remove(cache.observed_at, NULL)) > 0
          AND (array_remove(cache.observed_at, NULL))[1] <= p_end
          AND (array_remove(cache.observed_at, NULL))[
              cardinality(array_remove(cache.observed_at, NULL))] >= p_start
          AND NOT EXISTS (
              SELECT 1 FROM filters f WHERE NOT EXISTS (
                  SELECT 1 FROM public.entity_timeseries_cache grouped
                  WHERE grouped.source_ref_id = cache.source_ref_id
                    AND grouped.property_name = f.key
                    AND grouped.value_string && f.values
              )
          )
        LIMIT 100001
    ), overflow AS MATERIALIZED (
        SELECT count(*) > 100000 AS exceeded FROM seed
    )
    SELECT false, NULL::uuid FROM overflow WHERE overflow.exceeded
    UNION ALL
    SELECT true, seed.source_ref_id FROM seed WHERE NOT (SELECT exceeded FROM overflow)
    ORDER BY 2 NULLS FIRST LIMIT p_limit;
    IF NOT FOUND THEN RETURN QUERY SELECT true, NULL::uuid; END IF;
END
$fn$;
"""


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError("Unexpected window candidate definition")
    return source.replace(old, new)


def _definition() -> str:
    previous = importlib.import_module(
        "backend.migrations.versions.0821_window_timeseries_candidates"
    )
    function = previous._definition().replace(
        "lodge_window_timeseries_candidates(", "lodge_paged_window_timeseries_candidates("
    )
    function = function.replace(_OLD_SIGNATURE + ")", _SIGNATURE + ")")
    function = _replace_once(
        function,
        "p_end timestamp without time zone\n) RETURNS TABLE",
        "p_end timestamp without time zone, p_after uuid\n) RETURNS TABLE",
    )
    function = _replace_once(
        function,
        "WHERE source.project_id = p_project\n",
        "WHERE source.project_id = p_project\n"
        "        AND (p_after IS NULL OR source.id > p_after)\n",
    )
    return _replace_once(
        function,
        "      LIMIT p_limit;\n    IF NOT FOUND THEN",
        "      ORDER BY 2 NULLS FIRST LIMIT p_limit;\n    IF NOT FOUND THEN",
    )


def upgrade() -> None:
    op.execute(_definition())
    op.execute(_SYSTEM_FUNCTION)
    op.execute(f"REVOKE ALL ON FUNCTION {_SYSTEM_NAME}({_SIGNATURE}) FROM PUBLIC")
    op.execute(
        "DO $revoke$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lodge_app') THEN "
        f"REVOKE ALL ON FUNCTION {_SYSTEM_NAME}({_SIGNATURE}) "
        "FROM lodge_app; END IF; END $revoke$;"
    )


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {_SYSTEM_NAME}({_SIGNATURE})")
    op.execute(
        f"DROP FUNCTION IF EXISTS public.lodge_paged_window_timeseries_candidates({_SIGNATURE})"
    )
