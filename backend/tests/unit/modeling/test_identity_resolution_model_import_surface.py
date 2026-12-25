"""Identity-resolution model module remains a stable import surface."""

import backend.models.knowledge.identity_resolution as compatibility
import backend.models.knowledge.identity_resolution_tables as tables


def test_compatibility_module_reexports_all_identity_resolution_models() -> None:
    for name in compatibility.__all__:
        assert hasattr(compatibility, name)
        assert getattr(compatibility, name) is getattr(tables, name)

    assert tables.IdentityNamespace.__tablename__ == "identity_namespaces"
    assert tables.EntityIdentifierClaim.__tablename__ == "entity_identifier_claims"
    assert tables.EntityResolutionContract.__tablename__ == "entity_resolution_contracts"
    assert tables.EntityResolutionRun.__tablename__ == "entity_resolution_runs"
    assert tables.EntityResolutionCandidate.__tablename__ == "entity_resolution_candidates"
    assert tables.EntityGraphRevision.__tablename__ == "entity_graph_revisions"
    assert tables.EntityGraphRevisionMembership.__tablename__ == "entity_graph_revision_memberships"
    assert (
        tables.EntityGraphEffectiveMembership.__tablename__ == "entity_graph_effective_memberships"
    )
    assert (
        tables.EntityGraphEffectiveMembershipCompletion.__tablename__
        == "entity_graph_effective_membership_completions"
    )
