"""Branch copy-on-write remains statement-bounded for entity windows."""

from __future__ import annotations

from sqlalchemy import event
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.object_state import ensure_branch_entities
from backend.modules.project_branches.copy_on_write_bulk import visible_rows_for_kind


def test_entity_and_adjacent_edge_copy_is_batched_and_resolves_physical_ids(
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="branch_batch_probe",
            canonical_name=f"Entity {index}",
        )
        for index in range(40)
    ]
    db_session.add_all(entities)
    db_session.flush()
    relationships = [
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=entities[index].id,
            to_entity_id=entities[index + 1].id,
            relationship_type="next",
        )
        for index in range(len(entities) - 1)
    ]
    db_session.add_all(relationships)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Batch copy probe",
        status="active",
    )
    db_session.add(branch)
    db_session.commit()
    entity_ids = [entity.id for entity in entities]
    relationship_ids = [relationship.id for relationship in relationships]
    entities = list(
        db_session.scalars(select(Entity).where(col(Entity.id).in_(entity_ids))).all()
    )
    relationships = list(
        db_session.scalars(
            select(EntityRelationship).where(col(EntityRelationship.id).in_(relationship_ids))
        ).all()
    )
    statements: list[str] = []
    bind = db_session.get_bind()

    def capture(
        _connection: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(bind, "before_cursor_execute", capture)
    try:
        with project_branch_scope(branch.id):
            working = ensure_branch_entities(db_session, entities)
            db_session.flush()
            assert all(entity.project_branch_id == branch.id for entity in working)
            working_relationship_id = visible_rows_for_kind(
                db_session,
                EntityRelationship,
                [relationships[0].id],
                resource_kind="relationship",
            )[relationships[0].id].id
            assert (
                visible_rows_for_kind(
                    db_session,
                    EntityRelationship,
                    [working_relationship_id],
                    resource_kind="relationship",
                )[working_relationship_id].id
                == working_relationship_id
            )
    finally:
        event.remove(bind, "before_cursor_execute", capture)

    assert len(statements) <= 20, "\n\n".join(statements)
