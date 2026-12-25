"""Main reads of entities stay correct and indexed once merged branches' rows are Main.

Entities are Main by membership for a layered merge's member. The fixture
mirrors production's shape: Main rows, one branch that may be a layered Main
member, more and newer rows on branches that are not, and a larger archived
branch history. ANALYZE reads every row, so the plans
asserted here do not depend on a random sample.
"""

from __future__ import annotations

import importlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlmodel import Session, col, select

from backend.core.db.owner_operations import analyze_table
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import (
    MAIN_MEMBERS_SQL,
    main_owned_clause,
    main_owned_sql,
)
from backend.core.ontology.branch_visibility_arms import (
    main_arm_clauses,
    main_arms_sql,
    visible_rows_sql,
)
from backend.models.knowledge.entities import Entity
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import (
    AssetKind,
    count_project_assets,
    kind_facet_counts,
    list_project_assets,
)
from backend.modules.assets.registry import get_kind
from backend.modules.assets.workspace_query import _kind_arm_select, _kind_selects
from backend.modules.ontology.entity_branch_scope import entity_branch_scope_sql
from backend.modules.ontology.entity_ordering import EntityOrder
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.unit.branches.test_main_membership_visibility import _branch, _join_main

pytestmark = pytest.mark.integration

# Plan tests need production's proportions: few Main-visible rows among many
# live and archived branch rows. Correctness tests need only a handful.
PLAN_SCALE = {"main": 2000, "member": 2000, "other": 20000, "archived": 40000}
SMALL_SCALE = {"main": 40, "member": 40, "other": 80, "archived": 20}
OTHER_BRANCHES = 10
_STAMP = datetime(2025, 1, 1, tzinfo=UTC)


def _world(
    session: Session, project, *, members: int, scale: dict[str, int] = PLAN_SCALE
) -> dict[str, Any]:
    member = _branch(session, project, "Merged")
    if members:
        _join_main(session, project, member)
    others = [_branch(session, project, f"Rebuild {i}") for i in range(OTHER_BRANCHES)]

    def row(name: str, label: uuid.UUID | None, seconds: int, **extra: Any) -> dict:
        return {
            "id": uuid.uuid4(),
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "canonical_name": name,
            "entity_type": "person",
            "project_branch_id": label,
            "updated_at": _STAMP + timedelta(seconds=seconds),
            "archived_at": None,
            **extra,
        }

    # Main and the member interleave in time; the non-member branch is newest.
    main = [row(f"Main {i}", None, 2 * i) for i in range(scale["main"])]
    merged = [row(f"Member {i}", member.id, 2 * i + 1) for i in range(scale["member"])]
    churn = [
        row(f"Other {i}", others[i % OTHER_BRANCHES].id, 10**6 + i) for i in range(scale["other"])
    ]
    archived = [row("Main 0", None, 10**7, archived_at=_STAMP)]
    # Most archived rows are superseded branch copies, as in production.
    archived += [
        row(f"Old {i}", others[i % OTHER_BRANCHES].id, -i, archived_at=_STAMP)
        for i in range(scale["archived"])
    ]
    connection = session.connection()
    connection.execute(sa.insert(Entity.__table__), main + merged + churn + archived)
    # Only the columns the asserted plans depend on; a full-sample ANALYZE of
    # just these keeps the plans deterministic without analyzing wide columns.
    connection.execute(sa.text("SET LOCAL default_statistics_target = 1000"))
    # A column-list ANALYZE has no owner function; run it as the owner.
    with schema_owner(connection):
        connection.execute(
            sa.text(
                "ANALYZE entities "
                "(project_id, tenant_id, entity_type, project_branch_id, archived_at, updated_at, "
                "access_tuple_id)"  # row security filters on it
            )
        )
    analyze_table(connection, "project_main_members")
    return {"main": main, "member": merged}


def _newest(rows: list[dict], limit: int) -> list[uuid.UUID]:
    ordered = sorted(rows, key=lambda r: (-r["updated_at"].timestamp(), r["id"]))
    return [r["id"] for r in ordered[:limit]]


class _Capture:
    def __init__(self, connection: sa.Connection, prefix: str) -> None:
        self.connection, self.prefix, self.statements = connection, prefix, []

    def __enter__(self) -> "_Capture":
        sa.event.listen(self.connection, "before_cursor_execute", self._on)
        return self

    def __exit__(self, *_: Any) -> None:
        sa.event.remove(self.connection, "before_cursor_execute", self._on)

    def _on(self, _conn, _cursor, statement, parameters, _context, _many) -> None:
        if self.prefix in statement:
            self.statements.append((statement, parameters))


def _plan(connection: sa.Connection, statement: str, parameters: Any) -> dict:
    return connection.exec_driver_sql(
        "EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters
    ).scalar_one()[0]["Plan"]


def _nodes(node: dict) -> Iterator[dict]:
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def _entity_scans(plan: dict) -> list[dict]:
    return [node for node in _nodes(plan) if node.get("Relation Name") == "entities"]


def _index_names(plan: dict) -> set[str]:
    return {node["Index Name"] for node in _nodes(plan) if "Index Name" in node}


