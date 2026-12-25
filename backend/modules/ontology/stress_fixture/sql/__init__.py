"""SQL templates for generated ontology stress fixtures."""

from __future__ import annotations

from backend.modules.ontology.stress_fixture.sql.entities import (
    entity_contribution_insert_sql,
    entity_insert_sql,
    identifier_claim_insert_sql,
)
from backend.modules.ontology.stress_fixture.sql.helpers import (
    DERIVED_MENTION,
    PROJECTOR_ID,
    PSEUDONYM_NAME_STEM_COUNT,
    SOURCE_ASSET_KIND,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_DOCUMENT_INSTITUTION,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
    install_sql_helpers,
    pseudonym_name_sql,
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
from backend.modules.ontology.stress_fixture.sql.steps import (
    fixture_counts_sql,
    fixture_sql_statement_steps,
    fixture_sql_statements,
)

__all__ = [
    "SOURCE_ASSET_KIND",
    "PROJECTOR_ID",
    "STRESS_AUTHOR",
    "STRESS_PUBLICATION",
    "STRESS_INSTITUTION",
    "STRESS_AUTHORSHIP_FACT",
    "DERIVED_MENTION",
    "STRESS_DOCUMENT_INSTITUTION",
    "PSEUDONYM_NAME_STEM_COUNT",
    "pseudonym_name_sql",
    "install_sql_helpers",
    "fixture_sql_statement_steps",
    "fixture_sql_statements",
    "drop_stage_tables_sql",
    "author_stage_sql",
    "publication_stage_sql",
    "institution_stage_sql",
    "mention_stage_sql",
    "entity_insert_sql",
    "entity_contribution_insert_sql",
    "identifier_claim_insert_sql",
    "relationship_stage_sql",
    "mention_relationship_stage_sql",
    "relationship_insert_sql",
    "relationship_contribution_insert_sql",
    "fixture_counts_sql",
]
