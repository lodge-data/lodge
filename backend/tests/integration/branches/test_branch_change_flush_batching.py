"""Branch audit writes stay bounded and atomic at the real ORM flush boundary."""

import uuid

import pytest
from sqlalchemy import event, text
from sqlmodel import Session, select

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.materialization.relationships import (
    persist_new_tabular_relationships,
)


@pytest.fixture
def committed_branch_graph(engine, db_session):
    with Session(engine) as session:
        owner = User(email=f"branch-batch-{uuid.uuid4()}@test.local", display_name="Audit owner")
        session.add(owner)
        session.flush()
        project = Project(name="Branch batch", owner_id=owner.id)
        session.add(project)
        session.flush()
        branch = ProjectBranch(name="Working", project_id=project.id, clock_at=utcnow())
        session.add(branch)
        session.flush()
        project_id, tenant_id, branch_id, owner_id = (
            project.id,
            project.tenant_id,
            branch.id,
            owner.id,
        )
        with selected_branch_scope(branch_id):
            nodes = [
                Entity(
                    project_id=project_id,
                    tenant_id=tenant_id,
                    project_branch_id=branch_id,
                    canonical_name=f"Node {index}",
                    entity_type="team",
                )
                for index in range(1005)
            ]
            session.add_all(nodes)
            session.flush()
            edges = [
                EntityRelationship(
                    project_id=project_id,
                    tenant_id=tenant_id,
                    project_branch_id=branch_id,
                    from_entity_id=nodes[0].id,
                    to_entity_id=nodes[1].id,
                    relationship_type=f"existing_{index}",
                )
                for index in range(7)
            ]
            session.add_all(edges)
            session.flush()
            session.execute(
                text(
                    "UPDATE project_branch_changes SET staged=true, staged_fingerprint='staged', "
                    "staged_at=now(), staged_by=:owner, before_fingerprint='before', "
                    "committed_fingerprint='committed' WHERE branch_id=:branch"
                ),
                {"owner": owner_id, "branch": branch_id},
            )
            shared_resource_id = nodes[0].id
            session.commit()
        other_project = Project(
            name="Other tenant project", owner_id=owner_id, tenant_id=uuid.uuid4()
        )
        session.add(other_project)
        session.flush()
        other_branch = ProjectBranch(
            name="Other",
            project_id=other_project.id,
            tenant_id=other_project.tenant_id,
            clock_at=utcnow(),
        )
        session.add(other_branch)
        session.flush()
        session.add(
            ProjectBranchChange(
                project_id=other_project.id,
                tenant_id=other_project.tenant_id,
                branch_id=other_branch.id,
                resource_kind="entity",
                resource_id=shared_resource_id,
                logical_resource_id=shared_resource_id,
                display_name="Other tenant marker",
                change_type="created",
                staged=True,
                after_fingerprint="other",
            )
        )
        other_project_id, other_branch_id = other_project.id, other_branch.id
        session.commit()
    try:
        yield project_id, tenant_id, branch_id, other_branch_id
    finally:
        with Session(engine) as session:
            session.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
            session.execute(text("DELETE FROM projects WHERE id=:id"), {"id": other_project_id})
            session.execute(text("DELETE FROM users WHERE id=:id"), {"id": owner_id})
            session.commit()


