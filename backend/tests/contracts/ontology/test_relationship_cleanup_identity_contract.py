"""Bounded stale-evidence membership relies on non-null primary-key identities."""

from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import TabularRelationshipAssertion


def test_relationship_cleanup_membership_keys_cannot_contain_null():
    for model, names in (
        (OntologyRelationshipContribution, ("id",)),
        (TabularRelationshipAssertion, ("branch_scope_id", "assertion_id")),
    ):
        for name in names:
            column = model.__table__.c[name]
            assert column.primary_key, f"{model.__tablename__}.{name} must identify evidence"
            assert column.nullable is False, (
                f"{model.__tablename__}.{name}: NULL would poison stale-page NOT IN membership"
            )
