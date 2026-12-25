"""Branch identity index changes are reversible and cover the shipped reader."""

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.modules.ontology.read_models.branch_entity_identity import canonical_branch_entity_sql
from backend.modules.project_branches.copy_on_write import ensure_working_copy


def test_canonical_branch_identity_rejects_untrusted_marker_expression():
    with pytest.raises(ValueError, match="Invalid project branch ID SQL expression"):
        canonical_branch_entity_sql(
            "endpoint.id",
            "identity",
            project_branch_id_sql="endpoint.project_branch_id; DROP TABLE entities",
        )


def test_branch_cover_migration_upgrade_retry_and_downgrade(owner_engine, monkeypatch):
    migration = importlib.import_module(
        "backend.migrations.versions.0558_branch_identity_read_cover"
    )
    schema = f"branch_cover_{uuid.uuid4().hex}"
    indexes = {
        "resource_id": "resource_id",
        "overlay_lookup": "branch_id, resource_kind, logical_resource_id",
    }
    with owner_engine.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.execute(text(f'SET search_path TO "{schema}"'))
        connection.execute(
            text("""CREATE TABLE project_branch_changes (
            resource_id uuid, logical_resource_id uuid, branch_id uuid,
            project_id uuid, tenant_id uuid, resource_kind text)""")
        )
        for key, columns in indexes.items():
            connection.execute(
                text(
                    f"CREATE INDEX ix_project_branch_changes_{key} "
                    f"ON project_branch_changes ({columns})"
                )
            )
        connection.commit()
        context = MigrationContext.configure(connection)
        monkeypatch.setattr(migration, "op", Operations(context))
        try:

            def state():
                return [
                    connection.execute(
                        text("""SELECT indexrelid,
                    pg_get_indexdef(indexrelid), indisvalid FROM pg_index
                    WHERE indexrelid=to_regclass(:name)"""),
                        {"name": f"ix_project_branch_changes_{key}"},
                    ).one()
                    for key in indexes
                ]

            before = state()
            with context.begin_transaction():
                migration.upgrade()
            covered = state()
            assert all(row.indisvalid and "INCLUDE" in row[1] for row in covered)
            with context.begin_transaction():
                migration.upgrade()
            assert state() == covered
            with context.begin_transaction():
                migration.downgrade()
            assert all(row.indisvalid for row in state())
            assert [row[1] for row in state()] == [row[1] for row in before]
        finally:
            connection.rollback()
            connection.execute(text("RESET search_path"))
            connection.commit()
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            connection.commit()


def test_canonical_branch_identity_uses_covering_indexes(db_session, project):
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="person",
        canonical_name="Original",
    )
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Cover")
    db_session.add_all([entity, branch])
    db_session.flush()
    with selected_branch_scope(branch.id):
        working = ensure_working_copy(
            db_session, entity, resource_kind="entity", display_name="Copy"
        )
        db_session.flush()
        # A one-row ledger makes any index equally cheap. Populate independent
        # identities in the same branch so the normal planner estimates apply.
        independent = [
            Entity(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=branch.id,
                entity_type="person",
                canonical_name=f"Independent {index}",
            )
            for index in range(1000)
        ]
        db_session.add_all(independent)
        db_session.flush()
        analyze_table(db_session, "project_branch_changes")
        joins, graph, visible = canonical_branch_entity_sql(
            "endpoint.id",
            "identity",
            project_branch_id_sql="endpoint.project_branch_id",
        )
        assert (
            "identity_requested_copy.logical_resource_id = "
            "COALESCE(identity_original.logical_resource_id, endpoint.id) "
            "AND identity_original.logical_resource_id IS NULL "
            "AND endpoint.project_branch_id IS NULL"
        ) in joins
        sql = f"""WITH effective_revision_memberships AS (
            SELECT NULL::uuid AS member_entity_id, NULL::uuid AS canonical_entity_id WHERE FALSE
        ) SELECT {graph}, {visible} FROM (
            SELECT CAST(:entity AS uuid) AS id, NULL::uuid AS project_branch_id
        ) endpoint {joins}"""
        params = dict(
            entity=entity.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            current_project_branch_id=branch.id,
        )
        expected = db_session.execute(text(sql), params).one()
        assert expected == (entity.id, working.id)
        # Small fixtures favor sequential scans. Verify the real helper is fully
        # covered, without changing the production planner configuration.
        db_session.execute(text("SET LOCAL enable_seqscan=off"))
        db_session.execute(text("SET LOCAL enable_bitmapscan=off"))
        plan = db_session.execute(text("EXPLAIN (FORMAT JSON) " + sql), params).scalar_one()

        def nodes(node):
            yield node
            for child in node.get("Plans", []):
                yield from nodes(child)

        copies = [
            node
            for node in nodes(plan[0]["Plan"])
            if node.get("Relation Name") == "project_branch_changes"
        ]
        assert copies
        assert all(node["Node Type"] == "Index Only Scan" for node in copies), [
            (node["Alias"], node["Node Type"], node.get("Index Name")) for node in copies
        ]
        assert db_session.execute(text(sql), params).one() == expected
