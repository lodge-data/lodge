"""Intersect bounded cohort filters inside the reviewed candidate boundary."""

from pathlib import Path

from alembic import op

revision = "0808"
down_revision = "0807"
branch_labels = None
depends_on = None


def _replace_once(source: str, old: str, new: str) -> str:
    if source.count(old) != 1:
        raise RuntimeError("Unexpected frozen candidate function definition")
    return source.replace(old, new)


def upgrade() -> None:
    source = (
        Path(__file__).parents[1] / "sql" / "0794_indexed_timeseries_candidates.sql"
    ).read_text()
    function = source[
        source.index("CREATE OR REPLACE FUNCTION public.lodge_indexed_timeseries_candidates(") :
    ]
    function = function.replace(
        "lodge_indexed_timeseries_candidates(", "lodge_filtered_timeseries_candidates("
    ).replace("uuid,uuid,text,text[],integer)", "uuid,uuid,text,text[],integer,jsonb)")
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
    function = _replace_once(
        function,
        "    RETURN QUERY\n      SELECT true, cache.source_ref_id",
        """    RETURN QUERY
      WITH required_filters AS MATERIALIZED (
        SELECT filter.key, ARRAY(SELECT jsonb_array_elements_text(filter.value)) AS values
        FROM jsonb_each(p_filters) filter
      )
      SELECT true, cache.source_ref_id""",
    )
    function = _replace_once(
        function,
        "      LIMIT p_limit;",
        """        AND NOT EXISTS (
          SELECT 1 FROM required_filters filter
          WHERE NOT EXISTS (
            SELECT 1 FROM public.entity_timeseries_cache matched
            WHERE matched.source_ref_id = cache.source_ref_id
              AND matched.property_name = filter.key
              AND matched.value_string && filter.values
              AND (tenant IS NULL OR matched.tenant_id = tenant)
              AND (matched.entity_id IS NULL OR matched.entity_id <> ALL (
                  ARRAY(SELECT public.lodge_access_held_ids('entity'))))
              AND NOT EXISTS (
                  SELECT 1 FROM public.lodge_hidden_properties(
                      'entity', ARRAY[matched.entity_id]) hidden
                  WHERE hidden.property_name = matched.property_name)
              AND (matched.access_tuple_id IS NULL OR EXISTS (
                  SELECT 1 FROM public.principal_visible_tuples visible
                  WHERE visible.tuple_id = matched.access_tuple_id
                    AND visible.principal_kind = current_setting('lodge.principal_kind', true)
                    AND visible.principal_id = current_setting('lodge.principal_id', true)
                    AND (visible.tenant_id IS NOT DISTINCT FROM tenant OR (
                        visible.tenant_id IS NULL AND EXISTS (
                            SELECT 1 FROM public.projects project
                            WHERE project.id = visible.project_id AND project.tenant_id IS NULL)))
              ))
          )
        )
      LIMIT p_limit;""",
    )
    op.execute(function)


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS "
        "public.lodge_filtered_timeseries_candidates(uuid,uuid,text,text[],integer,jsonb)"
    )
