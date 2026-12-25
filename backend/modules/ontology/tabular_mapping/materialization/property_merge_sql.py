"""Bulk property replacement with retained temporal-shadow classifications."""

from typing import Any

from backend.modules.ontology.source_writeback.holds import HELD_OUT_STAGED_SQL

# A property held for a Lodge edit (``source_writeback.holds``) keeps the
# entity's value while the source still brings the value it had before the edit.
MERGED_PROPERTIES = """(
    SELECT CASE
        WHEN previous_names = next_names THEN merged
        WHEN jsonb_typeof(previous_names) = 'array'
             AND NOT (next_names @> previous_names)
        THEN jsonb_set(
            merged, '{_tabular}',
            CASE WHEN jsonb_typeof(merged -> '_tabular') = 'object'
                 THEN merged -> '_tabular' ELSE '{}'::jsonb END
            || jsonb_build_object('time_series_properties', CASE
                WHEN previous_names @> next_names THEN previous_names
                ELSE (
                SELECT coalesce(jsonb_agg(name ORDER BY name), '[]'::jsonb)
                FROM (
                    SELECT DISTINCT value AS name
                    FROM jsonb_array_elements(previous_names || next_names)
                    WHERE jsonb_typeof(value) = 'string'
                ) AS temporal_names
                ) END)
        )
        ELSE merged
    END
    FROM (
        SELECT
            coalesce(CAST(entity.properties AS jsonb), '{}'::jsonb)
                || __HELD_OUT_STAGED__ AS merged,
            CAST(entity.properties AS jsonb)
                #> '{_tabular,time_series_properties}' AS previous_names,
            CASE WHEN jsonb_typeof(CAST(staged.properties AS jsonb)
                          #> '{_tabular,time_series_properties}') = 'array'
                 THEN CAST(staged.properties AS jsonb)
                          #> '{_tabular,time_series_properties}'
                 ELSE '[]'::jsonb END AS next_names
    ) AS property_inputs
)""".replace("__HELD_OUT_STAGED__", HELD_OUT_STAGED_SQL)

TRANSACTION_KEY_PATH = "'{_tabular,source_transaction_id}'"
TRANSACTION_KEY = "source_transaction_id"
PROPERTIES_UNCHANGED_PREDICATE = (
    f"({MERGED_PROPERTIES} #- {TRANSACTION_KEY_PATH}) = "
    f"(coalesce(CAST(entity.properties AS jsonb), '{{}}'::jsonb) "
    f"#- {TRANSACTION_KEY_PATH})"
)


def without_transaction_marker(properties: dict[str, Any]) -> dict[str, Any]:
    """``properties`` minus ``_tabular.source_transaction_id``.

    The Python form of the rule ``PROPERTIES_UNCHANGED_PREDICATE`` applies in
    SQL: the marker names the ingest transaction a row was read from, not its
    content, so two property sets that differ only there are unchanged.
    """

    tabular = properties.get("_tabular")
    if not isinstance(tabular, dict) or TRANSACTION_KEY not in tabular:
        return properties
    return {
        **properties,
        "_tabular": {key: value for key, value in tabular.items() if key != TRANSACTION_KEY},
    }
