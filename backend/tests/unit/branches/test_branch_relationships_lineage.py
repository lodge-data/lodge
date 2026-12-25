"""Branch relationship isolation and copy-on-write contracts."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.effects import _EffectContext, _execute_effect
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.read_models.revision import canonical_relationship_rows_for_project
from backend.tests.unit.branches.test_branch_entities_lineage import create_branch, create_entity


def create_relationship(
    session: Session,
    project: Project,
    *,
    from_entity: Entity,
    to_entity: Entity,
    relationship_type: str,
    properties: dict | None = None,
) -> EntityRelationship:
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=from_entity.id,
        to_entity_id=to_entity.id,
        relationship_type=relationship_type,
        properties=properties or {},
    )
    session.add(relationship)
    session.commit()
    session.refresh(relationship)
    return relationship


def relationship_effect(
    session: Session,
    project: Project,
    relationship: EntityRelationship,
    *,
    kind: str,
    properties: dict | None = None,
) -> dict:
    target = session.get(Entity, relationship.from_entity_id)
    assert target is not None
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="branch_relationship_test",
        display_name="Branch relationship test",
        target_entity_type=target.entity_type,
    )
    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=uuid.uuid4(),
        target_entity_id=target.id,
        parameters={"relationship_id": str(relationship.id)},
    )
    effect = {"kind": kind, "relationship_ref": "param:relationship_id"}
    if properties is not None:
        effect["properties"] = properties
    _projection_run, envelope = start_projection_run(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        source_asset_id=run.id,
        projector_id="test:branch_relationship_effect",
        write_scope=f"test:{run.id}",
    )
    return _execute_effect(
        session,
        operation_type=operation_type,
        run=run,
        context=_EffectContext(target=target),
        effect=effect,
        envelope=envelope,
        effect_index=0,
    )


def test_relationship_update_is_real_in_branch_and_main_is_unchanged(
    db_session: Session,
    project: Project,
) -> None:
    source = create_entity(db_session, project, name="Source")
    target = create_entity(db_session, project, name="Target")
    main_relationship = create_relationship(
        db_session,
        project,
        from_entity=source,
        to_entity=target,
        relationship_type="assigned_to",
        properties={"capacity": 26},
    )
    main_relationship_id = main_relationship.id
    branch = create_branch(db_session, project)

    with project_branch_scope(branch.id):
        result = relationship_effect(
            db_session,
            project,
            main_relationship,
            kind="update_relationship",
            properties={"capacity": 99},
        )
        db_session.commit()
        branch_relationship = db_session.exec(
            select(EntityRelationship)
            .where(EntityRelationship.id == uuid.UUID(result["relationship_id"]))
            .where(col(EntityRelationship.project_branch_id) == branch.id)
        ).one()
        assert branch_relationship.id != main_relationship_id
        assert branch_relationship.properties == {"capacity": 99}

    db_session.expire_all()
    persisted_main = db_session.get(EntityRelationship, main_relationship_id)
    assert persisted_main is not None
    assert persisted_main.properties == {"capacity": 26}


@pytest.mark.usefixtures("acting_admin")
def test_branch_relationship_and_lineage_are_invisible_on_main(
    db_session: Session,
    project: Project,
) -> None:
    source = create_entity(db_session, project, name="Source")
    target = create_entity(db_session, project, name="Target")
    branch = create_branch(db_session, project)
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="branch_lineage_test",
        display_name="Branch lineage test",
        target_entity_type=target.entity_type,
    )
    db_session.add(operation_type)
    db_session.commit()

    with project_branch_scope(branch.id):
        run = OntologyOperationRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            operation_type_id=operation_type.id,
            target_entity_id=target.id,
        )
        db_session.add(run)
        db_session.commit()
        run_id = run.id
        relationship = create_relationship(
            db_session,
            project,
            from_entity=source,
            to_entity=target,
            relationship_type="assigned_to",
        )
        edge = AssetEdge(
            tenant_id=project.tenant_id,
            upstream_kind=AssetKind.ONTOLOGY_OPERATION.value,
            upstream_id=run_id,
            downstream_kind=AssetKind.ENTITY.value,
            downstream_id=target.id,
            edge_type="produces",
            downstream_locator={"relationship_id": str(relationship.id)},
        )
        db_session.add(edge)
        db_session.commit()
        scoped_rows = canonical_relationship_rows_for_project(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            limit=100,
        )
        assert {row.relationship_id for row in scoped_rows} == {relationship.id}

    assert (
        canonical_relationship_rows_for_project(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            limit=100,
        )
        == []
    )
    assert db_session.exec(select(AssetEdge).where(AssetEdge.upstream_id == run_id)).all() == []
