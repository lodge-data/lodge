"""Fixture statement orchestration and count SQL for generated ontology stress fixtures."""

from __future__ import annotations

from backend.modules.ontology.stress_fixture.sql.entities import (
    entity_contribution_insert_sql,
    entity_insert_sql,
    identifier_claim_insert_sql,
)
from backend.modules.ontology.stress_fixture.sql.helpers import (
    DERIVED_MENTION,
    SOURCE_ASSET_KIND,
    STRESS_AUTHOR,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
)
from backend.modules.ontology.stress_fixture.sql.relationships import (
    mention_relationship_stage_sql,
    relationship_contribution_insert_sql,
    relationship_insert_sql,
    relationship_stage_sql,
)
from backend.modules.ontology.stress_fixture.sql.stage import (
    author_stage_sql,
    drop_stage_tables_sql,
    institution_stage_sql,
    mention_stage_sql,
    publication_stage_sql,
)


def fixture_sql_statement_steps() -> tuple[tuple[str, str], ...]:
    return (
        ("drop_stage_tables", drop_stage_tables_sql()),
        ("stage_authors", author_stage_sql()),
        ("stage_publications", publication_stage_sql()),
        ("stage_institutions", institution_stage_sql()),
        ("stage_mentions", mention_stage_sql()),
        ("insert_author_entities", entity_insert_sql("stress_authors", STRESS_AUTHOR)),
        (
            "insert_publication_entities",
            entity_insert_sql("stress_publications", STRESS_PUBLICATION),
        ),
        (
            "insert_institution_entities",
            entity_insert_sql("stress_institutions", STRESS_INSTITUTION),
        ),
        ("insert_mention_entities", entity_insert_sql("stress_mentions", DERIVED_MENTION)),
        ("insert_author_contributions", entity_contribution_insert_sql("stress_authors")),
        (
            "insert_publication_contributions",
            entity_contribution_insert_sql("stress_publications"),
        ),
        (
            "insert_institution_contributions",
            entity_contribution_insert_sql("stress_institutions"),
        ),
        ("insert_mention_contributions", entity_contribution_insert_sql("stress_mentions")),
        (
            "insert_author_identifier_claims",
            identifier_claim_insert_sql("stress_authors", "orcid", "orcid_namespace_id"),
        ),
        (
            "insert_publication_doi_claims",
            identifier_claim_insert_sql("stress_publications", "doi", "doi_namespace_id"),
        ),
        (
            "insert_publication_pmid_claims",
            identifier_claim_insert_sql(
                "stress_publications",
                "pmid",
                "pmid_namespace_id",
                identifier_column="pmid_identifier",
            ),
        ),
        (
            "insert_institution_identifier_claims",
            identifier_claim_insert_sql("stress_institutions", "ror_id", "ror_namespace_id"),
        ),
        ("stage_relationships", relationship_stage_sql()),
        ("insert_relationships", relationship_insert_sql()),
        ("insert_relationship_contributions", relationship_contribution_insert_sql()),
        ("stage_mention_relationships", mention_relationship_stage_sql()),
        ("insert_mention_relationships", relationship_insert_sql("stress_mention_edges")),
        (
            "insert_mention_relationship_contributions",
            relationship_contribution_insert_sql("stress_mention_edges"),
        ),
    )


def fixture_sql_statements() -> tuple[str, ...]:
    return tuple(statement for _, statement in fixture_sql_statement_steps())


def fixture_counts_sql() -> str:
    return f"""
    SELECT
      (SELECT count(*) FROM entities e
       WHERE e.project_id = :project_id AND {_tenant_predicate_sql("e")}
         AND e.source_asset_kind = '{SOURCE_ASSET_KIND}' AND e.write_scope = :batch_tag)
        AS entities,
      (SELECT count(*) FROM ontology_entity_contributions c
       WHERE c.project_id = :project_id AND {_tenant_predicate_sql("c")}
         AND c.source_asset_kind = '{SOURCE_ASSET_KIND}' AND c.write_scope = :batch_tag)
        AS entity_contributions,
      (SELECT count(*) FROM entity_identifier_claims c
       WHERE c.project_id = :project_id AND {_tenant_predicate_sql("c")}
         AND c.source_asset_kind = '{SOURCE_ASSET_KIND}'
         AND c.metadata_json->>'batch_tag' = :batch_tag AND c.revoked_at IS NULL)
        AS identifier_claims,
      (SELECT count(*) FROM entity_relationships r
       WHERE r.project_id = :project_id AND {_tenant_predicate_sql("r")}
         AND r.source_asset_kind = '{SOURCE_ASSET_KIND}' AND r.write_scope = :batch_tag)
        AS relationships,
      (SELECT count(*) FROM ontology_relationship_evidence c
       WHERE c.project_id = :project_id AND {_tenant_predicate_sql("c")}
         AND c.source_asset_kind = '{SOURCE_ASSET_KIND}' AND c.write_scope = :batch_tag)
        AS relationship_contributions
    """


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


__all__ = [
    "fixture_sql_statement_steps",
    "fixture_sql_statements",
    "fixture_counts_sql",
]
