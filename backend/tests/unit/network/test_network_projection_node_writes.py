"""A projection rebuild updates the node rows it has and inserts only new ones."""

# ruff: noqa: F403,F405

from __future__ import annotations

import uuid

from sqlalchemy import text

from backend.tests.support.database_roles import owner_role
from backend.tests.unit.network.network_graph_projection_helpers import *  # noqa: F403


def _entity(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        mention_count=1,
    )


def _link(project: Project, source: Entity, target: Entity) -> EntityRelationship:
    return EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="supplies",
        properties={},
    )


def _nodes(db_session: Session, projection_id: uuid.UUID) -> dict[uuid.UUID, tuple]:
    db_session.expire_all()
    rows = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            col(NetworkGraphProjectionNode.projection_id) == projection_id
        )
    ).all()
    return {row.entity_id: (row.id, row.x, row.y, row.degree) for row in rows}


def _build(db_session: Session, project: Project) -> NetworkGraphProjection:
    projection = materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    return projection


def test_rebuild_updates_existing_nodes_in_place_and_proposes_only_new_rows(
    db_session: Session,
    project: Project,
) -> None:
    hub, mill = _entity(project, "Haven Oak Mill"), _entity(project, "Cedar Freight")
    db_session.add_all([hub, mill, _link(project, hub, mill)])
    db_session.commit()
    first = _nodes(db_session, _build(db_session, project).id)
    assert {entity_id: values[3] for entity_id, values in first.items()} == {hub.id: 1, mill.id: 1}

    # Record every row proposed for insertion, the rows a BEFORE INSERT trigger
    # such as lodge_record_access runs for.
    proposals = f"node_insert_proposals_{uuid.uuid4().hex[:12]}"
    with owner_role(db_session):
        db_session.execute(text(f"CREATE TABLE {proposals} (entity_id uuid NOT NULL)"))
        db_session.execute(
            text(
                f"CREATE FUNCTION {proposals}_record() RETURNS trigger LANGUAGE plpgsql "
                f"SECURITY DEFINER SET search_path = public AS $$ "
                f"BEGIN INSERT INTO {proposals} VALUES (NEW.entity_id); RETURN NEW; END $$"
            )
        )
        db_session.execute(
            text(
                f"CREATE TRIGGER {proposals} BEFORE INSERT ON network_graph_projection_nodes "
                f"FOR EACH ROW EXECUTE FUNCTION {proposals}_record()"
            )
        )
        db_session.commit()
    try:
        yard = _entity(project, "North Yard")
        db_session.add_all([yard, _link(project, hub, yard)])
        db_session.commit()
        projection = _build(db_session, project)
        with owner_role(db_session):
            proposed = set(
                db_session.execute(text(f"SELECT entity_id FROM {proposals}")).scalars().all()
            )
    finally:
        db_session.rollback()
        with owner_role(db_session):
            db_session.execute(
                text(f"DROP TRIGGER IF EXISTS {proposals} ON network_graph_projection_nodes")
            )
            db_session.execute(text(f"DROP FUNCTION IF EXISTS {proposals}_record()"))
            db_session.execute(text(f"DROP TABLE IF EXISTS {proposals}"))
            db_session.commit()

    second = _nodes(db_session, projection.id)
    assert proposed == {yard.id}
    assert set(second) == {hub.id, mill.id, yard.id}
    assert second[hub.id][3] == 2
    # An existing node keeps its row; the layout pass owns its position.
    for entity_id in (hub.id, mill.id):
        assert second[entity_id][0] == first[entity_id][0]
