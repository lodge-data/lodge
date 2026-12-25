from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)


def test_relationship_contributions_do_not_fk_to_canonical_read_model() -> None:
    table = OntologyRelationshipContribution.__table__

    foreign_key_columns = {fk.parent.name for fk in table.foreign_keys}
    index_columns = {
        tuple(column.name for column in index.columns) for index in table.indexes if index.name
    }

    assert "from_entity_id" not in foreign_key_columns
    assert "to_entity_id" not in foreign_key_columns
    assert "relationship_id" not in foreign_key_columns
    # Purges, merges and layered-branch rebases find contributions by these ids.
    assert ("from_entity_id",) in index_columns
    assert ("to_entity_id",) in index_columns
    assert ("relationship_id",) in index_columns
