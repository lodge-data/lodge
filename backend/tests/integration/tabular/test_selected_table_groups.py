"""Source observations require every matching row and complete authenticated values."""

import pytest
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.tables.access.row_groups import TableRowGroups
from backend.core.tables.access.row_provenance import InvalidRowProvenance
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.transactions import commit_snapshot
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.tests.integration.tabular.test_selected_table_stream import _operation_rule
from backend.tests.integration.tabular.test_table_destination_rows import _copy_world
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.integration.access.test_table_schema_marking_aliases import _marked_snapshot
from backend.tests.integration.access.test_table_schema_marking_aliases import (
    remove_owned_alias_fixture as remove_owned_alias_fixture,
)

pytestmark = pytest.mark.integration


def _groups(w, identities, *, column="id", row_filter=None):
    validation = MappingValidation(
        "person", [column], None, [], [], row_filter=row_filter or {}
    )
    return TableRowGroups(
        w.table_id,
        validation,
        frozenset(_row_key(w.table_id, {column: value}) for value in identities),
    )


def test_group_selection_refuses_a_hidden_match_but_not_unrelated_hidden_rows(copied_world):
    w = copied_world
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with open_governed_table_selection(
            viewer.session, viewer.table, w.user, columns=["id"], groups=_groups(w, [0])
        ) as stream:
            assert [row for batch in stream for row in batch.values.to_pylist()] == [{"id": 0}]
        with pytest.raises(PermissionError, match="Complete source observations"):
            with open_governed_table_selection(
                viewer.session, viewer.table, w.user, columns=["id"], groups=_groups(w, [0, 1])
            ) as stream:
                list(stream)


def test_group_cannot_be_declared_complete_when_one_repeated_identity_row_is_hidden(
    world, monkeypatch, field_schema
):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        table = session.get(DataTable, w.table_id)
        frame = read_datatable_arrow(session, table).to_pandas()
        frame["name"] = "group"
        commit_snapshot(
            session,
            datatable_id=table.id,
            df=frame,
            schema_snapshot=table.columns,
            idempotency_key="repeated-group",
        )
        session.commit()
    _copy_world(w, monkeypatch)
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with pytest.raises(PermissionError, match="Complete source observations"):
            with open_governed_table_selection(
                viewer.session,
                viewer.table,
                w.user,
                columns=["id", "name"],
                groups=_groups(w, ["group"], column="name"),
                batch_rows=2,
            ) as stream:
                list(stream)


def test_group_filters_use_the_materializers_canonical_comparison(copied_world):
    w = copied_world
    with w.as_viewer() as viewer:
        with open_governed_table_selection(
            viewer.session,
            viewer.table,
            w.user,
            columns=["id", "score"],
            groups=_groups(w, [2], row_filter={"score": "20.0"}),
        ) as stream:
            assert [row for batch in stream for row in batch.values.to_pylist()] == [
                {"id": 2, "score": 20}
            ]
        with pytest.raises(PermissionError, match="identity and filter"):
            with open_governed_table_selection(
                viewer.session,
                viewer.table,
                w.user,
                columns=["id"],
                groups=_groups(w, [2], row_filter={"score": 20}),
            ):
                pass


def test_missing_group_and_paginated_group_reads_cannot_claim_complete_evidence(copied_world):
    w = copied_world
    with w.as_viewer() as viewer:
        with pytest.raises(PermissionError, match="Complete source observations"):
            with open_governed_table_selection(
                viewer.session, viewer.table, w.user, columns=["id"], groups=_groups(w, [1000])
            ) as stream:
                list(stream)
        with pytest.raises(ValueError, match="complete source"):
            with open_governed_table_selection(
                viewer.session,
                viewer.table,
                w.user,
                columns=["id"],
                groups=_groups(w, [0]),
                limit=1,
            ):
                pass


def test_partial_iteration_does_not_publish_complete_group_evidence(copied_world):
    w = copied_world
    with w.as_viewer() as viewer:
        with pytest.raises(PermissionError, match="must be exhausted"):
            with open_governed_table_selection(
                viewer.session,
                viewer.table,
                w.user,
                columns=["id"],
                groups=_groups(w, [0]),
                batch_rows=2,
            ) as stream:
                assert next(stream).values.to_pylist() == [{"id": 0}]


def test_signed_unmatched_rows_are_authenticated_before_group_selection(
    copied_world, monkeypatch
):
    import pyarrow as pa

    from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream

    w = copied_world
    original = DataTableArrowStream.iter_physical_batches

    def corrupt_unmatched_row(self, **kwargs):
        for batch in original(self, **kwargs):
            scores = [
                999 if row["id"] == 1 else row["score"] for row in batch.to_pylist()
            ]
            yield batch.set_column(batch.column_names.index("score"), "score", pa.array(scores))

    monkeypatch.setattr(DataTableArrowStream, "iter_physical_batches", corrupt_unmatched_row)
    with w.as_viewer() as viewer:
        with pytest.raises(InvalidRowProvenance):
            with open_governed_table_selection(
                viewer.session, viewer.table, w.user, columns=["id"], groups=_groups(w, [0])
            ) as stream:
                list(stream)


def test_export_group_requires_its_actual_row_export_floor(copied_world, monkeypatch):
    w = copied_world
    _operation_rule(w, monkeypatch, "export")
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        with pytest.raises(PermissionError, match="Complete source observations"):
            with open_governed_table_selection(
                viewer.session,
                viewer.table,
                w.user,
                columns=["id"],
                operation="export",
                groups=_groups(w, [0]),
            ) as stream:
                list(stream)


def test_public_selection_keeps_unselected_marked_values_inside_authentication_boundary(
    world, monkeypatch
):
    w = world
    _marked_snapshot(w, monkeypatch)
    w.grant(w.f.first, w.f.second)
    user = AuthUser(
        user_id=w.f.principal.principal_id,
        tenant_id=w.f.tenant,
        email="groups@example.test",
        display_name="Group reader",
    )
    with w.as_viewer() as viewer:
        with open_governed_table_selection(
            viewer.session, viewer.table, user, columns=["id"], batch_rows=2
        ) as stream:
            batches = list(stream)
        assert [v for batch in batches for v in batch.values.column("id").to_pylist()] == list(
            range(10)
        )
        assert [
            v for batch in batches for v in batch.source_rows.column("score").to_pylist()
        ] == list(range(0, 100, 10))
        assert all(batch.values.column_names == ["id"] for batch in batches)
