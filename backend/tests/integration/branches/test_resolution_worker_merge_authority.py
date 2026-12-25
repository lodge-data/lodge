"""Accepted merges in the resolution worker run with production system authority."""

from __future__ import annotations

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    create_queued_resolution_run,
)
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.guest_access import define_dimension
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _duplicates(session: Session, project: Project) -> tuple[list[Entity], EntityResolutionRun]:
    namespace = next(
        row
        for row in ir.seed_identity_namespaces(session, tenant_id=project.tenant_id)
        if row.name == "doi"
    )
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="publication",
        version=1,
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi"],
        activation_gate_config={"enabled": True},
    )
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="publication",
            canonical_name=f"Source {index}",
            mention_count=2 - index,
            properties={"reviewer_notes": f"protected {index}", f"source_{index}": "kept"},
        )
        for index in range(2)
    ]
    session.add_all([contract, *entities])
    session.flush()
    session.add_all(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="publication",
            namespace_id=namespace.id,
            namespace_name="doi",
            raw_value="10.7300/worker-merge",
            normalized_value="10.7300/worker-merge",
            validation_status="valid",
        )
        for entity in entities
    )
    session.flush()
    run = create_queued_resolution_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=contract.id,
        apply_auto_merge=True,
        run_to_convergence=True,
    )
    return entities, run


def test_worker_applies_accepted_merge_of_protected_records_without_a_person(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Accepted automatic merges are revision memberships, not physical merges.

    The physical merge boundary (``lodge_merge_entity_protected_values``)
    requires a person on the transaction. The resolution worker runs with
    system authority and no person, so this pins that its accepted merges,
    relationship rewiring and protected values never route through it.
    """
    import backend.workers.runtime as runtime
    from backend.workers.access_context import system_access_active
    from backend.workers.entity_resolution import run_entity_resolution_actor

    entities, run = _duplicates(db_session, project)
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Author",
    )
    db_session.add_all(
        [
            author,
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="wrote",
                display_name="Wrote",
                from_entity_type=ENTITY_TYPE_WILDCARD,
                to_entity_type=ENTITY_TYPE_WILDCARD,
                cardinality=CARDINALITY_MANY_TO_MANY,
            ),
        ]
    )
    db_session.flush()
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=author.id,
        to_entity_id=entities[1].id,
        relationship_type="wrote",
        review_status="accepted",
        properties={"contract_terms": "royalty 12%"},
    )
    db_session.add(edge)
    db_session.flush()
    keys = define_dimension(db_session, project, "review", ["internal"])
    for entity in entities:
        protect_property(db_session, keys, entity.id, "reviewer_notes", "internal")
    protect_property(
        db_session, keys, edge.id, "contract_terms", "internal", kind=AssetKind.RELATIONSHIP
    )
    db_session.commit()
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(
        resolution_runs, "backfill_identifier_claims_for_project", lambda *_a, **_k: 0
    )
    physical_merges: list[str] = []

    def record_physical_merge(_conn, _cursor, statement, *_args) -> None:
        if "lodge_merge_entity_protected_values" in statement:
            physical_merges.append(statement)

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", record_physical_merge)
    try:
        with branch_worker_scope(db_session):
            # Production scope: system pool and no person on the transaction.
            assert system_access_active()
            assert not db_session.scalar(text("SELECT current_setting('lodge.principal_id', true)"))
            run_entity_resolution_actor.fn(str(run.id))
            db_session.expire_all()
            finished = db_session.get(EntityResolutionRun, run.id)
            assert finished is not None
            assert finished.status == "completed", finished.error_text
            assert finished.counts["applied_auto_merge"] == 1
            decisions = db_session.execute(
                text(
                    "SELECT status, winner_entity_id, retired_entity_id "
                    "FROM entity_resolution_decisions WHERE project_id=:project"
                ),
                {"project": project.id},
            ).all()
            membership = db_session.execute(
                text(
                    "SELECT m.member_entity_id, m.canonical_entity_id "
                    "FROM entity_graph_revision_memberships m "
                    "JOIN entity_graph_revisions r ON r.id = m.revision_id "
                    "WHERE r.project_id = :project AND r.status = 'active'"
                ),
                {"project": project.id},
            ).all()
            retired = db_session.get(Entity, entities[1].id)
            surviving_edge = db_session.get(EntityRelationship, edge.id)
            protected = dict(
                db_session.execute(
                    text(
                        "SELECT coalesce(entity_id, relationship_id), value "
                        "FROM entity_restricted_properties "
                        "WHERE entity_id = ANY(:ids) OR relationship_id = :edge"
                    ),
                    {"ids": [entity.id for entity in entities], "edge": edge.id},
                ).all()
            )
    finally:
        event.remove(connection, "before_cursor_execute", record_physical_merge)

    assert [tuple(row) for row in decisions] == [("accepted", entities[0].id, entities[1].id)]
    assert [tuple(row) for row in membership] == [(entities[1].id, entities[0].id)]
    assert retired is not None and retired.archived_at is not None
    assert surviving_edge is not None
    assert protected == {
        entities[0].id: "protected 0",
        entities[1].id: "protected 1",
        edge.id: "royalty 12%",
    }
    assert physical_merges == []


def test_physical_merge_boundary_refuses_system_scope_without_a_person(
    db_session: Session, project: Project
) -> None:
    """The boundary the worker must never reach has no system bypass."""
    entities, _run = _duplicates(db_session, project)
    db_session.commit()
    with branch_worker_scope(db_session):
        with pytest.raises(DBAPIError) as refused:
            db_session.execute(
                text(
                    "SELECT lodge_merge_entity_protected_values("
                    ":project,:keeper,CAST(:victims AS uuid[]))"
                ),
                {
                    "project": project.id,
                    "keeper": entities[0].id,
                    "victims": [entities[1].id],
                },
            )
        db_session.rollback()
    assert refused.value.orig.pgcode == "42501"
