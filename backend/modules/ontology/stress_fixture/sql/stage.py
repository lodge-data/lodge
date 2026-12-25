"""Staging-table SQL builders for generated ontology stress fixtures."""

from __future__ import annotations

from backend.modules.ontology.stress_fixture.sql.helpers import (
    _AUTHOR_PSEUDONYM_NAME_STEMS,
    pseudonym_name_sql,
)


def drop_stage_tables_sql() -> str:
    return """
    DROP TABLE IF EXISTS stress_authors;
    DROP TABLE IF EXISTS stress_publications;
    DROP TABLE IF EXISTS stress_institutions;
    DROP TABLE IF EXISTS stress_mentions;
    DROP TABLE IF EXISTS stress_edges;
    DROP TABLE IF EXISTS stress_mention_edges;
    """


def author_stage_sql() -> str:
    pseudonym_name = pseudonym_name_sql(_AUTHOR_PSEUDONYM_NAME_STEMS, suffix_alphabet="abcdefghij")
    return f"""
    CREATE TEMP TABLE stress_authors ON COMMIT DROP AS
    SELECT
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_author',
        ((g - 1) * :author_duplicates + v)::bigint
      ) AS entity_id,
      g AS group_index,
      v AS variant_index,
      CASE
        WHEN g <= :same_name_author_groups THEN 'Shared Researcher ' || ((g - 1) % 10)
        WHEN g <= :same_name_author_groups + :pseudonym_author_groups
          THEN {pseudonym_name}
        WHEN v = 1 THEN 'Researcher ' || lpad(g::text, 8, '0')
        ELSE 'R. ' || lpad(g::text, 8, '0') || ' variant ' || v
      END AS name,
      pg_temp._stress_orcid(g) AS identifier,
      CASE WHEN v = 1 THEN 5 ELSE 1 END AS mention_count,
      jsonb_build_object(
        'orcid', pg_temp._stress_orcid(g),
        'batch_tag', :batch_tag,
        'group_index', g,
        'variant_index', v,
        'pseudonym_group',
        g > :same_name_author_groups
          AND g <= :same_name_author_groups + :pseudonym_author_groups
      ) AS properties,
      jsonb_build_object('kind', 'author', 'group_index', g, 'variant_index', v) AS locator
    FROM generate_series(1, :author_groups) AS g
    CROSS JOIN generate_series(1, :author_duplicates) AS v
    """


def publication_stage_sql() -> str:
    return """
    CREATE TEMP TABLE stress_publications ON COMMIT DROP AS
    SELECT
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_publication',
        ((g - 1) * :publication_duplicates + v)::bigint
      ) AS entity_id,
      g AS group_index,
      v AS variant_index,
      CASE WHEN v = 1
        THEN 'Stress Publication ' || lpad(g::text, 8, '0')
        ELSE 'Stress Publication ' || lpad(g::text, 8, '0') || ' duplicate ' || v
      END AS name,
      '10.7300/lodge-stress.' || g AS identifier,
      CASE WHEN g <= :publication_conflict_groups
        THEN 'stress-conflict-' || g || '-' || v
        ELSE 'stress-pmid-' || g
      END AS pmid_identifier,
      CASE WHEN v = 1 THEN 4 ELSE 1 END AS mention_count,
      jsonb_build_object(
        'doi', '10.7300/lodge-stress.' || g,
        'pmid', CASE WHEN g <= :publication_conflict_groups
          THEN 'conflict-' || g || '-' || v
          ELSE 'pmid-' || g
        END,
        'batch_tag', :batch_tag,
        'group_index', g,
        'variant_index', v
      ) AS properties,
      jsonb_build_object('kind', 'publication', 'group_index', g, 'variant_index', v) AS locator
    FROM generate_series(1, :publication_groups) AS g
    CROSS JOIN generate_series(1, :publication_duplicates) AS v
    """


def institution_stage_sql() -> str:
    return """
    CREATE TEMP TABLE stress_institutions ON COMMIT DROP AS
    SELECT
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'stress_institution',
        ((g - 1) * :institution_duplicates + v)::bigint
      ) AS entity_id,
      g AS group_index,
      v AS variant_index,
      CASE WHEN v = 1
        THEN 'Stress Institute ' || lpad(g::text, 6, '0')
        ELSE 'Stress Inst. ' || lpad(g::text, 6, '0') || ' campus ' || v
      END AS name,
      'https://ror.org/stress' || lpad(g::text, 8, '0') AS identifier,
      CASE WHEN v = 1 THEN 8 ELSE 1 END AS mention_count,
      jsonb_build_object(
        'ror_id', 'https://ror.org/stress' || lpad(g::text, 8, '0'),
        'batch_tag', :batch_tag,
        'group_index', g,
        'variant_index', v
      ) AS properties,
      jsonb_build_object('kind', 'institution', 'group_index', g, 'variant_index', v) AS locator
    FROM generate_series(1, :institution_groups) AS g
    CROSS JOIN generate_series(1, :institution_duplicates) AS v
    """


def mention_stage_sql() -> str:
    return """
    CREATE TEMP TABLE stress_mentions ON COMMIT DROP AS
    SELECT
      pg_temp._stress_uuid(
        :project_id,
        :batch_tag,
        'derived_stress_mention',
        g::bigint
      ) AS entity_id,
      g AS group_index,
      1 AS variant_index,
      'Stress web mention ' || lpad(g::text, 8, '0') AS name,
      NULL::text AS identifier,
      1 AS mention_count,
      jsonb_build_object(
        'source_url', 'https://example.invalid/stress/' || g,
        'batch_tag', :batch_tag,
        'row_index', g
      ) AS properties,
      jsonb_build_object('kind', 'derived_mention', 'row_index', g) AS locator
    FROM generate_series(1, :derived_mentions) AS g
    """


__all__ = [
    "drop_stage_tables_sql",
    "author_stage_sql",
    "publication_stage_sql",
    "institution_stage_sql",
    "mention_stage_sql",
]
