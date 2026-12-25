from __future__ import annotations

import importlib
import json
import uuid
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration

_INDEX = "ix_project_branch_changes_overlay_lookup"
_INDEX_PREFIX = ("branch_id", "resource_kind")
_LEDGER_ROWS = 20_000
MIGRATION = importlib.import_module("backend.migrations.versions.0505_branch_overlay_lookup_index")


def _seed_branch_ledger(session: Session, project: Project) -> uuid.UUID:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"overlay-plan-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    session.add(branch)
    session.flush()
    # Deletions name a Main row without needing a branch copy, so the ledger can be
    # filled without 20,000 real records behind it.
    session.execute(
        text(
            """
            INSERT INTO project_branch_changes (
              id, created_at, updated_at, tenant_id, project_id, branch_id,
              resource_kind, resource_id, logical_resource_id, display_name,
              change_type, staged, details
            )
            SELECT
              md5('change-' || value::text)::uuid, now(), now(), :tenant_id,
              :project_id, :branch_id,
              CASE WHEN value % 2 = 0 THEN 'entity' ELSE 'relationship' END,
              md5('resource-' || value::text)::uuid,
              md5('logical-' || value::text)::uuid,
              'ledger-' || value::text, 'deleted', false, '{}'::jsonb
            FROM generate_series(1, :ledger_rows) value
            """
        ),
        {
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "branch_id": branch.id,
            "ledger_rows": _LEDGER_ROWS,
        },
    )
    return branch.id


def _plan_nodes(node: dict[str, object]) -> Iterator[dict[str, object]]:
    yield node
    for child in node.get("Plans", []):
        assert isinstance(child, dict)
        yield from _plan_nodes(child)


@pytest.mark.parametrize("resource_kind", ["entity", "relationship"])
def test_overlay_probe_uses_exact_composite_index_at_branch_ledger_scale(
    db_session: Session,
    project: Project,
    resource_kind: str,
) -> None:
    branch_id = _seed_branch_ledger(db_session, project)
    plan = db_session.execute(
        text(
            """
            EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
            SELECT count(*)
            FROM generate_series(1, 10000) value
            WHERE EXISTS (
              SELECT 1
              FROM project_branch_changes branch_change
              WHERE branch_change.branch_id = :branch_id
                AND branch_change.resource_kind = :resource_kind
                AND branch_change.logical_resource_id
                      = md5('logical-' || value::text)::uuid
            )
            """
        ),
        {"branch_id": branch_id, "resource_kind": resource_kind},
    ).scalar_one()[0]
    index_nodes = [node for node in _plan_nodes(plan["Plan"]) if node.get("Index Name") == _INDEX]

    assert index_nodes
    assert all(
        all(column in str(node.get("Index Cond")) for column in _INDEX_PREFIX)
        and int(node.get("Actual Loops", 0)) == 1
        and "Filter" not in node
        for node in index_nodes
    ), json.dumps(index_nodes, indent=2)
    assert any(
        "logical_resource_id" in str(node.get("Hash Cond")) for node in _plan_nodes(plan["Plan"])
    ), json.dumps(plan, indent=2)
    assert plan["Execution Time"] < 1_000


@pytest.fixture
def isolated_migration_schema(database_url: str) -> Iterator[tuple[Engine, str]]:
    schema = f"overlay_index_{uuid.uuid4().hex[:12]}"
    engine = create_engine(
        make_url(database_url.replace("+asyncpg", "")),
        poolclass=NullPool,
    )
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(
                text(
                    """
                    CREATE TABLE project_branch_changes (
                      branch_id uuid NOT NULL,
                      resource_kind text NOT NULL,
                      logical_resource_id uuid NOT NULL
                    )
                    """
                )
            )
            connection.execute(
                text(
                    """
                    INSERT INTO project_branch_changes
                      (branch_id, resource_kind, logical_resource_id)
                    VALUES
                      ('00000000-0000-0000-0000-000000000001', 'entity',
                       '00000000-0000-0000-0000-000000000011'),
                      ('00000000-0000-0000-0000-000000000001', 'entity',
                       '00000000-0000-0000-0000-000000000012')
                    """
                )
            )
        yield engine, schema
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def test_migration_repairs_invalid_build_and_downgrades_online(
    isolated_migration_schema: tuple[Engine, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, schema = isolated_migration_schema
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(
                text(
                    f"CREATE UNIQUE INDEX CONCURRENTLY {_INDEX} "
                    "ON project_branch_changes (branch_id)"
                )
            )
        invalid = connection.scalar(
            text(
                """
                SELECT NOT indisvalid
                FROM pg_index
                WHERE indexrelid = to_regclass(:index_name)
                """
            ),
            {"index_name": _INDEX},
        )
        assert invalid is True

    with engine.connect() as connection:
        connection.execute(text(f'SET search_path TO "{schema}"'))
        connection.commit()
        context = MigrationContext.configure(connection)
        operations = Operations(context)
        monkeypatch.setattr(MIGRATION, "op", operations)
        with context.begin_transaction():
            MIGRATION.upgrade()
        definition = connection.scalar(
            text("SELECT pg_get_indexdef(to_regclass(:index_name))"),
            {"index_name": _INDEX},
        )
        assert definition is not None
        assert "(branch_id, resource_kind, logical_resource_id)" in definition

        with context.begin_transaction():
            MIGRATION.downgrade()
        assert (
            connection.scalar(text("SELECT to_regclass(:index_name)"), {"index_name": _INDEX})
            is None
        )
