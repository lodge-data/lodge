"""Current and saved table schemas resolve marking aliases in their exact project."""

import importlib
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.duckdb import query_datatable, read_datatable_arrow
from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.core.tables.transactions import commit_snapshot, read_transaction_rows
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.tables.data_tables import DataTable
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def remove_owned_alias_fixture(owner_engine, access_fixture):
    yield
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM lodge_private.legacy_marking_keys WHERE project_id=:p"),
            {"p": access_fixture.project},
        )


def _marked_snapshot(w, monkeypatch, *, unknown=False):
    alias = uuid.uuid4()
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        rows = read_datatable_arrow(session, table)
        dimension = session.scalar(
            text("SELECT dimension_id FROM access_keys WHERE id=:key"), {"key": w.f.marking}
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.legacy_marking_keys(project_id,marking_id,dimension_id,"
                "plain_key,sealed_key,column_key) VALUES(:p,:old,:d,:key,:key,:key)"
            ),
            {"p": w.f.project, "old": alias, "d": dimension, "key": w.f.marking},
        )
        schema = [
            {**column, "access_markings": [str(alias)]}
            if column["name"] == "score"
            else {**column, "access_markings": ["malformed", str(uuid.uuid4())]}
            if unknown and column["name"] == "name"
            else column
            for column in table.columns
        ]
        committed = commit_snapshot(
            session,
            datatable_id=table.id,
            df=rows.to_pandas(),
            schema_snapshot=schema,
            idempotency_key="saved-schema-alias",
        )
        session.commit()
    return alias, schema, committed.transaction_id


def _user(w):
    return AuthUser(
        user_id=w.f.principal.principal_id,
        tenant_id=w.f.tenant,
        email="schema@example.test",
        display_name="Schema reader",
    )


def test_current_aliases_do_not_open_unknown_columns_and_recheck_revocation(world, monkeypatch):
    w = world
    alias, schema, _ = _marked_snapshot(w, monkeypatch, unknown=True)
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        assert read_datatable_arrow(viewer.session, viewer.table).column_names == ["id"]
    w.grant(w.f.first, w.f.second, w.f.marking)
    with w.as_viewer() as viewer:
        result = read_datatable_arrow(viewer.session, viewer.table)
        assert "score" in result.column_names and "name" not in result.column_names
        assert result.column("score").to_pylist() == list(range(0, 100, 10))
        assert (
            str(alias)
            not in ReadGovernor.for_table(viewer.session, viewer.table).scope.cleared_markings
        )
        assert viewer.table.columns == schema
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        assert "score" not in read_datatable_arrow(viewer.session, viewer.table).column_names


def test_saved_schema_keeps_its_alias_after_current_schema_changes(world, monkeypatch):
    w = world
    _, saved, transaction = _marked_snapshot(w, monkeypatch)
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        current = [
            {name: value for name, value in column.items() if name != "access_markings"}
            for column in table.columns
        ]
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=read_datatable_arrow(session, table).to_pandas(),
            schema_snapshot=current,
            idempotency_key="new-unmarked-schema",
        )
        session.commit()
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        assert "score" in read_datatable_arrow(viewer.session, viewer.table).column_names
        assert "score" not in read_transaction_rows(viewer.session, transaction).columns
        assert (
            "score"
            not in read_datatable_arrow(
                viewer.session, viewer.table, transaction_id=transaction
            ).column_names
        )
        with open_datatable_arrow_stream(
            viewer.session, viewer.table, transaction_id=transaction
        ) as stream:
            assert "score" not in stream.column_names
            assert all("score" not in batch.column_names for batch in stream.iter_batches())
        queried = query_datatable(
            viewer.session,
            viewer.table,
            "SELECT * FROM dt",
            transaction_id=transaction,
            load_spatial=False,
        )
        assert "score" not in queried.columns
        handlers = importlib.import_module("backend.api.tables.preview.transactions")

        @contextmanager
        def request_session():
            yield viewer.session

        monkeypatch.setattr(handlers, "get_session", request_session)
        transactions = handlers.list_table_transactions(
            w.table_id, limit=50, offset=0, user=_user(w)
        )
        saved_read = next(row for row in transactions if row.id == transaction)
        assert "score" not in {column["name"] for column in saved_read.schema_snapshot}
        preview = handlers.preview_table_transaction(
            w.table_id, transaction, limit=20, user=_user(w)
        )
        assert all("score" not in row for row in preview["rows"])
        governors = ReadGovernor.for_schemas(viewer.session, viewer.table, [saved, current])
        assert "score" not in governors[0].visible_columns(["id", "score", "name"])
        assert "score" in governors[1].visible_columns(["id", "score", "name"])
    w.grant(w.f.first, w.f.second, w.f.marking)
    with w.as_viewer() as viewer:
        assert read_transaction_rows(viewer.session, transaction)["score"].tolist() == list(
            range(0, 100, 10)
        )


def test_selection_and_copy_keep_canonical_marking_floors(world, monkeypatch):
    w = world
    alias, _, _ = _marked_snapshot(w, monkeypatch)
    w.grant(w.f.first, w.f.second, w.f.marking)
    evidence = set()
    with w.as_viewer() as viewer:
        with open_governed_table_selection(
            viewer.session, viewer.table, _user(w), columns=["id", "score"], operation="export"
        ) as stream:
            for batch in stream:
                evidence.update(batch.tuple_ids)
                assert batch.values.num_rows == 10
        copied, _ = copy_selected_table(
            viewer.session,
            viewer.table,
            _user(w),
            display_name="Marked copy",
            columns=["id", "score"],
        )
        copied_id = copied.id
        viewer.session.commit()
    with Session(w.owner_engine) as session:
        markings = (
            session.execute(
                text("SELECT markings FROM access_tuples WHERE id=ANY(CAST(:ids AS uuid[]))"),
                {"ids": list(evidence)},
            )
            .scalars()
            .all()
        )
        assert any(w.f.marking in values for values in markings)
        assert all(alias not in values for values in markings)
        columns = session.scalar(
            text("SELECT columns FROM data_tables WHERE id=:id"), {"id": copied_id}
        )
        assert next(c for c in columns if c["name"] == "score")["access_markings"] == [str(alias)]
    w.grant(w.f.first, w.f.second)
    with w.as_viewer() as viewer:
        copied = viewer.session.get(DataTable, copied_id)
        assert "score" not in read_datatable_arrow(viewer.session, copied).column_names


