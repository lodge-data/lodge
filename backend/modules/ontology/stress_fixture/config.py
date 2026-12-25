"""Configuration for generated ontology stress fixtures."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from backend.modules.ontology.stress_fixture.sql import PSEUDONYM_NAME_STEM_COUNT


@dataclass(frozen=True)
class OntologyStressFixtureConfig:
    project_id: uuid.UUID
    batch_tag: str
    author_groups: int = 1_000
    author_duplicates: int = 3
    publication_groups: int = 1_000
    publication_duplicates: int = 2
    institution_groups: int = 100
    institution_duplicates: int = 2
    relationships: int = 5_000
    derived_mentions: int = 1_000
    same_name_author_groups: int = 50
    pseudonym_author_groups: int = 0
    publication_conflict_groups: int = 0
    semantic_fact_lift_rows: int = 0
    document_hard_id_groups: int = 0
    document_ambiguous_groups: int = 0
    document_duplicates: int = 2
    document_mentions_per_doc: int = 2
    document_relationships: int = 0
    probabilistic_groups: int = 0
    probabilistic_duplicates: int = 2
    probabilistic_review_groups: int = 0
    probabilistic_pseudonym_groups: int = 0
    asset_boundary_person_groups: int = 0
    asset_boundary_person_duplicates: int = 2
    asset_boundary_pseudonym_groups: int = 0
    source_asset_id: uuid.UUID | None = None

    @property
    def effective_source_asset_id(self) -> uuid.UUID:
        return self.source_asset_id or uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"lodge:ontology-stress-fixture:{self.project_id}:{self.batch_tag}",
        )


def validate_stress_fixture_config(config: OntologyStressFixtureConfig) -> None:
    if not config.batch_tag.strip():
        raise ValueError("batch_tag is required")
    positive_fields = (
        "author_groups",
        "author_duplicates",
        "publication_groups",
        "publication_duplicates",
        "institution_groups",
        "institution_duplicates",
    )
    for field in positive_fields:
        if int(getattr(config, field)) < 1:
            raise ValueError(f"{field} must be at least 1")
    for field in (
        "relationships",
        "derived_mentions",
        "same_name_author_groups",
        "pseudonym_author_groups",
        "publication_conflict_groups",
        "semantic_fact_lift_rows",
        "document_hard_id_groups",
        "document_ambiguous_groups",
        "document_relationships",
        "probabilistic_groups",
        "probabilistic_review_groups",
        "probabilistic_pseudonym_groups",
        "asset_boundary_person_groups",
        "asset_boundary_pseudonym_groups",
    ):
        if int(getattr(config, field)) < 0:
            raise ValueError(f"{field} must be non-negative")
    if int(config.document_duplicates) < 1:
        raise ValueError("document_duplicates must be at least 1")
    if int(config.document_mentions_per_doc) < 1:
        raise ValueError("document_mentions_per_doc must be at least 1")
    if int(config.probabilistic_duplicates) < 1:
        raise ValueError("probabilistic_duplicates must be at least 1")
    if int(config.pseudonym_author_groups) > 0 and (
        int(config.same_name_author_groups) + int(config.pseudonym_author_groups)
    ) > int(config.author_groups):
        raise ValueError(
            "same_name_author_groups plus pseudonym_author_groups cannot exceed author_groups"
        )
    if (
        int(config.pseudonym_author_groups) > 0
        and int(config.author_duplicates) > PSEUDONYM_NAME_STEM_COUNT
    ):
        raise ValueError(
            "pseudonym_author_groups requires author_duplicates of at most "
            f"{PSEUDONYM_NAME_STEM_COUNT} so every variant in a pseudonym group "
            "keeps a fully disjoint name"
        )
    if (
        int(config.probabilistic_review_groups) + int(config.probabilistic_pseudonym_groups)
    ) > int(config.probabilistic_groups):
        raise ValueError(
            "probabilistic_review_groups plus probabilistic_pseudonym_groups "
            "cannot exceed probabilistic_groups"
        )
    if (
        int(config.probabilistic_pseudonym_groups) > 0
        and int(config.probabilistic_duplicates) > PSEUDONYM_NAME_STEM_COUNT
    ):
        raise ValueError(
            "probabilistic_pseudonym_groups requires probabilistic_duplicates of at most "
            f"{PSEUDONYM_NAME_STEM_COUNT} so every variant in a pseudonym group "
            "keeps a fully disjoint name"
        )
    if int(config.asset_boundary_person_duplicates) < 1:
        raise ValueError("asset_boundary_person_duplicates must be at least 1")
    if int(config.asset_boundary_pseudonym_groups) > int(config.asset_boundary_person_groups):
        raise ValueError(
            "asset_boundary_pseudonym_groups cannot exceed asset_boundary_person_groups"
        )
    if (
        int(config.asset_boundary_pseudonym_groups) > 0
        and int(config.asset_boundary_person_duplicates) > PSEUDONYM_NAME_STEM_COUNT
    ):
        raise ValueError(
            "asset_boundary_pseudonym_groups requires asset_boundary_person_duplicates "
            f"of at most {PSEUDONYM_NAME_STEM_COUNT} so every variant in a pseudonym "
            "group keeps a fully disjoint name"
        )


__all__ = ["OntologyStressFixtureConfig", "validate_stress_fixture_config"]
