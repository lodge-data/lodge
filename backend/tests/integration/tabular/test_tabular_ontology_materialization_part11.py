"""Entity-target resolution integration tests for tabular materialization."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    IdentityNamespace,
)
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.tabular_mapping.identifiers.types import TabularIdentifierClaimSpec
from backend.modules.ontology.tabular_mapping.materialization import identifier_targets
from backend.modules.ontology.tabular_mapping.materialization.identifier_targets import (
    AmbiguousIdentifierTargetError,
    existing_identifier_targets,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


def test_prepare_enables_existing_target_resolution_for_explicit_unique_claim(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="court_metrics_player_id",
        display_name="Court Metrics player ID",
    )
    monkeypatch.setattr(
        identifier_targets,
        "identifier_namespaces_for_claim_specs",
        lambda *args, **kwargs: {namespace.name: namespace},
    )
    mapping = SimpleNamespace(
        project_id=project.id,
        mapping_config={
            "entity_type": "person",
            "identity_columns": ["player_id"],
            "identity_resolution": {
                "identifier_claims": [
                    {
                        "namespace": namespace.name,
                        "column": "player_id",
                        "role": "entity_unique",
                    }
                ]
            },
        },
    )

    specs, namespaces, resolver = identifier_targets.prepare(
        db_session,
        mapping=mapping,
        validation=SimpleNamespace(entity_type="person"),
        tenant_id=project.tenant_id,
    )

    assert [(spec.namespace_name, spec.column) for spec in specs] == [(namespace.name, "player_id")]
    assert namespaces == {namespace.name: namespace}
    assert resolver.enabled


def test_entity_unique_identifier_lookup_chunks_large_source_windows() -> None:
    class RecordingSession:
        def __init__(self) -> None:
            self.calls = 0

        def execute(self, _statement):  # type: ignore[no-untyped-def]
            self.calls += 1
            return []

    session = RecordingSession()
    rows_by_key = {
        f"player-{index}": {"player_id": str(index)}
        for index in range(identifier_targets._CLAIM_LOOKUP_BATCH_SIZE * 2 + 1)
    }

    assert not existing_identifier_targets(
        session,  # type: ignore[arg-type]
        rows_by_key=rows_by_key,
        specs=[TabularIdentifierClaimSpec("court_metrics_player_id", "player_id", 1)],
        project_id=uuid.uuid4(),
        tenant_id=None,
        entity_type="person",
    )
    assert session.calls == 3


def test_entity_unique_identifier_lookup_skips_values_the_namespace_rejects() -> None:
    class RecordingSession:
        def __init__(self) -> None:
            self.calls = 0

        def execute(self, _statement):  # type: ignore[no-untyped-def]
            self.calls += 1
            return []

    session = RecordingSession()

    assert not existing_identifier_targets(
        session,  # type: ignore[arg-type]
        rows_by_key={"call-1": {"phone": "N/A"}, "call-2": {"phone": "(608) 555-0101"}},
        specs=[TabularIdentifierClaimSpec("phone", "phone", 1)],
        project_id=uuid.uuid4(),
        tenant_id=None,
        entity_type="person",
    )
    assert session.calls == 1


def test_entity_unique_identifier_refuses_ambiguous_existing_entities(
    db_session: Session, project: Project
) -> None:
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="court_metrics_player_id",
        display_name="Court Metrics player ID",
    )
    db_session.add(namespace)
    for name in ("Jonah Tansley", "Duplicate Jonah Tansley"):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=name,
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=entity.id,
                entity_type_name="person",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="1309465",
                normalized_value="1309465",
                validation_status="valid",
            )
        )
    db_session.flush()

    with pytest.raises(AmbiguousIdentifierTargetError, match="match multiple entities"):
        existing_identifier_targets(
            db_session,
            rows_by_key={"player-1309465": {"player_id": "1309465"}},
            specs=[
                TabularIdentifierClaimSpec(
                    namespace_name=namespace.name,
                    column="player_id",
                    confidence=1,
                )
            ],
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
        )


def test_entity_unique_identifier_does_not_cross_branch_scope(
    db_session: Session, project: Project
) -> None:
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="court_metrics_player_id",
        display_name="Court Metrics player ID",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Unrelated player branch",
    )
    db_session.add_all([namespace, branch])
    db_session.flush()
    with project_branch_scope(branch.id):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name="Branch-only Jonah Tansley",
        )
        db_session.add(entity)
        db_session.flush()
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                entity_id=entity.id,
                entity_type_name="person",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value="1309465",
                normalized_value="1309465",
                validation_status="valid",
            )
        )
        db_session.flush()

    assert not existing_identifier_targets(
        db_session,
        rows_by_key={"player-1309465": {"player_id": "1309465"}},
        specs=[TabularIdentifierClaimSpec(namespace.name, "player_id", 1)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
    )


def test_entity_unique_identifier_ignores_unvalidated_claims(
    db_session: Session, project: Project
) -> None:
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id,
        name="court_metrics_player_id",
        display_name="Court Metrics player ID",
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Unvalidated Jonah Tansley",
    )
    db_session.add_all([namespace, entity])
    db_session.flush()
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="person",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="1309465",
            normalized_value="1309465",
        )
    )
    db_session.flush()

    assert not existing_identifier_targets(
        db_session,
        rows_by_key={"player-1309465": {"player_id": "1309465"}},
        specs=[TabularIdentifierClaimSpec(namespace.name, "player_id", 1)],
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
    )
