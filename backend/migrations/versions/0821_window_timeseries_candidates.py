"""Bound candidate discovery by the requested observation window.

The window probe retains the filtered probe's reviewed policy guards and
batched field checks. Its anchor seed is only a candidate: the caller still
checks branch, live transaction, and freshness before using a source. The
selected filter values remain an argument for the existing bounded probe
contract; all group filters are checked through ``p_filters``.
"""

from __future__ import annotations

import importlib

from alembic import op

revision = "0821"
down_revision = "0820"
branch_labels = None
depends_on = None

_SIGNATURE = (
    "uuid,uuid,text,text[],integer,jsonb,timestamp without time zone,timestamp without time zone"
)


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError("Unexpected filtered candidate definition")
    return source.replace(old, new)


def _definition() -> str:
    filtered = importlib.import_module(
        "backend.migrations.versions.0810_batch_filtered_timeseries_candidates"
    )
    project_read = importlib.import_module("backend.migrations.versions.0818_project_read_access")
    function = (
        filtered._definition()
        .replace("lodge_filtered_timeseries_candidates(", "lodge_window_timeseries_candidates(")
        .replace("uuid,uuid,text,text[],integer,jsonb)", f"{_SIGNATURE})")
    )
    function = _replace_once(
        function,
        "    p_filters jsonb\n) RETURNS TABLE",
        "    p_filters jsonb, p_start timestamp without time zone, "
        "p_end timestamp without time zone\n) RETURNS TABLE",
    )
    function = _replace_once(
        function,
        "       OR p_filters IS NULL OR jsonb_typeof(p_filters) <> 'object'",
        "       OR p_filters IS NULL OR jsonb_typeof(p_filters) <> 'object'\n"
        "       OR p_start IS NULL OR p_end IS NULL OR p_start > p_end",
    )
    function = _replace_once(
        function,
        project_read._ANCHOR,
        project_read._PROJECT_READ + project_read._ANCHOR,
    )
    function = _replace_once(
        function,
        "    IF NOT EXISTS (\n        SELECT 1 FROM pg_catalog.pg_proc proc",
        """    IF NOT COALESCE(has_column_privilege(
        CASE current_setting('role') WHEN 'none' THEN session_user ELSE current_setting('role') END,
        'public.entity_timeseries_cache', 'observed_at', 'SELECT'), false) THEN
        RETURN QUERY SELECT false, NULL::uuid;
        RETURN;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc proc""",
    )
    function = _replace_once(
        function,
        """        AND cache.property_name = p_property
        AND cache.value_string IS NOT NULL
        AND cache.value_string && p_values""",
        """        AND cache.property_name = p_property
        AND cardinality(array_remove(cache.observed_at, NULL)) > 0
        AND (array_remove(cache.observed_at, NULL))[1] <= p_end
        AND (array_remove(cache.observed_at, NULL))[
            cardinality(array_remove(cache.observed_at, NULL))] >= p_start""",
    )
    return _replace_once(
        function,
        """          FROM public.entity_timeseries_cache cache
          WHERE cache.property_name = filter.key""",
        """          FROM public.entity_timeseries_cache cache
          JOIN seed narrowed ON narrowed.source_ref_id = cache.source_ref_id
          WHERE cache.property_name = filter.key""",
    )


def upgrade() -> None:
    op.execute(_definition())


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS public.lodge_window_timeseries_candidates({_SIGNATURE})")