def test_same_alias_and_person_do_not_share_a_clearance_between_projects(world, monkeypatch):
    from backend.models.projects.projects import Project
    from backend.modules.permissions.data_access.store import replace_principal_grants

    w = world
    alias, _, _ = _marked_snapshot(w, monkeypatch)
    w.grant(w.f.first, w.f.second, w.f.marking)
    dimension, key, grant_source = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with system(monkeypatch), Session(w.owner_engine) as session:
        project = Project(
            name="Second governed project",
            owner_id=uuid.UUID(w.f.principal.principal_id),
            tenant_id=w.f.tenant,
        )
        session.add(project)
        session.flush()
        project_id = project.id
        session.execute(
            text(
                "INSERT INTO access_dimensions(id,tenant_id,project_id,kind,key,name) "
                "VALUES(:d,:tenant,:p,'marking','independent','Independent')"
            ),
            {"d": dimension, "tenant": w.f.tenant, "p": project_id},
        )
        session.execute(
            text(
                "INSERT INTO access_keys(id,tenant_id,project_id,dimension_id,value,name) "
                "VALUES(:key,:tenant,:p,:d,'private','Private')"
            ),
            {"key": key, "tenant": w.f.tenant, "p": project_id, "d": dimension},
        )
        session.execute(
            text(
                "INSERT INTO lodge_private.legacy_marking_keys(project_id,marking_id,dimension_id,"
                "plain_key,sealed_key,column_key) VALUES(:p,:old,:d,:key,:key,:key)"
            ),
            {"p": project_id, "old": alias, "d": dimension, "key": key},
        )
        other = DataTable(
            tenant_id=w.f.tenant,
            project_id=project_id,
            display_name="Other project table",
            pg_table_name=f"other_{uuid.uuid4().hex}",
            columns=[{"name": "score", "type": "BIGINT", "access_markings": [str(alias)]}],
        )
        session.add(other)
        session.commit()
        other_id = other.id
    try:
        for permitted in (False, True, False):
            with system(monkeypatch), Session(w.owner_engine) as session:
                replace_principal_grants(
                    session,
                    project_id,
                    w.f.principal,
                    source_kind="direct",
                    source_id=grant_source,
                    key_ids=[key] if permitted else [],
                )
                session.commit()
            with w.as_viewer() as viewer:
                other = viewer.session.get(DataTable, other_id)
                current = ReadGovernor.for_tables(viewer.session, [viewer.table, other])
                assert "score" in current[viewer.table.id].visible_columns(["score"])
                assert bool(current[other_id].visible_columns(["score"])) is permitted
    finally:
        with w.owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM projects WHERE id=:p"), {"p": project_id})


@pytest.mark.parametrize("public_name", ["mylodge_value", "__user", "__lodge_custom"])
def test_public_column_with_lodge_text_is_not_a_reserved_internal_name(
    world, monkeypatch, public_name
):
    from sqlalchemy.exc import DBAPIError

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.tables.access.destination_rows import selection_head
    from backend.core.tables.ingestion.branching import require_branch_owned_table
    from backend.tests.integration.branches.test_table_branch_copy_certificates import _branch

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        rows = read_datatable_arrow(session, table)
        rows = rows.rename_columns(
            [public_name if name == "name" else name for name in rows.column_names]
        )
        schema = [
            {**column, "name": public_name if column["name"] == "name" else column["name"]}
            for column in table.columns
        ]
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=rows.to_pandas(),
            schema_snapshot=schema,
            idempotency_key="ordinary-public-column",
        )
        session.commit()
    w.grant(w.f.first, w.f.second)
    branch = _branch(w)
    with w.as_viewer() as viewer:
        selection_head(viewer.session, viewer.table, [public_name], operation="read")
        with open_governed_table_selection(
            viewer.session, viewer.table, _user(w), columns=[public_name]
        ) as stream:
            assert [
                value for batch in stream for value in batch.values.column(public_name).to_pylist()
            ] == list("abcdefghij")
        from backend.core.tables.ingestion.column_schema import INTERNAL_COLUMN_NAMES

        for name in INTERNAL_COLUMN_NAMES:
            with pytest.raises(DBAPIError) as error, viewer.session.begin_nested():
                selection_head(viewer.session, viewer.table, [name], operation="read")
            assert error.value.orig.pgcode == "42501"
        copied, _ = copy_selected_table(
            viewer.session,
            viewer.table,
            _user(w),
            display_name="Public name copy",
            columns=[public_name],
        )
        assert read_datatable_arrow(viewer.session, copied).column(public_name).to_pylist() == list(
            "abcdefghij"
        )
        viewer.session.commit()
        with selected_branch_scope(branch.id):
            working = require_branch_owned_table(
                viewer.session, branch, viewer.table, action="edit"
            )
            assert read_datatable_arrow(viewer.session, working).column(
                public_name
            ).to_pylist() == list("abcdefghij")
            viewer.session.commit()
