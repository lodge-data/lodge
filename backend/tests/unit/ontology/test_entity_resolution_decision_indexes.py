"""Schema guarantees for high-volume entity-resolution decision lookups."""

from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision


def test_wildcard_pair_lookup_index_keeps_pair_before_tenant() -> None:
    indexes = {index.name: index for index in EntityResolutionDecision.__table__.indexes}

    index = indexes["ix_entity_resolution_decision_project_pair"]

    assert [column.name for column in index.columns] == [
        "project_id",
        "pair_key",
        "tenant_id",
    ]