def test_relationship_drain_batches_dirty_resource_audit_and_preserves_fields(
    engine, committed_branch_graph
):
    project_id, tenant_id, branch_id, other_branch_id = committed_branch_graph
    with Session(engine) as session, selected_branch_scope(branch_id):
        nodes = session.exec(select(Entity).where(Entity.project_id == project_id)).all()
        edges = session.exec(
            select(EntityRelationship).where(EntityRelationship.project_id == project_id)
        ).all()
        other_marker = session.execute(
            text("SELECT to_jsonb(c) FROM project_branch_changes c WHERE branch_id=:branch"),
            {"branch": other_branch_id},
        ).scalar_one()
        for node in nodes:
            node.canonical_name += " changed"
        for edge in edges:
            edge.properties = {"updated": True}
        expected = {row.id: scoped_object_fingerprint(row) for row in [*nodes, *edges]}
        new_edges = [
            EntityRelationship(
                project_id=project_id,
                tenant_id=tenant_id,
                project_branch_id=branch_id,
                from_entity_id=nodes[0].id,
                to_entity_id=nodes[1].id,
                relationship_type=f"new_{index}",
            )
            for index in range(20)
        ]
        batches = []

        def record_batch(_conn, _cursor, statement, _params, context, _many):
            if statement.startswith("INSERT INTO project_branch_changes"):
                batches.append(len(context.compiled.statement._multi_values[0]))

        connection = session.connection()
        event.listen(connection, "before_cursor_execute", record_batch)
        try:
            assert persist_new_tabular_relationships(session, relationships=new_edges) == 20
        finally:
            event.remove(connection, "before_cursor_execute", record_batch)
        assert batches == [1000, 12]
        assert (
            session.execute(
                text("SELECT to_jsonb(c) FROM project_branch_changes c WHERE branch_id=:branch"),
                {"branch": other_branch_id},
            ).scalar_one()
            == other_marker
        )
        rows = (
            session.execute(
                text("SELECT * FROM project_branch_changes WHERE branch_id=:branch"),
                {"branch": branch_id},
            )
            .mappings()
            .all()
        )
        assert len(rows) == 1032
        for row in rows:
            assert row.project_id == project_id and row.tenant_id == tenant_id
            if row.resource_id in expected:
                assert row.after_fingerprint == expected[row.resource_id]
                assert row.change_type == "updated"
                assert row.details == {"source": "branch_write_guard"}
                assert row.before_fingerprint == "before"
                assert row.committed_fingerprint == "committed"
                assert not row.staged
                assert row.staged_fingerprint is row.staged_at is row.staged_by is None
            else:
                assert row.change_type == "created"
        session.commit()
    with Session(engine) as session:
        assert (
            session.execute(
                text(
                    "SELECT count(*) FROM project_branch_changes "
                    "WHERE branch_id=:branch AND change_type='updated'"
                ),
                {"branch": branch_id},
            ).scalar_one()
            == 1012
        )


def test_repeated_resource_flush_and_savepoint_rollback_keep_matching_audit(
    engine, committed_branch_graph
):
    project_id, _tenant_id, branch_id, _other_branch_id = committed_branch_graph
    with Session(engine) as session, selected_branch_scope(branch_id):
        node = session.exec(select(Entity).where(Entity.project_id == project_id)).first()
        node.canonical_name = "Intermediate"
        node.canonical_name = "Committed change"
        session.flush()
        expected = scoped_object_fingerprint(node)
        original_id = node.id
        with pytest.raises(RuntimeError, match="cancelled"):
            with session.begin_nested():
                node.canonical_name = "Cancelled change"
                session.flush()
                assert session.execute(
                    text(
                        "SELECT after_fingerprint FROM project_branch_changes "
                        "WHERE branch_id=:branch AND resource_id=:id"
                    ),
                    {"branch": branch_id, "id": original_id},
                ).scalar_one() == scoped_object_fingerprint(node)
                raise RuntimeError("cancelled")
        assert node.canonical_name == "Committed change"
        assert (
            session.execute(
                text(
                    "SELECT after_fingerprint FROM project_branch_changes "
                    "WHERE branch_id=:branch AND resource_id=:id"
                ),
                {"branch": branch_id, "id": original_id},
            ).scalar_one()
            == expected
        )
        session.rollback()
    with Session(engine) as session, selected_branch_scope(branch_id):
        node = session.get(Entity, original_id)
        assert node.canonical_name.startswith("Node ")
        marker = session.execute(
            text(
                "SELECT change_type, staged, before_fingerprint FROM project_branch_changes "
                "WHERE branch_id=:branch AND resource_id=:id"
            ),
            {"branch": branch_id, "id": original_id},
        ).one()
        assert tuple(marker) == ("created", True, "before")