def _assert_no_entity_seq_scan(plan: dict) -> None:
    kinds = [node["Node Type"] for node in _entity_scans(plan)]
    assert kinds and "Seq Scan" not in kinds, kinds


def _visibility(session: Session, project):
    return entity_visibility(session, project_id=project.id, tenant_id=project.tenant_id)


def test_tables_without_member_arm_keep_their_exact_sql():
    assert main_arms_sql("d", table="data_tables") == [main_owned_sql("d", table="data_tables")]
    assert main_arms_sql("d", table="data_tables") == ["d.project_branch_id IS NULL"]
    assert MAIN_MEMBERS_SQL == (
        "ARRAY(SELECT main_member.branch_id FROM project_main_members main_member "
        "WHERE main_member.state = 'member')"
    )
    [clause] = main_arm_clauses(DataTable)
    assert (
        str(clause) == str(main_owned_clause(DataTable)) == "data_tables.project_branch_id IS NULL"
    )
    info = get_kind(AssetKind.DATATABLE)
    project_id = uuid.uuid4()
    with selected_branch_scope(None):
        [single] = _kind_selects(info, project_id)
        assert str(single) == str(_kind_arm_select(info, project_id))
    assert "project_main_members" not in str(single)


def test_visible_relationship_rows_scope_every_owner_arm_to_the_project():
    sql = visible_rows_sql(
        "tabular_relationship_bundles", branch=":branch_id", where="project_id=:project_id"
    )
    assert sql.startswith("(") and sql.endswith(")")
    arms = sql[1:-1].split(" UNION ALL ")
    assert len(arms) == 3
    assert all("AND (project_id=:project_id)" in arm for arm in arms)


def test_member_arm_is_a_semi_join_beside_the_base_arm():
    base, member = main_arms_sql("e", table="entities")
    assert base == "e.project_branch_id IS NULL"
    members = (
        "SELECT main_member.branch_id FROM project_main_members "
        "main_member WHERE main_member.state = 'member'"
    )
    # Gated: with no members the arm reads nothing, whatever plan it got.
    assert member == f"EXISTS ({members}) AND e.project_branch_id IN ({members})"
    scope = entity_branch_scope_sql(
        current_branch_selected=False, set_based_entity_scope=False, entity_ids_param="ids"
    )
    assert len(scope.main_arms) == 2


@pytest.mark.parametrize("members", [0, 1])
def test_layered_main_reads_include_exactly_member_rows(db_session, project, members):
    world = _world(db_session, project, members=members, scale=SMALL_SCALE)
    visible = world["main"] + (world["member"] if members else [])
    newest_updated = EntityOrder(key="updated_at", direction="desc", kind="builtin", value_type="")
    with selected_branch_scope(None):
        page = list_project_assets(
            db_session,
            project.id,
            kinds=[AssetKind.ENTITY],
            limit=10,
            offset=5,
            include_asset_details=False,
        )
        total = count_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])
        facets = kind_facet_counts(db_session, project.id)
        visibility = _visibility(db_session, project)
        visibility_page = visibility.page(order=newest_updated, limit=10)
        names = {"Main 7", "Member 7", "Other 7"}
        found = db_session.exec(
            select(Entity.canonical_name).where(
                col(Entity.project_id) == project.id,
                col(Entity.archived_at).is_(None),
                main_owned_clause(Entity),
                col(Entity.canonical_name).in_(names),
            )
        ).all()
    assert [asset.id for asset in page] == _newest(visible, 15)[5:]
    assert [row.entity_id for row in visibility_page] == _newest(visible, 10)
    assert total == visibility.count() == facets[AssetKind.ENTITY] == len(visible)
    assert sum(visibility.counts_by_type().values()) == len(visible)
    assert sorted(found) == (["Main 7", "Member 7"] if members else ["Main 7"])


def test_layered_main_reads_plan_each_arm_on_its_own_index(db_session, project):
    """One analyzed world, every rewritten read's plan."""

    world = _world(db_session, project, members=1)
    _check_workspace_page(db_session, project, world)
    _check_visibility_count(db_session, project)
    _check_name_lookup(db_session, project)
    _check_workspace_count(db_session, project, facets=False)
    _check_workspace_count(db_session, project, facets=True)


def _check_workspace_page(db_session, project, world) -> None:
    connection = db_session.connection()
    with selected_branch_scope(None), _Capture(connection, "workspace_candidates") as seen:
        page = list_project_assets(
            db_session,
            project.id,
            kinds=[AssetKind.ENTITY],
            limit=50,
            include_asset_details=False,
        )
    assert [asset.id for asset in page] == _newest(world["main"] + world["member"], 50)
    [(statement, parameters)] = seen.statements
    plan = _plan(connection, statement, parameters)
    _assert_no_entity_seq_scan(plan)
    scans = _entity_scans(plan)
    assert {scan["Index Name"] for scan in scans} == {
        "ix_entities_main_active_workspace_updated",
        "ix_entities_branch_active_workspace_updated",
    }
    # Each arm stops after the page: no scan walks the non-member branch.
    assert all(scan["Actual Rows"] <= 50 for scan in scans)
    assert all(scan.get("Rows Removed by Filter", 0) == 0 for scan in scans)
    assert any(node["Node Type"] == "Merge Append" for node in _nodes(plan))


