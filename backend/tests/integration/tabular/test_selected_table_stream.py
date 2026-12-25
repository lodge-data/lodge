"""Actual physical batches produce the selected values and their exact floors."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.tables.access.row_provenance import InvalidRowProvenance
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.modules.permissions.data_access.table_row_access import apply_table_row_rule
from backend.tests.integration.tabular.test_table_destination_rows import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    copied_world as copied_world,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    field_schema as field_schema,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_destination_rows import (
    world as world,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    _progress,
    complete_rule,
    save_rule,
    system,
)

pytestmark = pytest.mark.integration


def _operation_rule(w, monkeypatch, operation):
    from backend.modules.permissions.data_access.rule_store import get_rule

    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="second", name="Operation population")
        session.execute(
            text(
                "UPDATE access_rules SET definition=jsonb_set(definition,'{operations}',"
                "jsonb_build_array(CAST(:operation AS text))) WHERE id=:id"
            ),
            {"id": rule.id, "operation": operation},
        )
        session.commit()
        rule = get_rule(session, w.f.project, rule.id)
        apply_table_row_rule(session, w.f.project, rule, _progress(w, session))
        complete_rule(session, rule)


@pytest.mark.parametrize("operation", ["write", "export", "embed", "agent", "aggregate"])
def test_read_emits_only_visible_rows_and_preserves_opaque_nonread_floors(
    copied_world, monkeypatch, operation
):
    w = copied_world
    _operation_rule(w, monkeypatch, operation)
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with open_governed_table_selection(
            viewer.session, viewer.table, w.user, columns=["id", "name"], batch_rows=2
        ) as stream:
            batches = list(stream)
        assert [v for batch in batches for v in batch.values.column("id").to_pylist()] == [
            0,
            2,
            4,
            6,
            8,
            9,
        ]
        assert all(batch.values.column_names == ["id", "name"] for batch in batches)
        assert all(batch.values.num_rows <= 2 for batch in batches)
        assert all("score" in batch.source_rows.column_names for batch in batches)
        assert all(batch.selector["row_count"] == batch.values.num_rows for batch in batches)
        operation_floors = set().union(*(batch.operation_tuple_ids[operation] for batch in batches))
        assert operation_floors
        with Session(w.owner_engine) as owner:
            clauses = [
                owner.scalar(
                    text("SELECT scope_requirements FROM access_tuples WHERE id=:id"),
                    {"id": required},
                )
                for required in operation_floors
            ]
        assert any(
            str(w.f.second) in clause["acceptable_keys"] for scopes in clauses for clause in scopes
        )
        with open_governed_table_selection(
            viewer.session, viewer.table, w.user, columns=["id"], operation=operation
        ) as stream:
            assert list(stream) == []
        with open_governed_table_selection(
            viewer.session,
            viewer.table,
            w.user,
            columns=["id"],
            operation="read",
            offset=2,
            limit=3,
        ) as stream:
            assert [v for batch in stream for v in batch.values.column("id").to_pylist()] == [
                4,
                6,
                8,
            ]


def test_current_column_projection_still_authenticates_the_complete_stored_row(
    copied_world, monkeypatch
):
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    w = copied_world
    with system(monkeypatch), Session(w.owner_engine) as session:
        required = intern_requirements(
            session,
            w.f.project,
            AccessRequirements(
                frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.second}))})
            ),
        )
        session.execute(
            text(
                "SELECT lodge_private.set_access_field_contribution(:p,'direct',:s,"
                "'datatable',:s,'score',:t)"
            ),
            {"p": w.f.project, "s": w.table_id, "t": required},
        )
        session.commit()
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with open_governed_table_selection(viewer.session, viewer.table, w.user) as stream:
            batches = list(stream)
        assert batches
        assert all("score" not in batch.values.column_names for batch in batches)
        assert all("score" in batch.source_rows.column_names for batch in batches)
        with pytest.raises(PermissionError):
            with open_governed_table_selection(
                viewer.session, viewer.table, w.user, columns=["score"]
            ) as stream:
                list(stream)


def test_source_authentication_and_transaction_fence_run_at_each_actual_batch(
    copied_world, monkeypatch
):
    from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream

    w = copied_world
    original = DataTableArrowStream.iter_physical_batches

    def corrupt(self, **kwargs):
        import pyarrow as pa

        for batch in original(self, **kwargs):
            yield batch.set_column(
                batch.column_names.index("score"), "score", pa.array([999] * batch.num_rows)
            )

    with w.as_viewer() as viewer:
        monkeypatch.setattr(DataTableArrowStream, "iter_physical_batches", corrupt)
        with open_governed_table_selection(
            viewer.session, viewer.table, w.user, columns=["id"]
        ) as stream:
            with pytest.raises(InvalidRowProvenance):
                list(stream)
        monkeypatch.setattr(DataTableArrowStream, "iter_physical_batches", original)
        with open_governed_table_selection(
            viewer.session, viewer.table, w.user, columns=["id"], batch_rows=2
        ) as stream:
            next(stream)
            viewer.session.commit()
            with pytest.raises(InvalidRowProvenance):
                next(stream)


def test_another_person_cannot_consume_a_captured_source(copied_world):
    w = copied_world
    with w.as_viewer() as viewer:
        other = w.user.model_copy(update={"user_id": str(uuid.uuid4())})
        with pytest.raises(PermissionError, match="current viewer"):
            with open_governed_table_selection(
                viewer.session, viewer.table, other, columns=["id"]
            ) as stream:
                list(stream)


def test_pending_main_row_rule_closes_an_existing_branch_source(copied_world, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.tables.ingestion.branching import require_branch_owned_table
    from backend.models.project_branches import ProjectBranch
    from backend.models.tables.data_tables import DataTable

    w = copied_world
    with system(monkeypatch), Session(w.owner_engine) as session:
        main = session.get(DataTable, w.table_id)
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name="Selected rule")
        session.add(branch)
        session.commit()
        branch_id = branch.id
        with selected_branch_scope(branch_id):
            working = require_branch_owned_table(session, branch, main, action="change rows")
            session.commit()
            working_id = working.id
        session.execute(
            text("UPDATE access_rules SET enabled=false WHERE project_id=:p"),
            {"p": w.f.project},
        )
        session.commit()
        save_rule(session, w, key="second", name="Pending branch-family rule")
    with w.as_viewer() as viewer:
        with selected_branch_scope(branch_id):
            working = viewer.session.get(DataTable, working_id)
            with pytest.raises(DBAPIError) as error:
                with open_governed_table_selection(
                    viewer.session, working, w.user, columns=["id"]
                ) as stream:
                    list(stream)
            assert getattr(error.value.orig, "pgcode", None) == "55000"
            viewer.session.rollback()


def test_row_grants_are_refreshed_after_actual_head_admission(copied_world, monkeypatch):
    from backend.core.tables.access.governor import ReadGovernor

    w = copied_world
    real = ReadGovernor.for_table
    changed = False

    def withdrawn(session, table, *args, **kwargs):
        nonlocal changed
        governor = real(session, table, *args, **kwargs)
        if not changed:
            changed = True
            # This second connection commits before selection_head takes the
            # project lock. The provisional row scope must not be reused.
            w.grant()
        return governor

    monkeypatch.setattr(ReadGovernor, "for_table", staticmethod(withdrawn))
    with w.as_viewer() as viewer:
        with open_governed_table_selection(
            viewer.session, viewer.table, w.user, columns=["id"]
        ) as stream:
            assert list(stream) == []
