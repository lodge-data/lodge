"""The statement that recomputes a survivor's derived properties and aliases.

See ``revision_derived_survivors`` for what it derives and why. Every CTE
joins on survivor id, so a batch is hash joins and aggregates over the batch's
rows and never a scan per survivor.
"""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.revisions.revision_derived_survivors import (
    AFFECTED_SURVIVORS_TABLE,
)

# Provenance key prefixes the recompute owns; ``profile:`` entries belong to
# the profile edit fold (migration 0803).
VALUE_KEY_PREDICATE = "({key} LIKE 'property:%' OR {key} LIKE 'alias:%' OR {key} LIKE 'series:%')"


def derive_survivor_values_sql(
    *, tenant_predicate: str, owner_predicate: str, batch_predicate: str
) -> str:
    """The batched statement that recomputes properties, aliases and provenance.

    ``batch_predicate`` restricts ``affected.canonical_entity_id`` to the
    batch's key range. The statement ends in ``RETURNING`` the ids it wrote so
    the caller can resync their typed property rows.
    """

    value_key = VALUE_KEY_PREDICATE.format(key="entry.key")
    other_key = VALUE_KEY_PREDICATE.format(key="kept_entry.key")
    return f"""
        WITH target AS (
            SELECT
                entity_row.id,
                COALESCE(entity_row.properties::jsonb, '{{}}'::jsonb) AS properties,
                COALESCE(entity_row.aliases, ARRAY[]::text[]) AS aliases,
                entity_row.canonical_name,
                entity_row.access_tuple_id,
                CASE WHEN jsonb_typeof(entity_row.fold_provenance) = 'object'
                     THEN entity_row.fold_provenance ELSE '{{}}'::jsonb END AS provenance
            FROM (
                SELECT canonical_entity_id
                FROM {AFFECTED_SURVIVORS_TABLE}
                WHERE TRUE {batch_predicate}
            ) affected
            JOIN entities AS entity_row ON entity_row.id = affected.canonical_entity_id
            WHERE entity_row.project_id = :project_id
              {tenant_predicate}
              {owner_predicate}
        ),
        tracked AS (
            SELECT
                target.id AS survivor_id,
                entry.key,
                entry.value ->> 1 AS value_hash
            FROM target
            CROSS JOIN LATERAL jsonb_each(target.provenance) AS entry
            JOIN entities AS former_member
              ON former_member.id = (entry.value ->> 0)::uuid
            WHERE {value_key}
        ),
        property_rows AS (
            SELECT target.id, stored.key, stored.value
            FROM target
            CROSS JOIN LATERAL jsonb_each(target.properties) AS stored
        ),
        kept_property AS (
            SELECT stored.id, stored.key, stored.value
            FROM property_rows stored
            LEFT JOIN tracked
              ON tracked.survivor_id = stored.id
             AND tracked.key = 'property:' || stored.key
             AND tracked.value_hash = md5(stored.value::text)
            WHERE tracked.key IS NULL
        ),
        own_property AS (
            SELECT
                target.id,
                COALESCE(
                    jsonb_object_agg(kept.key, kept.value) FILTER (WHERE kept.key IS NOT NULL),
                    '{{}}'::jsonb
                ) AS own_properties
            FROM target
            LEFT JOIN kept_property kept ON kept.id = target.id
            GROUP BY target.id
        ),
        series_kept AS (
            SELECT own_property.id, series.name, series.position
            FROM own_property
            CROSS JOIN LATERAL jsonb_array_elements_text(
                own_property.own_properties #> '{{_tabular,time_series_properties}}'
            ) WITH ORDINALITY AS series(name, position)
            LEFT JOIN tracked
              ON tracked.survivor_id = own_property.id
             AND tracked.key = 'series:' || series.name
            WHERE jsonb_typeof(own_property.own_properties #> '{{_tabular,time_series_properties}}')
                  = 'array'
              AND tracked.key IS NULL
              AND own_property.id IN (
                  SELECT survivor_id FROM tracked WHERE key LIKE 'series:%'
              )
        ),
        stripped_series AS (
            SELECT
                own_property.id,
                jsonb_set(
                    own_property.own_properties,
                    '{{_tabular,time_series_properties}}',
                    COALESCE(
                        jsonb_agg(series_kept.name ORDER BY series_kept.position)
                            FILTER (WHERE series_kept.name IS NOT NULL),
                        '[]'::jsonb
                    )
                ) AS own_properties
            FROM own_property
            LEFT JOIN series_kept ON series_kept.id = own_property.id
            WHERE jsonb_typeof(own_property.own_properties #> '{{_tabular,time_series_properties}}')
                  = 'array'
              AND own_property.id IN (
                  SELECT survivor_id FROM tracked WHERE key LIKE 'series:%'
              )
            GROUP BY own_property.id, own_property.own_properties
        ),
        alias_rows AS (
            SELECT target.id, stored.alias, stored.position
            FROM target
            CROSS JOIN LATERAL unnest(target.aliases) WITH ORDINALITY AS stored(alias, position)
        ),
        kept_alias AS (
            SELECT stored.id, stored.alias, min(stored.position) AS position
            FROM alias_rows stored
            JOIN target ON target.id = stored.id
            LEFT JOIN tracked
              ON tracked.survivor_id = stored.id
             AND tracked.key = 'alias:' || stored.alias
            WHERE stored.alias IS NOT NULL
              AND stored.alias != ''
              AND stored.alias != target.canonical_name
              AND tracked.key IS NULL
            GROUP BY stored.id, stored.alias
        ),
        own_alias AS (
            SELECT
                target.id,
                COALESCE(
                    array_agg(kept.alias ORDER BY kept.position)
                        FILTER (WHERE kept.alias IS NOT NULL),
                    ARRAY[]::text[]
                ) AS own_aliases
            FROM target
            LEFT JOIN kept_alias kept ON kept.id = target.id
            GROUP BY target.id
        ),
        own AS (
            SELECT
                target.id,
                COALESCE(stripped_series.own_properties, own_property.own_properties)
                    AS own_properties,
                own_alias.own_aliases
            FROM target
            JOIN own_property ON own_property.id = target.id
            JOIN own_alias ON own_alias.id = target.id
            LEFT JOIN stripped_series ON stripped_series.id = target.id
        ),
        member AS (
            SELECT
                merged_member.canonical_entity_id AS survivor_id,
                merged_member.member_entity_id AS member_id,
                COALESCE(entity_row.properties::jsonb, '{{}}'::jsonb) AS properties,
                entity_row.aliases,
                entity_row.canonical_name
            FROM tmp_entity_graph_new_merged_members merged_member
            JOIN target ON target.id = merged_member.canonical_entity_id
            JOIN entities AS entity_row ON entity_row.id = merged_member.member_entity_id
            WHERE entity_row.project_id = :project_id
              {tenant_predicate}
              AND (
                  entity_row.access_tuple_id IS NULL
                  OR entity_row.access_tuple_id = target.access_tuple_id
              )
        ),
        property_fill AS (
            SELECT
                survivor_id,
                jsonb_object_agg(key, value) AS fill_properties,
                jsonb_object_agg(key, member_id::text) AS fill_members
            FROM (
                SELECT DISTINCT ON (member.survivor_id, property_kv.key)
                    member.survivor_id,
                    property_kv.key,
                    property_kv.value,
                    member.member_id
                FROM member
                CROSS JOIN LATERAL jsonb_each(member.properties) AS property_kv
                WHERE property_kv.value NOT IN ('null'::jsonb, '""'::jsonb)
                  -- A protected value lives off the row, so its name looks
                  -- like a gap: never fill an open value beside it.
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_restricted_properties protected
                      WHERE protected.entity_id = member.survivor_id
                        AND protected.property_name = property_kv.key
                  )
                ORDER BY member.survivor_id, property_kv.key, member.member_id
            ) first_by_member
            GROUP BY survivor_id
        ),
        alias_fill AS (
            SELECT DISTINCT ON (member.survivor_id, alias_value)
                member.survivor_id,
                alias_value AS alias,
                member.member_id
            FROM member
            CROSS JOIN LATERAL unnest(
                COALESCE(member.aliases, ARRAY[]::text[]) || ARRAY[member.canonical_name]
            ) AS alias_value
            WHERE alias_value IS NOT NULL
              AND alias_value != ''
            ORDER BY member.survivor_id, alias_value, member.member_id
        ),
        series_fill AS (
            SELECT DISTINCT ON (member.survivor_id, series.name)
                member.survivor_id,
                series.name AS series_name,
                member.member_id AS first_member_id,
                series.position AS first_position
            FROM member
            CROSS JOIN LATERAL jsonb_array_elements_text(
                CASE
                    WHEN jsonb_typeof(member.properties #> '{{_tabular,time_series_properties}}')
                         = 'array'
                    THEN member.properties #> '{{_tabular,time_series_properties}}'
                    ELSE '[]'::jsonb
                END
            ) WITH ORDINALITY AS series(name, position)
            ORDER BY member.survivor_id, series.name, member.member_id, series.position
        ),
        base AS (
            SELECT
                own.id,
                own.own_properties,
                own.own_aliases,
                COALESCE(property_fill.fill_properties, '{{}}'::jsonb) AS fill_properties,
                COALESCE(property_fill.fill_members, '{{}}'::jsonb) AS fill_members,
                COALESCE(property_fill.fill_properties, '{{}}'::jsonb)
                    || own.own_properties AS base_properties
            FROM own
            LEFT JOIN property_fill ON property_fill.survivor_id = own.id
        ),
        series_added AS (
            SELECT series_fill.*
            FROM series_fill
            JOIN base ON base.id = series_fill.survivor_id
            WHERE jsonb_typeof(base.base_properties #> '{{_tabular}}') = 'object'
              AND NOT EXISTS (
                  SELECT 1
                  FROM jsonb_array_elements_text(
                      CASE
                          WHEN jsonb_typeof(
                              base.base_properties #> '{{_tabular,time_series_properties}}'
                          ) = 'array'
                          THEN base.base_properties #> '{{_tabular,time_series_properties}}'
                          ELSE '[]'::jsonb
                      END
                  ) AS kept(name)
                  WHERE kept.name = series_fill.series_name
              )
        ),
        new_alias AS (
            SELECT
                alias_fill.survivor_id,
                array_agg(alias_fill.alias ORDER BY alias_fill.alias) AS aliases,
                jsonb_object_agg(
                    'alias:' || alias_fill.alias,
                    jsonb_build_array(alias_fill.member_id::text, '')
                ) AS entries
            FROM alias_fill
            JOIN target ON target.id = alias_fill.survivor_id
            -- An anti-join, not ``= ANY(own_aliases)``: a mega-cluster
            -- survivor would compare every member alias with every own one.
            LEFT JOIN kept_alias kept
              ON kept.id = alias_fill.survivor_id
             AND kept.alias = alias_fill.alias
            WHERE alias_fill.alias != target.canonical_name
              AND kept.alias IS NULL
            GROUP BY alias_fill.survivor_id
        ),
        new_series AS (
            SELECT
                survivor_id,
                to_jsonb(array_agg(series_name ORDER BY first_member_id, first_position)) AS names,
                jsonb_object_agg(
                    'series:' || series_name,
                    jsonb_build_array(first_member_id::text, '')
                ) AS entries
            FROM series_added
            GROUP BY survivor_id
        ),
        derived AS (
            SELECT
                base.id,
                base.fill_properties,
                base.fill_members,
                base.own_properties,
                CASE
                    WHEN new_series.names IS NOT NULL
                    THEN jsonb_set(
                        base.base_properties,
                        '{{_tabular,time_series_properties}}',
                        CASE
                            WHEN jsonb_typeof(
                                base.base_properties #> '{{_tabular,time_series_properties}}'
                            ) = 'array'
                            THEN base.base_properties #> '{{_tabular,time_series_properties}}'
                            ELSE '[]'::jsonb
                        END || new_series.names
                    )
                    ELSE base.base_properties
                END AS properties,
                base.own_aliases
                    || COALESCE(new_alias.aliases, ARRAY[]::text[]) AS aliases,
                COALESCE(new_alias.entries, '{{}}'::jsonb) AS alias_entries,
                COALESCE(new_series.entries, '{{}}'::jsonb) AS series_entries,
                target.provenance
            FROM base
            JOIN target ON target.id = base.id
            LEFT JOIN new_alias ON new_alias.survivor_id = base.id
            LEFT JOIN new_series ON new_series.survivor_id = base.id
        ),
        final AS (
            SELECT
                derived.id,
                derived.properties,
                derived.aliases,
                COALESCE((
                    SELECT jsonb_object_agg(kept_entry.key, kept_entry.value)
                    FROM jsonb_each(derived.provenance) AS kept_entry
                    WHERE NOT {other_key}
                ), '{{}}'::jsonb)
                || COALESCE((
                    SELECT jsonb_object_agg(
                        'property:' || filled.key,
                        jsonb_build_array(
                            derived.fill_members ->> filled.key,
                            md5((derived.properties -> filled.key)::text)
                        )
                    )
                    FROM jsonb_object_keys(derived.fill_properties) AS filled(key)
                    WHERE NOT derived.own_properties ? filled.key
                ), '{{}}'::jsonb)
                || derived.alias_entries
                || derived.series_entries AS provenance
            FROM derived
        )
        UPDATE entities AS entity_row
        SET properties = final.properties,
            aliases = final.aliases,
            fold_provenance = NULLIF(final.provenance, '{{}}'::jsonb),
            updated_at = CASE
                WHEN final.properties
                         IS DISTINCT FROM COALESCE(entity_row.properties::jsonb, '{{}}'::jsonb)
                  OR final.aliases IS DISTINCT FROM entity_row.aliases
                THEN :timestamp
                ELSE entity_row.updated_at
            END
        FROM final
        WHERE entity_row.id = final.id
          {owner_predicate}
          AND (
              final.properties
                  IS DISTINCT FROM COALESCE(entity_row.properties::jsonb, '{{}}'::jsonb)
              OR final.aliases IS DISTINCT FROM entity_row.aliases
              OR NULLIF(final.provenance, '{{}}'::jsonb)
                  IS DISTINCT FROM entity_row.fold_provenance
          )
        RETURNING entity_row.id
        """


__all__ = ["derive_survivor_values_sql"]