def _check_visibility_count(db_session, project) -> None:
    connection = db_session.connection()
    with (
        selected_branch_scope(None),
        _Capture(connection, "UNION ALL SELECT * FROM entities entity_row") as seen,
    ):
        assert _visibility(db_session, project).count() == PLAN_SCALE["main"] + PLAN_SCALE["member"]
    [(statement, parameters)] = seen.statements
    plan = _plan(connection, statement, parameters)
    _assert_no_entity_seq_scan(plan)
    # The base arm reads a Main-bounded index: the Main-only partial index, or
    # the label-keyed type index with ``project_branch_id IS NULL`` as its
    # condition. Both read only Main's rows (asserted below).
    assert _index_names(plan) & {"ix_entities_main_active_name", "ix_entities_active_branch_type"}
    # Each arm reads only its own rows: nothing from the non-member branches.
    arm_rows = sum(scan["Actual Rows"] for scan in _entity_scans(plan))
    assert arm_rows == PLAN_SCALE["main"] + PLAN_SCALE["member"]


def _check_name_lookup(db_session, project) -> None:
    statement = select(Entity.id).where(
        col(Entity.project_id) == project.id,
        col(Entity.archived_at).is_(None),
        main_owned_clause(Entity),
        col(Entity.canonical_name).in_(["Main 3", "Member 3", "Other 3"]),
    )
    connection = db_session.connection()
    with _Capture(connection, "entities.canonical_name IN") as seen:
        assert len(db_session.exec(statement).all()) == 2
    [(sql, parameters)] = seen.statements
    plan = _plan(connection, sql, parameters)
    assert plan["Actual Rows"] == 2
    _assert_no_entity_seq_scan(plan)
    bitmap_or = [node for node in _nodes(plan) if node["Node Type"] == "BitmapOr"]
    assert len(bitmap_or) == 1
    assert _index_names(bitmap_or[0]) == {
        "ix_entities_main_active_name",
        "ix_entities_branch_active_name",
    }


def _check_workspace_count(db_session, project, *, facets: bool) -> None:
    connection = db_session.connection()
    with selected_branch_scope(None), _Capture(connection, "project_main_members") as seen:
        if facets:
            result = kind_facet_counts(db_session, project.id)[AssetKind.ENTITY]
        else:
            result = count_project_assets(db_session, project.id, kinds=[AssetKind.ENTITY])
    expected = PLAN_SCALE["main"] + PLAN_SCALE["member"]
    assert result == expected
    [(statement, parameters)] = seen.statements
    plan = _plan(connection, statement, parameters)
    _assert_no_entity_seq_scan(plan)
    assert sum(scan["Actual Rows"] for scan in _entity_scans(plan)) == expected


def test_twin_index_migration_is_retry_safe_and_reversible(engine, monkeypatch):
    migration = importlib.import_module(
        "backend.migrations.versions.0598_entity_branch_twin_indexes"
    )
    declared = {index.name: index for index in Entity.__table__.indexes}
    assert [c.name for c in declared[migration._NAME].columns] == [
        "project_id",
        "canonical_name",
        "project_branch_id",
    ]
    assert migration._UPDATED in declared
    isolated = sa.create_engine(engine.url)
    schema = f"entity_twins_{uuid.uuid4().hex}"
    definition = sa.text("SELECT lower(pg_get_indexdef(to_regclass(:name)))")
    try:
        with isolated.connect() as connection:
            connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(sa.text(f'SET search_path TO "{schema}"'))
            connection.execute(
                sa.text(
                    "CREATE TABLE entities (id uuid PRIMARY KEY, project_id uuid, "
                    "canonical_name varchar(512), project_branch_id uuid, "
                    "updated_at timestamptz, archived_at timestamptz)"
                )
            )
            # A stale, differently shaped index under the same name is rebuilt.
            connection.execute(sa.text(f"CREATE INDEX {migration._NAME} ON entities (project_id)"))
            connection.commit()
            context = MigrationContext.configure(connection)
            monkeypatch.setattr(migration, "op", Operations(context))
            for _ in range(2):
                with context.begin_transaction():
                    migration.upgrade()
            name_def = connection.execute(definition, {"name": migration._NAME}).scalar_one()
            updated_def = connection.execute(definition, {"name": migration._UPDATED}).scalar_one()
            assert "(project_id, canonical_name, project_branch_id)" in name_def
            assert "(project_id, project_branch_id, updated_at desc, id)" in updated_def
            for created in (name_def, updated_def):
                assert "(archived_at is null) and (project_branch_id is not null)" in created
            connection.commit()
            with context.begin_transaction():
                migration.downgrade()
            for name in (migration._NAME, migration._UPDATED):
                gone = connection.execute(sa.text("SELECT to_regclass(:n)"), {"n": name})
                assert gone.scalar_one() is None
    finally:
        with isolated.begin() as connection:
            connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        isolated.dispose()
